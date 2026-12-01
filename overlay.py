"""
Overlay: kleine Partikel-Kugel, die über allen Programmen schwebt (Windows).

- Eigenes, natives Fenster (kein Browser): immer im Vordergrund, durchklickbar (Mausklicks gehen an das
  Programm darunter), bekommt nie den Fokus und erscheint nicht in der Taskleiste.
- Die Partikel werden mit numpy gezeichnet und per UpdateLayeredWindow mit echter Transparenz angezeigt.
- Farbe/Bewegung (bereit, hört zu, denkt, spricht) und kurze Untertitel kommen vom Hauptfenster.
- Tastenkürzel (global): Strg+Alt+N = Nova zeigen/verstecken, Strg+Alt+Leertaste = Zuhören an/aus.

Der Zeichen-Teil (render_frame) funktioniert überall und ist testbar; das Fenster nur unter Windows.
"""
import functools
import math
import os
import platform
import threading
import time

import numpy as np

IS_WIN = platform.system() == "Windows"

COLORS = {"idle": (58, 168, 255), "listening": (61, 255, 168), "thinking": (179, 107, 255),
          "speaking": (255, 154, 61), "error": (255, 61, 90)}


class OrbRenderer:
    """Zeichnet die Partikel-Kugel (wie im Hauptfenster, nur kleiner) als RGBA-Bild."""
    def __init__(self, size=180, n=2600, seed=7):
        self.size = size
        rng = np.random.default_rng(seed)
        i = np.arange(n) + 0.5
        y = 1 - i / n * 2
        r = np.sqrt(1 - y * y)
        th = i * 2.399963229728653
        self.dir = np.stack([np.cos(th) * r, y, np.sin(th) * r], 1).astype(np.float32)
        self.shell = (0.82 + rng.random(n) ** 2 * 0.45).astype(np.float32)
        self.bright = (0.45 + rng.random(n) * 0.55).astype(np.float32)
        self.color = np.array(COLORS["idle"], np.float32)
        self.t = 0.0
        self.level = 0.0
        self.k_point, self.k_glow = 0.5, 0.35       # Helligkeit der Punkte / des Leuchtscheins
        k = np.array([[0.25, 0.5, 0.25], [0.5, 1.0, 0.5], [0.25, 0.5, 0.25]], np.float32)
        self.kern = [(dy - 1, dx - 1, k[dy, dx]) for dy in range(3) for dx in range(3)]

    def frame(self, dt, state, level):
        self.t += dt
        self.level += (level - self.level) * min(1.0, dt * 10)
        target = np.array(COLORS.get(state, COLORS["idle"]), np.float32)
        self.color += (target - self.color) * min(1.0, dt * 4)
        s = self.size
        spin = 0.15 + (1.2 if state == "thinking" else 0) + self.level * 0.6
        a = self.t * spin
        cs, sn = math.cos(a), math.sin(a)
        d = self.dir
        x = d[:, 0] * cs - d[:, 2] * sn
        z = d[:, 0] * sn + d[:, 2] * cs
        yy = d[:, 1]
        pulse = 0.06 * math.sin(self.t * 7) if state == "thinking" else 0.03 * math.sin(self.t * 3) if state == "listening" else 0.0
        amp = self.level * (0.55 if state == "speaking" else 0.4)
        wob = 1 + pulse + amp * np.sin(d[:, 0] * 5 + self.t * 5) * np.cos(d[:, 1] * 4 - self.t * 4) \
            + 0.03 * np.sin(d[:, 2] * 9 + self.t * 2)
        rr = self.shell * wob * (s * 0.30)
        persp = 1.0 / (1.0 - z * 0.18)                      # leichte Perspektive
        px = (s / 2 + x * rr * persp).astype(np.int32)
        py = (s / 2 - yy * rr * persp).astype(np.int32)
        w = self.bright * (0.55 + 0.45 * (z + 1) / 2)       # vorne heller
        # Punkte aufsummieren (bincount ist viel schneller als np.add.at), dann 3x3-Kern über verschobene Kopien
        ok = (py >= 0) & (py < s) & (px >= 0) & (px < s)
        pts = np.bincount(py[ok] * s + px[ok], weights=w[ok], minlength=s * s).astype(np.float32).reshape(s, s)
        p = np.pad(pts, 1)
        acc = np.zeros((s, s), np.float32)
        for dy, dx, kw in self.kern:
            acc += p[1 + dy:1 + dy + s, 1 + dx:1 + dx + s] * kw
        glow = _box_blur(_box_blur(acc, 4), 4)                # weicher Leuchtschein wie im Hauptfenster
        inten = np.clip(acc * self.k_point + glow * self.k_glow, 0, 1)
        img = np.empty((s, s, 4), np.float32)
        img[..., :3] = inten[..., None] * self.color[None, None, :]
        img[..., 3] = np.clip(inten * 1.15, 0, 1) * 255
        return img        # RGB bereits mit Alpha multipliziert (premultiplied), 0..255


