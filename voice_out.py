"""
Novas Stimme direkt aus Nova.exe abspielen (Windows):
- ein dauerhaft offener Audiokanal (kein Starten/Stoppen pro Satz -> kein Knacken),
- eigene Lautstärke (Regler in Nova) und ein eigener Eintrag "Nova" im Windows-Lautstärkemixer.
Fällt etwas aus, spielt die Oberfläche wie bisher selbst ab.
"""
import collections
import io
import os
import threading
import time

RATE = 48000
BLOCK = 960                         # 20 ms


class VoiceOut:
    def __init__(self, volume=1.0, icon=None, name="Nova", log=print):
        self.volume = max(0.0, min(1.0, volume))
        self._gain = self.volume
        self.icon, self.name, self.log = icon, name, log
        self.q = collections.deque()          # numpy-Blöcke (float32, mono)
        self.lock = threading.Lock()
        self.stream = None
        self.error = ""
        self._fade_out = 0                    # Abklingen beim Stoppen (Samples)
        self._fade_total = 1
        self.queued = 0                       # noch nicht gespielte Samples

    # ---------- Kanal ----------
    def start(self):
        if self.stream:
            return True
        try:
            import sounddevice as sd
            self.stream = sd.OutputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                          latency="low", callback=self._callback)
            self.stream.start()
            threading.Thread(target=self._name_session, daemon=True).start()
            return True
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            self.stream = None
            self.log("Stimme direkt abspielen nicht möglich:", self.error)
            return False

    def latency(self):
        try:
            return float(self.stream.latency)
        except Exception:
            return 0.05

    def _callback(self, out, frames, _time, _status):
        import numpy as np
        buf = np.zeros(frames, dtype=np.float32)
        with self.lock:
            i = 0
            while i < frames and self.q:
                blk = self.q[0]
                n = min(frames - i, blk.size)
                buf[i:i + n] = blk[:n]
                if n == blk.size:
                    self.q.popleft()
                else:
                    self.q[0] = blk[n:]
                i += n
            self.queued = max(0, self.queued - i)
            if self._fade_out:                               # Stopp: sanft ausblenden, dann Rest verwerfen
                n = min(frames, self._fade_out)
                g0, g1 = self._fade_out / self._fade_total, (self._fade_out - n) / self._fade_total
                buf[:n] *= np.linspace(g0, g1, n, dtype=np.float32)
                buf[n:] = 0
                self._fade_out -= n
                if self._fade_out <= 0:
                    self.q.clear()
                    self.queued = 0
        # Lautstärke weich nachführen (Regler ziehen knackt nicht)
        target = self.volume
        g = np.linspace(self._gain, target, frames, dtype=np.float32) if abs(target - self._gain) > 1e-4 else self._gain
        self._gain = target
        out[:, 0] = buf * g

    def _name_session(self):
        """Im Windows-Lautstärkemixer als "Nova" (mit Symbol) erscheinen."""
        if os.name != "nt":
            return
        try:
            import comtypes
            from pycaw.pycaw import AudioUtilities
            comtypes.CoInitialize()
            for _ in range(20):
                for s in AudioUtilities.GetAllSessions():
                    try:
                        if s.Process and s.Process.pid == os.getpid():
                            s._ctl.SetDisplayName(self.name, None)
                            if self.icon and os.path.exists(self.icon):
                                s._ctl.SetIconPath(self.icon, None)
                            return
                    except Exception:
                        continue
                time.sleep(0.5)
        except Exception as e:
            self.log("Lautstärkemixer-Name:", e)

    # ---------- Abspielen ----------
    def decode(self, data: bytes):
        import av
        import numpy as np
        parts = []
        with av.open(io.BytesIO(data)) as c:
            rs = av.AudioResampler(format="flt", layout="mono", rate=RATE)
            for frame in c.decode(audio=0):
                for f in rs.resample(frame):
                    parts.append(f.to_ndarray().reshape(-1))
            for f in rs.resample(None):
                parts.append(f.to_ndarray().reshape(-1))
        a = np.concatenate(parts).astype(np.float32) if parts else np.zeros(0, np.float32)
        if a.size:                                            # Rand weich, falls die Datei hart anfängt/endet
            k = min(a.size, int(RATE * 0.008))
            a[:k] *= np.linspace(0, 1, k, dtype=np.float32)
            a[-k:] *= np.linspace(1, 0, k, dtype=np.float32)
        return a

    def play(self, data: bytes):
        """MP3 einreihen. Antwort: Wartezeit bis zum Beginn, Dauer und Pegelverlauf (für die Kugel)."""
        import numpy as np
        if not self.start():
            raise RuntimeError(self.error or "kein Audiokanal")
        a = self.decode(data)
        step = int(RATE * 0.05)
        n = max(1, a.size // step)
        env = np.sqrt((a[: n * step].reshape(n, step) ** 2).mean(axis=1)) if a.size >= step else np.zeros(1)
        env = (env / (env.max() or 1)).round(2).tolist()
        with self.lock:
            self._fade_out = 0
            ahead = self.queued / RATE
            for i in range(0, a.size, RATE):                  # in 1-s-Stücken einreihen
                self.q.append(a[i:i + RATE])
            self.queued += a.size
        return {"start": round(ahead + self.latency(), 3), "dur": round(a.size / RATE, 3), "env": env}

    def tone(self, freq=880.0, dur=0.25, level=0.3):
        """Kurzer Warnton (z. B. zu schnell), hinten in die Warteschlange."""
        import numpy as np
        if not self.start():
            raise RuntimeError(self.error or "kein Audiokanal")
        a = (level * np.sin(2 * np.pi * freq * np.arange(int(RATE * dur)) / RATE)).astype(np.float32)
        k = int(RATE * 0.01)
        a[:k] *= np.linspace(0, 1, k, dtype=np.float32)
        a[-k:] *= np.linspace(1, 0, k, dtype=np.float32)
        with self.lock:
            self._fade_out = 0
            self.q.append(a)
            self.queued += a.size

    def stop(self):
        with self.lock:
            if self.q:
                self._fade_total = self._fade_out = int(RATE * 0.03)

    def set_volume(self, v):
        self.volume = max(0.0, min(1.0, float(v)))
