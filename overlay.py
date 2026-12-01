"""
Overlay: kleine Partikel-Kugel, die über allen Programmen schwebt (Windows).

- Eigenes, natives Fenster (kein Browser): immer im Vordergrund, durchklickbar (Mausklicks gehen an das
  Programm darunter), bekommt nie den Fokus und erscheint nicht in der Taskleiste.
- Die Partikel werden mit numpy gezeichnet und per UpdateLayeredWindow mit echter Transparenz angezeigt.
- Farbe/Bewegung (bereit, hört zu, denkt, spricht) und kurze Untertitel kommen vom Hauptfenster.
- Tastenkürzel (global): Strg+Alt+N = Nova zeigen/verstecken, Strg+Alt+Leertaste = Zuhören an/aus.

Der Zeichen-Teil (render_frame) funktioniert überall und ist testbar; das Fenster nur unter Windows.
"""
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
        acc = np.zeros((s, s), np.float32)
        for dy, dx, kw in self.kern:
            yy2, xx2 = py + dy, px + dx
            ok = (yy2 >= 0) & (yy2 < s) & (xx2 >= 0) & (xx2 < s)
            np.add.at(acc, (yy2[ok], xx2[ok]), w[ok] * kw)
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


def render_frame(orb, dt, state, level, label="", caption="", font_path=None):
    """Komplettes Overlay-Bild (Kugel + Status + Untertitel) als premultiplied RGBA uint8."""
    from PIL import Image, ImageDraw, ImageFont
    s = orb.size
    W = max(s, 300)
    H = s + 120
    canvas = np.zeros((H, W, 4), np.float32)
    ox = (W - s) // 2
    canvas[:s, ox:ox + s] = orb.frame(dt, state, level)
    if label or caption:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dr = ImageDraw.Draw(layer)

        def font(size):
            for f in ([font_path] if font_path else []) + [r"C:\Windows\Fonts\segoeui.ttf",
                                                          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]:
                try:
                    return ImageFont.truetype(f, size)
                except Exception:
                    pass
            return ImageFont.load_default()
        y = s - 4
        if label:
            f = font(13)
            tw = dr.textlength(label.upper(), font=f)
            col = tuple(int(c) for c in orb.color) + (235,)
            dr.text(((W - tw) / 2, y), label.upper(), font=f, fill=col)
            y += 22
        if caption:
            f = font(14)
            lines = _wrap(caption, f, dr, W - 28)[:4]
            if len(_wrap(caption, f, dr, W - 28)) > 4:
                lines[-1] = lines[-1].rstrip(" .,") + " …"
            h = 20 * len(lines) + 14
            dr.rounded_rectangle((4, y, W - 4, y + h), 12, fill=(11, 16, 32, 215), outline=(255, 255, 255, 40))
            for i, ln in enumerate(lines):
                dr.text((14, y + 7 + i * 20), ln, font=f, fill=(225, 235, 255, 255))
        txt = np.asarray(layer, np.float32)
        ta = txt[..., 3:4] / 255.0
        canvas[..., :3] = txt[..., :3] * ta + canvas[..., :3] * (1 - ta)     # Text über die Kugel legen
        canvas[..., 3:4] = txt[..., 3:4] + canvas[..., 3:4] * (1 - ta)
    return np.clip(canvas, 0, 255).astype(np.uint8)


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
# Windows-Fenster
# --------------------------------------------------------------------------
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
        u32, k32, g32 = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.gdi32
        self.u32, self.g32 = u32, g32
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
        u32.RegisterClassExW(ctypes.byref(wc))
        ex = 0x00080000 | 0x00000020 | 0x00000008 | 0x00000080 | 0x08000000   # LAYERED|TRANSPARENT|TOPMOST|TOOLWINDOW|NOACTIVATE
        u32.CreateWindowExW.restype = wintypes.HWND
        self.hwnd = u32.CreateWindowExW(ex, "NovaOverlayWindow", "Nova Overlay", 0x80000000,   # WS_POPUP
                                        0, 0, 10, 10, None, None, hinst, None)
        if not self.hwnd:
            raise OSError(f"CreateWindowEx fehlgeschlagen ({k32.GetLastError()})")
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
            if self.want_visible != self.visible:
                u32.ShowWindow(self.hwnd, 4 if self.want_visible else 0)   # SW_SHOWNOACTIVATE / SW_HIDE
                self.visible = self.want_visible
            if not self.visible:
                time.sleep(0.05)
                last = time.time()
                continue
            if self._reposition or orb is None:
                x, y, w, h, scale = self._geometry()
                orb = OrbRenderer(int(self.size * scale), n=int(2600 * min(2.0, scale)))
                self._reposition = False
                self._pos = (x, y, w, h)
            now = time.time()
            dt = min(0.05, now - last)
            last = now
            caption = self.caption if now < self.caption_until else ""
            img = render_frame(orb, dt, self.state, self.level, self.label, caption)
            self._blit(img)
            # immer ganz oben bleiben (andere "Topmost"-Fenster können sich davorschieben)
            u32.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)   # NOSIZE|NOMOVE|NOACTIVATE
            time.sleep(max(0.0, 1 / 30 - (time.time() - now)))

    def _blit(self, img):
        import ctypes
        from ctypes import wintypes
        u32, g32 = self.u32, self.g32
        h, w = img.shape[:2]
        x, y = self._pos[0], self._pos[1]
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
        g32.CreateDIBSection.restype = wintypes.HBITMAP
        hbmp = g32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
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
    u32 = ctypes.windll.user32
    pid, found = os.getpid(), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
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
    u32 = ctypes.windll.user32
    fg = u32.GetForegroundWindow()
    p = wintypes.DWORD()
    u32.GetWindowThreadProcessId(fg, ctypes.byref(p))
    return p.value == os.getpid()


def is_minimized(hwnd):
    import ctypes
    return bool(hwnd) and bool(ctypes.windll.user32.IsIconic(hwnd))


def bring_to_front(hwnd):
    import ctypes
    u32 = ctypes.windll.user32
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, 9)                                               # SW_RESTORE
    u32.keybd_event(0x12, 0, 0, 0)                                            # ALT kurz: Vordergrund-Sperre umgehen
    u32.keybd_event(0x12, 0, 2, 0)
    u32.SetForegroundWindow(hwnd)


def minimize(hwnd):
    import ctypes
    ctypes.windll.user32.ShowWindow(hwnd, 6)                                  # SW_MINIMIZE