def _box_blur(a, r):
    """Schneller Weichzeichner (zweimal angewendet ≈ Gauß)."""
    k = 2 * r + 1
    p = np.pad(a, r, mode="constant")
    c = np.cumsum(np.cumsum(p, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0)))
    s = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    return s / (k * k)


def render_frame(orb, dt, state, level, label="", caption="", font_path=None, box=None, scale=1.0):
    """Komplettes Overlay-Bild (Kugel + Status + Untertitel) als premultiplied RGBA uint8."""
    s = orb.size
    W, H = box if box else (max(s, int(300 * scale)), s + int(120 * scale))
    canvas = np.zeros((H, W, 4), np.float32)
    ox = (W - s) // 2
    canvas[:s, ox:ox + s] = orb.frame(dt, state, level)
    if (label or caption) and H > s:
        col = tuple(int(c) // 6 * 6 for c in orb.color)            # leicht gerundet -> Zwischenspeicher greift
        txt = _text_layer(label, caption, font_path, W, H, s, round(scale, 3), col)
        ta = txt[..., 3:4] / 255.0
        reg = canvas[s:]                                            # Text steht nur unterhalb der Kugel
        reg[..., :3] = txt[..., :3] * ta + reg[..., :3] * (1 - ta)
        reg[..., 3:4] = txt[..., 3:4] + reg[..., 3:4] * (1 - ta)
    return np.clip(canvas, 0, 255).astype(np.uint8)


@functools.lru_cache(maxsize=8)
def _text_layer(label, caption, font_path, W, H, s, scale, col):
    """Status + Untertitel als Bild (nur der Bereich unter der Kugel) – wird wiederverwendet, solange sich nichts ändert."""
    from PIL import Image, ImageDraw
    layer = Image.new("RGBA", (W, H - s), (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)
    y = int(4 * scale)
    if label:
        f = _font(font_path, int(13 * scale))
        tw = dr.textlength(label.upper(), font=f)
        dr.text(((W - tw) / 2, y), label.upper(), font=f, fill=col + (235,))
        y += int(22 * scale)
    if caption:
        f = _font(font_path, int(14 * scale))
        lh, pad = int(20 * scale), int(10 * scale)
        allw = _wrap(caption, f, dr, W - 3 * pad)
        lines = allw[:4]
        if len(allw) > 4:
            lines[-1] = lines[-1].rstrip(" .,") + " …"
        h = lh * len(lines) + int(14 * scale)
        dr.rounded_rectangle((4, y, W - 4, y + h), int(12 * scale), fill=(11, 16, 32, 215), outline=(255, 255, 255, 40))
        for i, ln in enumerate(lines):
            dr.text((pad + 4, y + int(7 * scale) + i * lh), ln, font=f, fill=(225, 235, 255, 255))
    out = np.asarray(layer, np.float32)
    out.flags.writeable = False
    return out


@functools.lru_cache(maxsize=16)
def _font(font_path, size):
    """Schrift nur einmal laden (vorher bei jedem Bild neu – kostete Rechenzeit)."""
    from PIL import ImageFont
    for f in ([font_path] if font_path else []) + [r"C:\Windows\Fonts\segoeui.ttf",
                                                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]:
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _wrap(text, font, dr, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if dr.textlength(t, font=font) <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


# --------------------------------------------------------------------------
# Cyber-Startanimation (bildschirmfüllend)
# --------------------------------------------------------------------------
INTRO_SECONDS = 4.0


class IntroRenderer:
    """Scan-Strahl, HUD-Raster, Ecken-Klammern, getippter Glitch-Schriftzug und Partikel, die zur Kugel fliegen."""
    def __init__(self, W, H, target, radius, version="", seed=3, scale=1.0, greeting=""):
        self.W, self.H, self.target, self.radius, self.version = W, H, target, radius, version
        self.greeting = greeting.upper()
        self.sc = scale
        rng = np.random.default_rng(seed)
        n = 360                                   # Partikel der Startanimation (weniger = leichter)
        self.start = np.stack([rng.uniform(0, W, n), rng.uniform(0, H, n)], 1)
        ang = rng.uniform(0, 2 * np.pi, n)
        rad = radius * (0.6 + rng.random(n) * 0.5)
        self.end = np.stack([target[0] + np.cos(ang) * rad, target[1] + np.sin(ang) * rad], 1)
        self.delay = rng.uniform(0, 0.45, n)
        self.bright = rng.uniform(0.5, 1.0, n)
        self.glitch = rng.integers(-6, 7, size=(64, 2))
        self.fonts = {}

    def font(self, size, kind="title"):
        from PIL import ImageFont
        key = (size, kind)
        if key not in self.fonts:
            names = {"title": [r"C:\Windows\Fonts\bahnschrift.ttf", r"C:\Windows\Fonts\segoeuil.ttf",
                               "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
                     "mono": [r"C:\Windows\Fonts\consola.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]}[kind]
            f = None
            for n in names:
                try:
                    f = ImageFont.truetype(n, size)
                    break
                except Exception:
                    pass
            self.fonts[key] = f or ImageFont.load_default()
        return self.fonts[key]

    def render(self, t, color=(58, 168, 255)):
        """Gibt ein premultiplied-RGBA-Bild (uint8) für den Zeitpunkt t zurück."""
        from PIL import Image, ImageDraw
        W, H, sc = self.W, self.H, self.sc
        T = INTRO_SECONDS
        cyan = (90, 230, 255)
        col = tuple(int(c) for c in color)
        fade = 1.0 if t < T - 0.7 else max(0.0, (T - t) / 0.7)      # alles blendet am Ende aus
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        def A(x):
            return int(max(0, min(255, x * fade)))
        # 1) leichte Abdunklung des Bildschirms (Kino-Effekt)
        dim = 70 * min(1, t / 0.4) if t < T - 0.7 else 70 * fade
        if dim > 1:
            d.rectangle((0, 0, W, H), fill=(2, 6, 16, int(dim)))
        # 2) Scan-Strahl von oben nach unten + Raster in der schon "gescannten" Fläche
        ps = min(1.0, t / 0.9)
        sy = int(ps * H)
        if t < 1.6:
            grid_a = 40 * (1 - max(0, (t - 0.9) / 0.7))
            step = int(80 * sc)
            for x in range(0, W, step):
                d.line((x, 0, x, sy), fill=cyan + (A(grid_a),), width=1)
            for y in range(0, sy, step):
                d.line((0, y, W, y), fill=cyan + (A(grid_a),), width=1)
        if t < 1.0:
            for k in range(28):                                     # Leuchtspur hinter dem Strahl
                d.line((0, sy - k * 3, W, sy - k * 3), fill=cyan + (A(90 * (1 - k / 28) ** 2),), width=3)
            d.line((0, sy, W, sy), fill=(220, 250, 255, A(255)), width=max(2, int(3 * sc)))
        # 3) Ecken-Klammern (HUD)
        if t > 0.25:
            ap = min(1, (t - 0.25) / 0.35)
            L, m, th = int(110 * sc), int(28 * sc), max(2, int(3 * sc))
            off = int((1 - ap) * 40 * sc)
            for (cx, cy, dx, dy) in ((m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)):
                x, y = cx - dx * off, cy - dy * off
                d.line((x, y, x + dx * L, y), fill=cyan + (A(220 * ap),), width=th)
                d.line((x, y, x, y + dy * L), fill=cyan + (A(220 * ap),), width=th)
            f = self.font(int(14 * sc), "mono")
            d.text((m + int(10 * sc), m + int(12 * sc)), "NOVA//CORE  BOOT SEQUENCE", font=f, fill=cyan + (A(160 * ap),))
            d.text((W - m - int(260 * sc), H - m - int(30 * sc)), f"AUDIO · VISION · NET  [{int(min(1, t / 2.2) * 100):3d}%]",
                   font=f, fill=cyan + (A(160 * ap),))
        # 4) Schriftzug "N O V A" tippt sich mit Glitch ein, darunter "SYSTEM ONLINE"
        title = "N O V A"
        if t > 0.45:
            n = min(len(title), int((t - 0.45) / 0.07) + 1)
            txt = title[:n]
            f = self.font(int(110 * sc))
            tw = d.textlength(title, font=f)
            x, y = (W - tw) / 2, H / 2 - int(90 * sc)
            g = self.glitch[int(t * 30) % len(self.glitch)] if t < 1.4 else (0, 0)
            if t < 1.4:                                           # RGB-Versatz = Glitch
                d.text((x + g[0] * sc, y), txt, font=f, fill=(255, 40, 90, A(150)))
                d.text((x - g[0] * sc, y + g[1] * sc * 0.3), txt, font=f, fill=(40, 200, 255, A(150)))
            d.text((x, y), txt, font=f, fill=(235, 250, 255, A(255)))
            if t > 1.0:
                sub = "SYSTEM ONLINE" + (f"  ·  {self.version}" if self.version else "")
                k = min(len(sub), int((t - 1.0) / 0.03) + 1)
                fs = self.font(int(22 * sc), "mono")
                sw = d.textlength(sub, font=fs)
                cursor = "▌" if int(t * 6) % 2 == 0 and k < len(sub) + 1 else ""
                d.text(((W - sw) / 2, y + int(140 * sc)), sub[:k] + cursor, font=fs, fill=cyan + (A(230),))
                bw = int(sw * min(1, (t - 1.0) / 0.6))
                by = y + int(178 * sc)
                d.line(((W - sw) / 2, by, (W - sw) / 2 + bw, by), fill=cyan + (A(200),), width=max(1, int(2 * sc)))
            if self.greeting and t > 2.0:                          # z. B. "WILLKOMMEN ZU HAUSE, SIR. WIE WAR IHR TAG?"
                step = min(0.03, 1.0 / max(1, len(self.greeting)))       # lange Sätze tippen schneller
                k = min(len(self.greeting), int((t - 2.0) / step) + 1)
                fg = self.font(int(30 * sc))
                lines = _wrap(self.greeting, fg, d, W * 0.8)       # lange Sätze auf zwei Zeilen
                shown, gy = k, y + int(205 * sc)
                for ln in lines:
                    part = ln[:max(0, shown)]
                    shown -= len(ln) + 1
                    gw = d.textlength(ln, font=fg)
                    d.text(((W - gw) / 2, gy), part, font=fg, fill=(235, 250, 255, A(245)))
                    gy += int(40 * sc)
        # 5) Partikel fliegen von überall zur Kugel
        if t > 0.8:
            pt = np.clip((t - 0.8 - self.delay) / 1.4, 0, 1)
            e = pt * pt * (3 - 2 * pt)                               # weich beschleunigen/abbremsen
            pos = self.start + (self.end - self.start) * e[:, None]
            prev = self.start + (self.end - self.start) * np.clip(e - 0.08, 0, 1)[:, None]
            r = max(2, int(2.2 * sc))
            light = tuple(min(255, c + 90) for c in col)
            for (x, y), (px, py), b, p in zip(pos, prev, self.bright, pt):
                if p <= 0 or p >= 1:
                    continue
                a = A(255 * b)
                d.line((px, py, x, y), fill=col + (int(a * 0.6),), width=max(1, r - 1))
                d.ellipse((x - r, y - r, x + r, y + r), fill=light + (a,))
        # 6) Ring-Welle, wenn die Kugel entsteht
        if t > 2.0:
            for k in range(3):
                q = (t - 2.0 - k * 0.15) / 0.9
                if 0 < q < 1:
                    rr = self.radius * (0.8 + q * 2.2)
                    cx, cy = self.target
                    d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=cyan + (A(200 * (1 - q)),),
                              width=max(1, int(3 * sc)))
        arr = np.asarray(img, dtype=np.uint8).copy()
        a = arr[..., 3:4].astype(np.uint16)
        arr[..., :3] = (arr[..., :3].astype(np.uint16) * a // 255).astype(np.uint8)    # premultiplied
        return arr


# --------------------------------------------------------------------------
# Windows-Fenster
# --------------------------------------------------------------------------
_WIN32 = {}


def win32():
    """user32/gdi32 mit exakten Typangaben (64-Bit-Handles passen sonst nicht in ctypes' Standard-int)."""
    if _WIN32:
        return _WIN32["u32"], _WIN32["g32"]
    import ctypes
    from ctypes import wintypes as w
    u32, g32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)
    H, P = w.HWND, ctypes.c_void_p

    def proto(dll, name, res, *args):
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = res, list(args)
    proto(u32, "GetDC", P, H)
    proto(u32, "ReleaseDC", ctypes.c_int, H, P)
    proto(u32, "ShowWindow", w.BOOL, H, ctypes.c_int)
    proto(u32, "SetWindowPos", w.BOOL, H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT)
    proto(u32, "IsIconic", w.BOOL, H)
    proto(u32, "IsWindowVisible", w.BOOL, H)
    proto(u32, "GetForegroundWindow", H)
    proto(u32, "SetForegroundWindow", w.BOOL, H)
    proto(u32, "GetWindowThreadProcessId", w.DWORD, H, ctypes.POINTER(w.DWORD))
    proto(u32, "GetWindowTextW", ctypes.c_int, H, w.LPWSTR, ctypes.c_int)
    proto(u32, "GetDpiForWindow", w.UINT, H)
    proto(u32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
    proto(u32, "RegisterHotKey", w.BOOL, H, ctypes.c_int, w.UINT, w.UINT)
    proto(u32, "PeekMessageW", w.BOOL, ctypes.POINTER(w.MSG), H, w.UINT, w.UINT, w.UINT)
    proto(u32, "TranslateMessage", w.BOOL, ctypes.POINTER(w.MSG))
    proto(u32, "DispatchMessageW", ctypes.c_ssize_t, ctypes.POINTER(w.MSG))
    proto(u32, "SystemParametersInfoW", w.BOOL, w.UINT, w.UINT, P, w.UINT)
    proto(u32, "CreateWindowExW", H, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
          ctypes.c_int, ctypes.c_int, H, P, P, P)
    proto(u32, "UpdateLayeredWindow", w.BOOL, H, P, ctypes.POINTER(w.POINT), ctypes.POINTER(w.SIZE), P,
          ctypes.POINTER(w.POINT), w.DWORD, P, w.DWORD)
    proto(u32, "keybd_event", None, w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t)
    proto(g32, "CreateCompatibleDC", P, P)
    proto(g32, "CreateDIBSection", P, P, P, w.UINT, ctypes.POINTER(P), P, w.DWORD)
    proto(g32, "SelectObject", P, P, P)
    proto(g32, "DeleteObject", w.BOOL, P)
    proto(g32, "DeleteDC", w.BOOL, P)
    _WIN32.update(u32=u32, g32=g32)
    return u32, g32

class Overlay:
    """Steuert das Overlay-Fenster. Alle Methoden sind threadsicher und tun außerhalb von Windows nichts."""
    def __init__(self, on_hotkey=None, size=180, corner="top_right"):
        self.on_hotkey = on_hotkey
        self.size = max(120, min(400, int(size)))
        self.corner = corner
        self.state, self.level, self.label = "idle", 0.0, ""
        self.caption, self.caption_until = "", 0.0
        self.want_visible = False
        self.visible = False
        self.hwnd = None
        self.thread = None
        self.ok = False
        self.error = None
        self.hotkeys_ok = []
        self.intro_t0 = None
        self.version = ""
        self.greeting = ""

    # ---- von außen ----
    def start(self, hotkeys=True):
        if not IS_WIN or self.thread:
            return
        self.thread = threading.Thread(target=self._run, args=(hotkeys,), daemon=True, name="nova-overlay")
        self.thread.start()

    def show(self, on=True):
        self.want_visible = bool(on)

    def update(self, state=None, level=None, label=None, caption=None):
        if state:
            self.state = state
        if level is not None:
            self.level = max(0.0, min(1.0, float(level)))
        if label is not None:
            self.label = label
        if caption is not None:
            self.caption = caption.strip()
            self.caption_until = time.time() + min(14, 4 + len(self.caption) / 18) if self.caption else 0

    def play_intro(self):
        """Cyber-Startanimation über den ganzen Bildschirm, danach bleibt die Kugel stehen."""
        self.intro_t0 = time.time() + 0.15

    @property
    def intro_running(self):
        return self.intro_t0 is not None and time.time() - self.intro_t0 < INTRO_SECONDS

    def configure(self, size=None, corner=None):
        if size:
            self.size = max(120, min(400, int(size)))
        if corner:
            self.corner = corner
        self._reposition = True

    # ---- Fenster-Thread ----
    def _run(self, hotkeys):
        try:
            self._create()
            if hotkeys:
                self._register_hotkeys()
            self.ok = True
            self._loop()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            print("Overlay-Fehler:", self.error)

    def _create(self):
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        u32, g32 = win32()
        self.u32, self.g32 = u32, g32
        k32.GetModuleHandleW.restype = ctypes.c_void_p
        try:
            u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))       # Pro-Monitor-DPI: scharf
        except Exception:
            pass
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u32.DefWindowProcW.restype = ctypes.c_ssize_t
        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

        def proc(hwnd, msg, wp, lp):
            if msg == 0x0084:                                         # WM_NCHITTEST -> durchklicken
                return -1                                             # HTTRANSPARENT
            if msg == 0x0021:                                         # WM_MOUSEACTIVATE -> nie aktivieren
                return 3                                              # MA_NOACTIVATE
            return u32.DefWindowProcW(hwnd, msg, wp, lp)
        self._proc = WNDPROC(proc)                                    # Referenz halten!

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]
        hinst = k32.GetModuleHandleW(None)
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._proc, 0, 0, hinst, None, None, None, None,
                         "NovaOverlayWindow", None)
        u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        u32.RegisterClassExW(ctypes.byref(wc))
        ex = 0x00080000 | 0x00000020 | 0x00000008 | 0x00000080 | 0x08000000   # LAYERED|TRANSPARENT|TOPMOST|TOOLWINDOW|NOACTIVATE
        self.hwnd = u32.CreateWindowExW(ex, "NovaOverlayWindow", "Nova Overlay", 0x80000000,   # WS_POPUP
                                        0, 0, 10, 10, None, None, hinst, None)
        if not self.hwnd:
            raise OSError(f"CreateWindowEx fehlgeschlagen ({ctypes.get_last_error()})")
        self._reposition = True

    def _register_hotkeys(self):
        u32 = self.u32
        MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
        for hid, vk, name in ((1, 0x4E, "toggle_window"), (2, 0x20, "listen")):      # N, Leertaste
            if u32.RegisterHotKey(None, hid, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, vk):
                self.hotkeys_ok.append(name)
            else:
                print(f"Tastenkürzel {name} ist schon von einem anderen Programm belegt.")

    def _geometry(self):
        u32 = self.u32
        try:
            dpi = u32.GetDpiForWindow(self.hwnd) or 96
        except Exception:
            dpi = 96
        scale = dpi / 96
        orb = int(self.size * scale)
        w, h = max(orb, int(300 * scale)), orb + int(120 * scale)
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        u32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0)     # SPI_GETWORKAREA (ohne Taskleiste)
        m = int(12 * scale)
        x = rect.right - w - m if "right" in self.corner else rect.left + m
        y = rect.top + m if "top" in self.corner else rect.bottom - h - m
        return x, y, w, h, scale

    def _loop(self):
        import ctypes
        from ctypes import wintypes
        u32, g32 = self.u32, self.g32
        msg = wintypes.MSG()
        orb, last = None, time.time()
        while True:
            while u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):      # PM_REMOVE
                if msg.message == 0x0312 and self.on_hotkey:                # WM_HOTKEY
                    try:
                        self.on_hotkey({1: "toggle_window", 2: "listen"}.get(msg.wParam, ""))
                    except Exception as e:
                        print("Tastenkürzel-Fehler:", e)
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
            intro = self.intro_running
            show = self.want_visible or intro
            if show != self.visible:
                u32.ShowWindow(self.hwnd, 4 if show else 0)               # SW_SHOWNOACTIVATE / SW_HIDE
                self.visible = show
            if not self.visible:
                time.sleep(0.05)
                last = time.time()
                continue
            if self._reposition or orb is None:
                x, y, w, h, scale = self._geometry()
                orb = OrbRenderer(int(self.size * scale), n=int(2600 * min(2.0, scale)))
                self._reposition = False
                self._pos = (x, y, w, h)
                self._scale = scale
                intro_r = None
            now = time.time()
            dt = min(0.05, now - last)
            last = now
            caption = self.caption if now < self.caption_until else ""
            t = max(0.0, now - self.intro_t0) if intro else 0.0
            if intro and t < 2.2:
                img = None                                                # Kugel ist noch unsichtbar -> nicht rechnen
            else:
                img = render_frame(orb, dt, self.state, self.level, self.label, caption,
                                   box=(self._pos[2], self._pos[3]), scale=self._scale)
            if intro:
                sw, sh = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
                # Intro in reduzierter Auflösung rechnen (~1 Mio. Pixel) und hochskalieren – spart viel Rechenzeit
                f = min(1.0, (1_000_000 / max(1, sw * sh)) ** 0.5)
                rw, rh = int(sw * f), int(sh * f)
                x, y, w, h = self._pos
                cx, cy = x + w / 2, y + orb.size / 2
                if intro_r is None or intro_r.W != rw:
                    intro_r = IntroRenderer(rw, rh, (cx * f, cy * f), orb.size * 0.30 * f, self.version,
                                            scale=self._scale * f, greeting=self.greeting)
                frame = intro_r.render(t, color=tuple(orb.color))
                if f != 1.0:
                    from PIL import Image
                    frame = np.asarray(Image.fromarray(frame, "RGBA").resize((sw, sh), Image.BILINEAR))
                frame = frame.copy()
                k = min(1.0, max(0.0, (t - 2.2) / 0.6))                   # die Kugel blendet am Ende ein
                if k > 0 and img is not None:
                    reg = frame[y:y + h, x:x + w].astype(np.float32)
                    o = img.astype(np.float32) * k
                    oa = o[..., 3:4] / 255.0
                    frame[y:y + h, x:x + w] = np.clip(o + reg * (1 - oa), 0, 255).astype(np.uint8)
                self._blit(frame, (0, 0))
            else:
                self._blit(img)
            # immer ganz oben bleiben (andere "Topmost"-Fenster können sich davorschieben)
            u32.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)   # NOSIZE|NOMOVE|NOACTIVATE
            # in Ruhe reichen 20 Bilder/s, beim Zuhören/Sprechen/Denken 30
            calm = not intro and self.state == "idle" and self.level < 0.02 and not caption
            time.sleep(max(0.0, (1 / 20 if calm else 1 / 30) - (time.time() - now)))

    def _blit(self, img, pos=None):
        import ctypes
        from ctypes import wintypes
        u32, g32 = self.u32, self.g32
        h, w = img.shape[:2]
        x, y = pos if pos else (self._pos[0], self._pos[1])
        bgra = np.ascontiguousarray(img[..., [2, 1, 0, 3]])

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]
        screen = u32.GetDC(None)
        mem = g32.CreateCompatibleDC(screen)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        hbmp = g32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            g32.DeleteDC(mem)
            u32.ReleaseDC(None, screen)
            raise OSError("CreateDIBSection fehlgeschlagen")
        ctypes.memmove(bits, bgra.ctypes.data, bgra.nbytes)
        old = g32.SelectObject(mem, hbmp)
        pt_dst, size, pt_src = wintypes.POINT(x, y), wintypes.SIZE(w, h), wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(0, 0, 255, 1)                                    # AC_SRC_OVER, AC_SRC_ALPHA
        u32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(pt_dst), ctypes.byref(size), mem,
                                ctypes.byref(pt_src), 0, ctypes.byref(blend), 2)   # ULW_ALPHA
        g32.SelectObject(mem, old)
        g32.DeleteObject(hbmp)
        g32.DeleteDC(mem)
        u32.ReleaseDC(None, screen)


