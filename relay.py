"""
Fernverbindung Handy <-> PC, wenn beide in verschiedenen Netzen sind (z. B. Handy im Mobilfunk).

- Beide Seiten verbinden sich nur nach außen mit einem öffentlichen Vermittlungsdienst (ntfy, Standard:
  https://ntfy.sh) – kein Programm installieren, kein Konto, keine Portfreigabe im Router.
- Jede Nachricht ist Ende-zu-Ende verschlüsselt (AES-256-GCM). Der Schlüssel steht nur im QR-Code der
  Kopplung und auf den beiden Geräten; der Dienst sieht nur unlesbaren Text unter einem Zufallsnamen.
- Schutz gegen Wiederholung: Jede Nachricht trägt Zeitstempel + Kennung; alte oder doppelte werden verworfen.
"""
import asyncio
import base64
import json
import os
import secrets
import time

DEFAULT_URL = "https://ntfy.sh"
MAX_AGE = 300                      # Sekunden: ältere Nachrichten werden ignoriert
MAX_BYTES = 3900                   # ntfy-Nachrichten dürfen höchstens 4096 Byte groß sein (nach Verschlüsselung)


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def new_pairing():
    """Zufälliger Kanalname + Schlüssel für eine neue Kopplung."""
    return {"id": secrets.token_hex(12), "key": b64u(secrets.token_bytes(32))}


def topics(rid):
    return f"nova-{rid}-pc", f"nova-{rid}-ph"          # Handy -> PC, PC -> Handy


class Box:
    def __init__(self, key_b64):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        key = unb64u(key_b64)
        if len(key) != 32:
            raise ValueError("Schlüssel hat die falsche Länge")
        self.aead = AESGCM(key)

    def seal(self, obj, topic):
        nonce = os.urandom(12)
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
        return "n1." + b64u(nonce + self.aead.encrypt(nonce, data, topic.encode()))

    def open(self, text, topic):
        if not text.startswith("n1."):
            raise ValueError("unbekanntes Format")
        raw = unb64u(text[3:])
        return json.loads(self.aead.decrypt(raw[:12], raw[12:], topic.encode()))


class Relay:
    """Hört auf Nachrichten vom Handy und schickt Antworten zurück."""

    def __init__(self, url, rid, key, on_message, log=print):
        self.url = (url or DEFAULT_URL).rstrip("/")
        self.t_in, self.t_out = topics(rid)
        self.box = Box(key)
        self.on_message = on_message
        self.log = log
        self.seen = {}
        self.status = "startet"
        self.filter = None                 # optional: Texte vor dem Senden anpassen (z. B. Anrede)
        self.last_ok = 0.0
        self._stop = False

    def stop(self):
        self._stop = True

    def _fresh(self, obj):
        now = time.time()
        for k in [k for k, t in self.seen.items() if now - t > MAX_AGE * 2]:
            del self.seen[k]
        mid, ts = obj.get("id"), obj.get("ts", 0) / 1000
        if not mid or abs(now - ts) > MAX_AGE or mid in self.seen:
            return False
        self.seen[mid] = now
        return True

    async def send(self, obj):
        import httpx
        if self.filter:
            obj = self.filter(obj)
        obj = {**obj, "id": obj.get("id") or secrets.token_hex(8), "ts": int(time.time() * 1000), "from": "pc"}
        body = self.box.seal(obj, self.t_out)
        while len(body) > MAX_BYTES:                     # Dienst-Grenze: lange Texte kürzen statt verlieren
            for k in ("tools", "memory", "error"):
                if obj.get(k) and len(body) > MAX_BYTES:
                    obj[k] = obj[k][: len(obj[k]) // 2]
            t = obj.get("text") or ""
            if len(body) > MAX_BYTES and t:
                obj["text"] = t[: int(len(t) * 0.8)].rstrip() + " …"
            elif len(body) > MAX_BYTES and not any(obj.get(k) for k in ("tools", "memory", "error")):
                break
            body = self.box.seal(obj, self.t_out)
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(f"{self.url}/{self.t_out}", content=body.encode())
            r.raise_for_status()

    async def send_file(self, obj, data: bytes):
        """Datei (z. B. Sprachausgabe) verschlüsselt als ntfy-Anhang schicken; die Nachricht dazu ist ebenfalls verschlüsselt."""
        import httpx
        if self.filter:
            obj = self.filter(obj)
        obj = {**obj, "id": obj.get("id") or secrets.token_hex(8), "ts": int(time.time() * 1000), "from": "pc"}
        nonce = os.urandom(12)
        blob = nonce + self.box.aead.encrypt(nonce, data, self.t_out.encode())
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.put(f"{self.url}/{self.t_out}", content=blob,
                            headers={"Filename": "nova.bin", "X-Message": self.box.seal(obj, self.t_out)})
            r.raise_for_status()

    async def run(self):
        import httpx
        since = str(int(time.time()) - 60)
        delay = 2
        while not self._stop:
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(15, read=90)) as c:
                    async with c.stream("GET", f"{self.url}/{self.t_in}/json", params={"since": since}) as r:
                        r.raise_for_status()
                        self.status, self.last_ok, delay = "verbunden", time.time(), 2
                        async for line in r.aiter_lines():
                            if self._stop:
                                return
                            self.last_ok = time.time()
                            if not line.strip():
                                continue
                            try:
                                ev = json.loads(line)
                            except ValueError:
                                continue
                            if ev.get("event") != "message":
                                continue
                            since = ev.get("id") or since
                            try:
                                obj = self.box.open(ev.get("message", ""), self.t_in)
                            except Exception:
                                continue                       # nicht von unserem Handy (falscher Schlüssel)
                            if obj.get("from") == "pc" or not self._fresh(obj):
                                continue
                            asyncio.create_task(self._dispatch(obj))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.status = f"keine Verbindung ({type(e).__name__})"
                await asyncio.sleep(delay)
                delay = min(60, delay * 2)

    async def _dispatch(self, obj):
        try:
            await self.on_message(obj)
        except Exception as e:
            self.log("Fernverbindung-Fehler:", repr(e))