# --------------------------------------------------------------------------
# Hauptfenster finden / steuern (für Auto-Overlay und Tastenkürzel)
# --------------------------------------------------------------------------
def own_main_window(title):
    """Sichtbares oder minimiertes Top-Level-Fenster dieses Prozesses mit dem Nova-Titel."""
    if not IS_WIN:
        return None
    import ctypes
    from ctypes import wintypes
    u32, _ = win32()
    pid, found = os.getpid(), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _l):
        p = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and u32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            u32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == title:
                found.append(hwnd)
        return True
    u32.EnumWindows(cb, 0)
    return found[0] if found else None


def foreground_is_own():
    if not IS_WIN:
        return True
    import ctypes
    from ctypes import wintypes
    u32, _ = win32()
    fg = u32.GetForegroundWindow()
    p = wintypes.DWORD()
    u32.GetWindowThreadProcessId(fg, ctypes.byref(p))
    return p.value == os.getpid()


def is_minimized(hwnd):
    return bool(hwnd) and bool(win32()[0].IsIconic(hwnd))


def bring_to_front(hwnd):
    u32, _ = win32()
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, 9)                                               # SW_RESTORE
    u32.keybd_event(0x12, 0, 0, 0)                                            # ALT kurz: Vordergrund-Sperre umgehen
    u32.keybd_event(0x12, 0, 2, 0)
    u32.SetForegroundWindow(hwnd)


def minimize(hwnd):
    win32()[0].ShowWindow(hwnd, 6)                                            # SW_MINIMIZE
