"""
NOVA – Sprach-PC-Assistent
--------------------------
Backend: nimmt Text (aus der Spracherkennung im Browser) entgegen, fragt das gewählte
"Gehirn" (Ollama lokal, Google Gemini oder Claude), führt die gewählten PC-Aktionen aus
und schickt die Antwort als Sprache (Edge-TTS) an die Partikel-Oberfläche zurück.

Start:  python server.py   ->   öffnet sich als App-Fenster
"""
import os
import sys

if getattr(sys, "frozen", False) and "--after-update" in sys.argv and os.environ.get("NOVA_FRESH") != "1":
    # MUSS ganz oben stehen, vor allen anderen Imports:
    # Ältere Nova-Versionen starten die neue exe nach einem Update mit ihrer eigenen PyInstaller-Umgebung.
    # Dann läuft die neue aus dem Temp-Ordner (_MEI…) der alten, der gerade gelöscht wird
    # ("No module named '_overlapped'", "static does not exist"). Also sofort sauber neu starten –
    # nur mit eingebauten Modulen, weil Dateien aus dem Temp-Ordner schon fehlen können.
    _env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_MEIPASS", "_PYI_"))}
    _env.update(PYINSTALLER_RESET_ENVIRONMENT="1", NOVA_FRESH="1")
    _args = [sys.executable] + sys.argv[1:]
    _cmd = " ".join('"%s"' % a if " " in a or not a else a for a in _args)
    try:
        import _winapi

        class _StartupInfo:
            dwFlags = 0
            wShowWindow = 0
            hStdInput = hStdOutput = hStdError = None
            lpAttributeList = None
        _h = _winapi.CreateProcess(None, _cmd, None, None, False, 0x00000008 | 0x00000200, _env,
                                   os.path.dirname(sys.executable), _StartupInfo())
        _winapi.CloseHandle(_h[0])
        _winapi.CloseHandle(_h[1])
    except Exception:
        import subprocess
        subprocess.Popen(_args, env=_env, cwd=os.path.dirname(sys.executable), creationflags=0x00000008 | 0x00000200)
    os._exit(0)

import asyncio
import base64
import io
import json
import platform
import re
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

FROZEN = getattr(sys, "frozen", False)                         # True, wenn als Nova.exe gestartet
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))   # gebündelte Dateien

if FROZEN:
    DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "Nova"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    sys.stdout = sys.stderr = open(DATA_DIR / "nova.log", "a", encoding="utf-8", buffering=1)
else:
    DATA_DIR = Path(__file__).parent
ENV_FILE = DATA_DIR / ".env"
load_dotenv(ENV_FILE)

IS_WIN = platform.system() == "Windows"
PORT = int(os.getenv("PORT", "8765"))
MAX_STEPS = 25
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

PROVIDERS = {
    "ollama": "Lokal (Ollama)",
    "gemini": "Google Gemini",
    "claude": "Claude",
}
DEFAULTS = {
    "ASSISTANT_NAME": "Nova",
    "PROVIDER": "",
    "OLLAMA_MODEL": "qwen3:8b",
    "OLLAMA_VISION": "0",
    "GEMINI_MODEL": "auto",
    "CLAUDE_MODEL": "claude-sonnet-5-5",
    "TTS_VOICE": "de-DE-ConradNeural",
    "TTS_RATE": "+8%",
    "CONFIRM_COMMANDS": "1",
    "WINDOW_MODE": "app",       # app = eigenes Programmfenster, edge = Edge-App-Fenster (alt)
    "STT_ENGINE": "whisper",    # whisper = eigene Spracherkennung (lokal), browser = Edge-Spracherkennung
    "STT_MODEL": "small",       # Whisper-Modell: base | small | medium
}
SELFTEST = "--selftest" in sys.argv


WOCHENTAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def now_de():
    n = datetime.now()
    return f"{WOCHENTAGE[n.weekday()]}, {n:%d.%m.%Y %H:%M}"


def cfg(key):
    return os.getenv(key) or DEFAULTS.get(key, "")


def env_quote(v):
    """Werte mit Leerzeichen/Sonderzeichen (z. B. Gerätenamen) in Anführungszeichen für die .env."""
    v = str(v)
    if v and not re.search(r'[\s#"\'\\]', v):
        return v
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_settings(values: dict):
    """Schreibt Einstellungen in die .env (bestehende Zeilen werden ersetzt) und lädt sie neu."""
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    done = set()
    out = []
    for line in lines:
        k = line.split("=", 1)[0].strip()
        if k in values:
            out.append(f"{k}={env_quote(values[k])}")
            done.add(k)
        else:
            out.append(line)
    out += [f"{k}={env_quote(v)}" for k, v in values.items() if k not in done]
    ENV_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    for k, v in values.items():
        os.environ[k] = str(v)


# --------------------------------------------------------------------------
# Ersteinrichtung: Gehirn auswählen
# --------------------------------------------------------------------------
def ollama_installed():
    if IS_WIN:
        p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        if p.exists():
            return str(p)
    from shutil import which
    return which("ollama")


def first_run_setup():
    if cfg("PROVIDER"):
        return
    if os.getenv("ANTHROPIC_API_KEY"):           # alte Installation -> weiter mit Claude
        save_settings({"PROVIDER": "claude"})
        return
    try:
        import tkinter as tk
        import webbrowser
        from tkinter import messagebox
    except ImportError:
        save_settings({"PROVIDER": "ollama"})
        return

    root = tk.Tk()
    root.title("Nova – Einrichtung")
    root.configure(bg="#0b1020")
    root.resizable(False, False)
    fg, bg2, acc = "#d6e6ff", "#141b30", "#3aa8ff"
    choice = tk.StringVar(value="ollama")
    keyvar = tk.StringVar()
    result = {}

    tk.Label(root, text="Welches Gehirn soll Nova benutzen?", font=("Segoe UI", 14, "bold"),
             fg=fg, bg="#0b1020").pack(padx=24, pady=(20, 4), anchor="w")
    tk.Label(root, text="Kannst du später jederzeit über ⚙ in Nova ändern.", font=("Segoe UI", 9),
             fg="#8899bb", bg="#0b1020").pack(padx=24, anchor="w")

    options = [
        ("ollama", "Lokal mit Ollama", "Kostenlos, kein Key, läuft offline auf deinem PC.\n"
                                       "Braucht ca. 8 GB Grafikspeicher, etwas schwächer bei komplexen Aufgaben."),
        ("gemini", "Google Gemini", "Kostenloser Key von Google, sehr gut, kann Screenshots verstehen.\n"
                                    "Anfragen laufen über Google."),
        ("claude", "Claude (Anthropic)", "Am stärksten bei PC-Aufgaben, kostet aber API-Guthaben\n"
                                         "(nicht im Claude-Abo enthalten)."),
    ]
    for val, title, desc in options:
        f = tk.Frame(root, bg=bg2, padx=12, pady=8)
        f.pack(fill="x", padx=24, pady=5)
        tk.Radiobutton(f, text=title, variable=choice, value=val, font=("Segoe UI", 11, "bold"),
                       fg=fg, bg=bg2, selectcolor="#0b1020", activebackground=bg2, activeforeground=acc,
                       command=lambda: refresh()).pack(anchor="w")
        tk.Label(f, text=desc, font=("Segoe UI", 9), fg="#9fb0d0", bg=bg2, justify="left").pack(anchor="w", padx=22)

    keyframe = tk.Frame(root, bg="#0b1020")
    keylabel = tk.Label(keyframe, text="", font=("Segoe UI", 9), fg=fg, bg="#0b1020")
    keylabel.pack(anchor="w")
    row = tk.Frame(keyframe, bg="#0b1020")
    row.pack(fill="x")
    entry = tk.Entry(row, textvariable=keyvar, show="•", width=48, font=("Consolas", 10),
                     bg=bg2, fg=fg, insertbackground=fg, relief="flat")
    entry.pack(side="left", ipady=5)
    links = {"gemini": "https://aistudio.google.com/apikey", "claude": "https://console.anthropic.com/settings/keys"}
    tk.Button(row, text="Key holen ↗", command=lambda: webbrowser.open(links[choice.get()]),
              bg=bg2, fg=acc, relief="flat", cursor="hand2").pack(side="left", padx=6)

    def refresh():
        if choice.get() == "ollama":
            keyframe.pack_forget()
        else:
            keylabel.config(text="Gemini API-Key:" if choice.get() == "gemini" else "Anthropic API-Key:")
            keyframe.pack(fill="x", padx=24, pady=(8, 0), before=startbtn)

    def start():
        c, key = choice.get(), keyvar.get().strip()
        if c == "ollama":
            if not ollama_installed():
                if messagebox.askyesno("Ollama fehlt",
                                       "Ollama ist noch nicht installiert.\n\nDownload-Seite jetzt öffnen?\n"
                                       "(Nach der Installation einfach Nova neu starten – das Modell "
                                       "lädt Nova dann automatisch herunter.)"):
                    webbrowser.open("https://ollama.com/download")
            result["values"] = {"PROVIDER": "ollama"}
        else:
            if not key:
                messagebox.showwarning("Nova", "Bitte gib den API-Key ein.")
                return
            result["values"] = {"PROVIDER": c, "GEMINI_API_KEY" if c == "gemini" else "ANTHROPIC_API_KEY": key}
        root.destroy()

    startbtn = tk.Button(root, text="Nova starten", command=start, font=("Segoe UI", 11, "bold"),
                         bg=acc, fg="#02030a", relief="flat", padx=20, pady=6, cursor="hand2")
    startbtn.pack(pady=18)
    refresh()
    root.mainloop()
    if "values" not in result:
        sys.exit(0)
    save_settings(result["values"])


def ensure_single_instance():
    """Nur eine Nova gleichzeitig (Windows-Mutex). Ein zweiter Start beendet sich still."""
    if not IS_WIN:
        return
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    wait = 15 if "--after-update" in sys.argv else 0     # nach Update: warten, bis die alte Version weg ist
    t0 = time.time()
    while True:
        handle = k32.CreateMutexW(None, False, "Local\\NovaAssistant_SingleInstance")
        if ctypes.get_last_error() != 183:                  # 183 = ERROR_ALREADY_EXISTS
            globals()["_INSTANCE_MUTEX"] = handle           # Handle offen halten, solange Nova läuft
            return
        k32.CloseHandle(ctypes.c_void_p(handle))
        if time.time() - t0 >= wait:
            print(f"{datetime.now():%H:%M:%S} Nova läuft bereits – zweiter Start wird beendet.")
            show_existing_window()
            os._exit(0)
        time.sleep(0.25)


def launch_window(port):
    """Startet das Nova-Fenster (Edge im App-Modus, sonst Standardbrowser)."""
    url = f"http://127.0.0.1:{port}"
    if IS_WIN:
        for exe in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
            if Path(exe).exists():
                subprocess.Popen([exe, f"--app={url}", "--window-size=1280,800",
                                  "--no-first-run", "--no-default-browser-check",
                                  "--autoplay-policy=no-user-gesture-required",
                                  f"--user-data-dir={DATA_DIR / 'edge-profile'}"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
    import webbrowser
    webbrowser.open(url)


def show_existing_window():
    """Zweiter Start: Hat die laufende Nova kein Fenster offen, eins dafür öffnen."""
    t0 = time.time()
    while time.time() - t0 < 20:                    # die erste Nova startet evtl. gerade noch
        for port in range(PORT, PORT + 50):
            try:
                info = httpx.get(f"http://127.0.0.1:{port}/ping", timeout=0.5).json()
            except Exception:
                continue
            if info.get("nova"):
                if info.get("mode") == "app":
                    try:
                        httpx.post(f"http://127.0.0.1:{port}/focus", timeout=2)
                    except Exception:
                        pass
                elif not info.get("clients") and not info.get("opening"):
                    launch_window(port)
                return
        time.sleep(1)


if __name__ == "__main__" and not SELFTEST:
    ensure_single_instance()
if not SELFTEST:
    first_run_setup()


# --------------------------------------------------------------------------
# Werkzeuge, die die KI benutzen darf
# --------------------------------------------------------------------------
TOOLS = [
    {
        "name": "open",
        "description": "Öffnet ein Programm (per Name, z. B. 'Spotify', 'Discord', 'Rechner', 'notepad'), "
                       "eine Datei, einen Ordner oder eine URL.",
        "input_schema": {"type": "object", "properties": {
            "target": {"type": "string", "description": "Programmname, Pfad oder URL"}},
            "required": ["target"]},
    },
    {
        "name": "run_command",
        "description": "Führt einen PowerShell-Befehl (Windows) bzw. bash-Befehl aus und gibt die Ausgabe zurück. "
                       "Für Systemabfragen, Dateien suchen/verschieben, Prozesse, Einstellungen usw. Timeout 60 s.",
        "input_schema": {"type": "object", "properties": {
            "command": {"type": "string"}}, "required": ["command"]},
    },
    {
        "name": "screenshot",
        "description": "Macht ein Bildschirmfoto, damit du siehst, was gerade auf dem PC passiert. "
                       "Koordinaten für 'mouse' beziehen sich auf dieses Bild.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "mouse",
        "description": "Maus-Aktion an Koordinaten aus dem letzten Screenshot.",
        "input_schema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["click", "double_click", "right_click", "move", "scroll_up", "scroll_down"]},
            "x": {"type": "number"}, "y": {"type": "number"},
            "amount": {"type": "integer", "description": "Scroll-Schritte (nur scroll)"}},
            "required": ["action", "x", "y"]},
    },
    {
        "name": "type_text",
        "description": "Tippt Text in das aktuell aktive Fenster (Umlaute funktionieren). Optional danach Enter.",
        "input_schema": {"type": "object", "properties": {
            "text": {"type": "string"}, "enter": {"type": "boolean"}}, "required": ["text"]},
    },
    {
        "name": "press_keys",
        "description": "Drückt eine Tastenkombination, z. B. ['ctrl','c'], ['win','d'], ['alt','tab'], ['enter']. "
                       "Medien/Lautstärke: volumeup, volumedown, volumemute, playpause, nexttrack, prevtrack.",
        "input_schema": {"type": "object", "properties": {
            "keys": {"type": "array", "items": {"type": "string"}},
            "repeat": {"type": "integer", "description": "Wie oft (Standard 1)"}},
            "required": ["keys"]},
    },
    {
        "name": "system_info",
        "description": "CPU-, RAM-, Akku- und Laufwerksauslastung, aktive Fenster und Uhrzeit.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "wait",
        "description": "Wartet ein paar Sekunden (z. B. bis ein Programm geladen ist). Max 15.",
        "input_schema": {"type": "object", "properties": {"seconds": {"type": "number"}}, "required": ["seconds"]},
    },
]

_shot_scale = 1.0  # Bildschirm-Pixel pro Screenshot-Pixel


def _find_shortcut(name: str):
    """Sucht Startmenü-/Desktop-Verknüpfungen, deren Name den Suchbegriff enthält."""
    dirs = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path.home() / "Desktop",
        Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
    ]
    n = name.lower().strip()
    best = None
    for d in dirs:
        if not d.exists():
            continue
        for f in d.rglob("*"):
            if f.suffix.lower() in (".lnk", ".url", ".exe") and n in f.stem.lower():
                score = (0 if f.stem.lower() == n else 1, len(f.stem))
                if best is None or score < best[0]:
                    best = (score, f)
    return best[1] if best else None


def t_open(target: str):
    if re.match(r"^[a-z]+://", target) or target.startswith("www."):
        import webbrowser
        webbrowser.open(target if "://" in target else "https://" + target)
        return f"URL geöffnet: {target}"
    if not IS_WIN:
        subprocess.Popen(["xdg-open", target], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"Geöffnet: {target}"
    try:
        os.startfile(target)  # type: ignore[attr-defined]
        return f"Geöffnet: {target}"
    except OSError:
        sc = _find_shortcut(target)
        if sc:
            os.startfile(str(sc))  # type: ignore[attr-defined]
            return f"Geöffnet über Verknüpfung: {sc.name}"
        return (f"'{target}' nicht gefunden. Tipp: run_command mit "
                f"Get-StartApps | Where-Object Name -like '*{target}*' und dann "
                f"Start-Process 'shell:AppsFolder\\<AppID>'")


def t_run_command(command: str):
    if IS_WIN:
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command]
        flags = 0x08000000  # CREATE_NO_WINDOW
    else:
        args, flags = ["bash", "-lc", command], 0
    try:
        p = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=flags)
    except subprocess.TimeoutExpired:
        return "Timeout nach 60 Sekunden."
    out = p.stdout.decode("utf-8", "replace").strip()
    err = p.stderr.decode("utf-8", "replace").strip()
    res = f"Exit-Code {p.returncode}\n{out}"
    if err:
        res += f"\nFehlerausgabe:\n{err}"
    return res if len(res) < 8000 else res[:4000] + "\n…[gekürzt]…\n" + res[-3500:]


def t_screenshot():
    global _shot_scale
    import pyautogui
    img = pyautogui.screenshot()
    w, h = img.size
    max_w = 1366
    _shot_scale = w / max_w if w > max_w else 1.0
    if _shot_scale != 1.0:
        img = img.resize((max_w, round(h / _shot_scale)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=70)
    return [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                     "data": base64.b64encode(buf.getvalue()).decode()}},
        {"type": "text", "text": f"Screenshot {img.size[0]}x{img.size[1]} (Bildschirm {w}x{h})."},
    ]


def t_mouse(action: str, x: float, y: float, amount: int = 5):
    import pyautogui
    X, Y = int(x * _shot_scale), int(y * _shot_scale)
    if action == "move":
        pyautogui.moveTo(X, Y, duration=0.15)
    elif action == "click":
        pyautogui.click(X, Y)
    elif action == "double_click":
        pyautogui.doubleClick(X, Y)
    elif action == "right_click":
        pyautogui.rightClick(X, Y)
    elif action in ("scroll_up", "scroll_down"):
        pyautogui.moveTo(X, Y)
        pyautogui.scroll((1 if action == "scroll_up" else -1) * 120 * max(1, amount))
    return f"{action} bei ({X},{Y})"


def t_type_text(text: str, enter: bool = False):
    import pyautogui
    import pyperclip
    try:
        old = pyperclip.paste()
    except Exception:
        old = None
    pyperclip.copy(text)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.25)
    if enter:
        pyautogui.press("enter")
    if old is not None:
        try:
            pyperclip.copy(old)
        except Exception:
            pass
    return "Text eingegeben."


def t_press_keys(keys, repeat: int = 1):
    import pyautogui
    keys = [k.lower() for k in keys]
    keys = ["winleft" if k in ("win", "windows") else k for k in keys]
    for _ in range(max(1, min(int(repeat or 1), 50))):
        if len(keys) == 1:
            pyautogui.press(keys[0])
        else:
            pyautogui.hotkey(*keys)
        time.sleep(0.05)
    return f"Gedrückt: {'+'.join(keys)} x{repeat or 1}"


def t_system_info():
    import psutil
    lines = [f"Zeit: {now_de()}",
             f"CPU: {psutil.cpu_percent(interval=0.5)} %",
             f"RAM: {psutil.virtual_memory().percent} % von {psutil.virtual_memory().total / 2**30:.1f} GB"]
    bat = psutil.sensors_battery()
    if bat:
        lines.append(f"Akku: {bat.percent:.0f} % {'(lädt)' if bat.power_plugged else ''}")
    for part in psutil.disk_partitions():
        try:
            u = psutil.disk_usage(part.mountpoint)
            lines.append(f"Laufwerk {part.mountpoint}: {u.free / 2**30:.0f} GB frei von {u.total / 2**30:.0f} GB")
        except Exception:
            pass
    try:
        import pygetwindow as gw
        titles = [t for t in gw.getAllTitles() if t.strip()][:25]
        lines.append("Fenster: " + " | ".join(titles))
    except Exception:
        pass
    return "\n".join(lines)


IMPL = {"open": t_open, "run_command": t_run_command, "screenshot": t_screenshot, "mouse": t_mouse,
        "type_text": t_type_text, "press_keys": t_press_keys, "system_info": t_system_info}


def describe(name, inp):
    return {
        "open": lambda: f"öffne {inp.get('target')}",
        "run_command": lambda: f"Befehl: {inp.get('command')}",
        "screenshot": lambda: "schaue auf den Bildschirm",
        "mouse": lambda: f"Maus {inp.get('action')} ({inp.get('x')}, {inp.get('y')})",
        "type_text": lambda: f"tippe: {inp.get('text', '')[:60]}",
        "press_keys": lambda: f"Tasten: {'+'.join(inp.get('keys', []))}",
        "system_info": lambda: "lese Systeminfos",
        "wait": lambda: f"warte {inp.get('seconds')} s",
    }.get(name, lambda: name)()


async def exec_tool(name, inp, ask):
    if name == "run_command" and cfg("CONFIRM_COMMANDS") == "1":
        if not await ask("Befehl ausführen?", inp.get("command", "")):
            return "Der Nutzer hat die Ausführung abgelehnt."
    if name == "wait":
        await asyncio.sleep(max(0.0, min(float(inp.get("seconds", 1)), 15)))
        return "Gewartet."
    fn = IMPL.get(name)
    if not fn:
        return f"Unbekanntes Werkzeug {name}"
    import inspect
    params = inspect.signature(fn).parameters
    args = {k: v for k, v in (inp or {}).items() if k in params and v is not None}
    missing = [k for k, p in params.items() if p.default is inspect.Parameter.empty and k not in args]
    if missing:
        return f"Fehlende Angabe(n) für {name}: {', '.join(missing)}"
    return await asyncio.to_thread(fn, **args)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "den Link", text)
    text = re.sub(r"[*_#`>|]", "", text)
    return re.sub(r"\s+", " ", text).strip()


async def speak(text, send):
    clean = clean_for_speech(text)
    try:
        import edge_tts
        comm = edge_tts.Communicate(clean, cfg("TTS_VOICE"), rate=cfg("TTS_RATE"))
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
        if not buf:
            raise RuntimeError("keine Audiodaten")
        await send({"type": "audio", "data": base64.b64encode(bytes(buf)).decode()})
    except Exception as e:
        print("TTS-Fallback:", e)
        await send({"type": "noaudio", "text": clean})
    await send({"type": "done"})




# --------------------------------------------------------------------------
# Gehirn: gemeinsame Hilfen
# --------------------------------------------------------------------------
def system_prompt(provider):
    os_name = "Windows" if IS_WIN else platform.system()
    vision = provider != "ollama" or cfg("OLLAMA_VISION") == "1"
    ui_hint = ("- Aufgaben in Fenstern: erst 'screenshot', dann 'mouse'/'type_text'/'press_keys', zum Prüfen noch einmal 'screenshot'.\n"
               if vision else
               "- Du kannst den Bildschirm nicht sehen. Nutze Tastenkürzel (press_keys) und type_text statt Mausklicks.\n")
    p = f"""Du bist {cfg('ASSISTANT_NAME')}, ein Sprachassistent, der direkt auf dem {os_name}-PC des Nutzers läuft und ihn mit Werkzeugen steuern kann.
Deine Antworten werden laut vorgelesen. Antworte deshalb auf Deutsch, locker und kurz (meist 1-3 Sätze), wie in einem echten Gespräch.
Keine Markdown-Formatierung, keine Listen, keine Emojis, keine Code-Blöcke, und lies keine langen Pfade, Befehle oder URLs vor.
Die Eingaben kommen aus einer Spracherkennung und können Hörfehler enthalten; interpretiere sie sinnvoll.

Wenn der Nutzer etwas am PC erledigt haben will, tu es mit den Werkzeugen, statt zu erklären, wie es geht:
- Programme, Dateien, Ordner, Webseiten: 'open'. Für eine Suche öffne direkt die Such-URL (z. B. https://www.youtube.com/results?search_query=...).
- Klappt 'open' nicht, finde die App mit run_command (Get-StartApps).
{ui_hint}- Lautstärke und Musik: press_keys mit volumeup/volumedown (je Druck ca. 2 %, repeat nutzen), volumemute, playpause, nexttrack, prevtrack.
- Systemfragen: system_info oder run_command.
Vor allem, was sich nicht rückgängig machen lässt (Dateien löschen, herunterfahren/neu starten, Nachrichten oder E-Mails senden, Käufe, Sicherheitseinstellungen ändern), fragst du zuerst nach und wartest auf ein Ja.
Sag nach einer Aktion kurz, was du gemacht hast.

Aktuelle Zeit: {now_de()} Uhr. Benutzerordner: {Path.home()}"""
    if provider == "ollama" and cfg("OLLAMA_MODEL").startswith("qwen3"):
        p += "\n/no_think"
    return p


def active_tools(provider):
    if provider == "ollama" and cfg("OLLAMA_VISION") != "1":
        return [t for t in TOOLS if t["name"] not in ("screenshot", "mouse")]
    return TOOLS


def clean_reply(text):
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


class Conversation:
    """Verlauf pro Fenster. Wird beim Wechsel des Gehirns geleert, weil die Formate verschieden sind."""
    def __init__(self):
        self.provider = None
        self.msgs = []

    def for_provider(self, provider):
        if provider != self.provider:
            self.provider, self.msgs = provider, []
        return self.msgs


def trim_history(h, is_start, max_len=40):
    while h and (len(h) > max_len or not is_start(h[0])):
        h.pop(0)


# --------------------------------------------------------------------------
# Gehirn 1: Claude (Anthropic-API)
# --------------------------------------------------------------------------
_anthropic_clients = {}


def anthropic_client():
    import anthropic
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError("Kein Claude-API-Key eingetragen – über ⚙ eintragen oder anderes Gehirn wählen.")
    if key not in _anthropic_clients:
        _anthropic_clients[key] = anthropic.AsyncAnthropic(api_key=key)
    return _anthropic_clients[key]


def claude_strip_old_images(history):
    seen = False
    for msg in reversed(history):
        if msg["role"] != "user" or isinstance(msg["content"], str):
            continue
        for block in msg["content"]:
            if block.get("type") == "tool_result" and isinstance(block.get("content"), list):
                if any(c.get("type") == "image" for c in block["content"]):
                    if seen:
                        block["content"] = [c for c in block["content"] if c.get("type") != "image"] + \
                                           [{"type": "text", "text": "[älterer Screenshot entfernt]"}]
                    seen = True


async def run_claude(text, history, send, ask):
    client = anthropic_client()
    history.append({"role": "user", "content": text})
    for _ in range(MAX_STEPS):
        for attempt in range(3):
            try:
                resp = await client.messages.create(model=cfg("CLAUDE_MODEL"), max_tokens=1500,
                                                    system=system_prompt("claude"), tools=TOOLS, messages=history)
                break
            except Exception as e:
                if attempt == 2 or not is_overloaded(e):
                    raise
                await send({"type": "status", "text": "server überlastet – versuche erneut"})
                await asyncio.sleep(2 * (attempt + 1))
        blocks, texts, uses = [], [], []
        for b in resp.content:
            if b.type == "text" and b.text.strip():
                blocks.append({"type": "text", "text": b.text})
                texts.append(b.text)
            elif b.type == "tool_use":
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
                uses.append(b)
        reply = " ".join(texts).strip() or "Erledigt."
        history.append({"role": "assistant", "content": blocks or [{"type": "text", "text": reply}]})
        if not uses:
            return reply
        results = []
        for u in uses:
            out = await run_tool(u.name, u.input, send, ask)
            results.append({"type": "tool_result", "tool_use_id": u.id, "content": out})
        history.append({"role": "user", "content": results})
        claude_strip_old_images(history)
        await send({"type": "status", "text": "denkt nach"})
    history.append({"role": "assistant", "content": [{"type": "text", "text": "Abgebrochen."}]})
    return "Das hat zu viele Schritte gebraucht, ich habe abgebrochen."


# --------------------------------------------------------------------------
# Gehirn 2 + 3: Gemini und Ollama (beide über die OpenAI-kompatible Schnittstelle)
# --------------------------------------------------------------------------
_gemini_model_cache = {}


async def gemini_model(client):
    m = cfg("GEMINI_MODEL")
    if m and m != "auto":
        return m
    if "auto" in _gemini_model_cache:
        return _gemini_model_cache["auto"]
    chosen = "gemini-flash-latest"
    try:
        models = await client.models.list()
        ids = [x.id.replace("models/", "") for x in models.data]
        bad = ("lite", "image", "tts", "audio", "live", "embedding", "exp", "thinking", "8b")
        cands = []
        for i in ids:
            mm = re.match(r"gemini-(\d+(?:\.\d+)?)-flash", i)
            if mm and not any(b in i for b in bad):
                cands.append((float(mm.group(1)), "preview" not in i, -len(i), i))
        if cands:
            ranked = [c[3] for c in sorted(cands, reverse=True)]
            chosen = ranked[0]
            _gemini_model_cache["fallbacks"] = ranked[1:4] + ["gemini-flash-latest"]
    except Exception as e:
        print("Gemini-Modellliste:", e)
    print("Gemini-Modell:", chosen)
    _gemini_model_cache["auto"] = chosen
    return chosen


def gemini_fallbacks(current):
    """Ausweichmodelle, wenn das gewählte Gemini-Modell gerade überlastet ist."""
    out = [m for m in _gemini_model_cache.get("fallbacks", ["gemini-flash-latest"]) if m != current]
    return list(dict.fromkeys(out))


def is_overloaded(e):
    """Vorübergehende Serverprobleme (überlastet / nicht erreichbar) – lohnt sich nochmal zu versuchen."""
    code = getattr(e, "status_code", None)
    low = str(e).lower()
    return code in (500, 502, 503, 504, 529) or any(
        w in low for w in ("overloaded", "unavailable", "503", "high demand", "try again later"))


async def create_with_retry(provider, client, model, send, **kw):
    """Fragt das Modell; bei Überlastung bis zu 3x mit Pause neu, danach (Gemini) ein Ausweichmodell."""
    models = [model] + (gemini_fallbacks(model) if provider == "gemini" and cfg("GEMINI_MODEL") in ("", "auto") else [])
    last_err = None
    for mi, m in enumerate(models):
        for attempt in range(3):
            try:
                resp = await client.chat.completions.create(model=m, **kw)
                if m != model:
                    print(f"Gemini: weiche dauerhaft auf {m} aus ({model} überlastet)")
                    _gemini_model_cache["auto"] = m
                return resp, m
            except Exception as e:
                if not is_overloaded(e):
                    raise
                last_err = e
                print(f"Überlastet ({m}, Versuch {attempt + 1}):", repr(e)[:200])
                if attempt < 2:
                    await send({"type": "status", "text": "server überlastet – versuche erneut"})
                    await asyncio.sleep(2 * (attempt + 1))
        if mi + 1 < len(models):
            await send({"type": "tool", "text": f"{m} ist überlastet – nehme {models[mi + 1]}"})
    raise last_err


async def ollama_ready(send):
    """Prüft, ob Ollama läuft und das Modell da ist – startet/lädt es sonst."""
    model = cfg("OLLAMA_MODEL")
    async with httpx.AsyncClient(timeout=5) as h:
        try:
            tags = (await h.get(f"{OLLAMA_URL}/api/tags")).json()
        except Exception:
            exe = ollama_installed()
            if not exe:
                raise RuntimeError("Ollama ist nicht installiert. Hol es dir auf ollama.com/download "
                                   "und starte Nova danach neu – oder wähle über ⚙ ein anderes Gehirn.")
            await send({"type": "status", "text": "starte Ollama"})
            subprocess.Popen([exe, "serve"], creationflags=0x08000000 if IS_WIN else 0,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(30):
                await asyncio.sleep(1)
                try:
                    tags = (await h.get(f"{OLLAMA_URL}/api/tags")).json()
                    break
                except Exception:
                    pass
            else:
                raise RuntimeError("Ollama startet nicht. Starte die Ollama-App einmal von Hand.")
    names = {m["name"] for m in tags.get("models", [])}
    if model in names or f"{model}:latest" in names:
        return
    await send({"type": "tool", "text": f"lade KI-Modell {model} herunter (einmalig, ein paar GB)…"})
    async with httpx.AsyncClient(timeout=None) as h:
        async with h.stream("POST", f"{OLLAMA_URL}/api/pull", json={"name": model}) as r:
            last = -1
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                d = json.loads(line)
                if d.get("error"):
                    raise RuntimeError(f"Modell konnte nicht geladen werden: {d['error']}")
                if d.get("total") and d.get("completed"):
                    pct = int(d["completed"] * 100 / d["total"])
                    if pct != last and pct % 5 == 0:
                        last = pct
                        await send({"type": "status", "text": f"lädt modell {pct} %"})
    await send({"type": "tool", "text": "Modell fertig geladen."})


def openai_client(provider):
    from openai import AsyncOpenAI
    if provider == "gemini":
        key = os.getenv("GEMINI_API_KEY", "")
        if not key:
            raise RuntimeError("Kein Gemini-API-Key eingetragen – über ⚙ eintragen.")
        return AsyncOpenAI(api_key=key, base_url=GEMINI_URL)
    return AsyncOpenAI(api_key="ollama", base_url=f"{OLLAMA_URL}/v1", timeout=300)


def oa_strip_old_images(history):
    seen = False
    for msg in reversed(history):
        if msg["role"] == "user" and isinstance(msg["content"], list):
            if seen:
                msg["content"] = "[älterer Screenshot entfernt]"
            seen = True


async def run_openai_style(provider, text, history, send, ask):
    client = openai_client(provider)
    if provider == "ollama":
        await ollama_ready(send)
        model = cfg("OLLAMA_MODEL")
    else:
        model = await gemini_model(client)
    tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                               "parameters": t["input_schema"]}} for t in active_tools(provider)]
    limit = 4000 if provider == "ollama" else 8000
    history.append({"role": "user", "content": text})

    for _ in range(MAX_STEPS):
        msgs = [{"role": "system", "content": system_prompt(provider)}] + history
        resp, model = await create_with_retry(provider, client, model, send, messages=msgs, tools=tools)
        m = resp.choices[0].message
        reply = clean_reply(m.content)
        entry = {"role": "assistant", "content": reply or (None if m.tool_calls else "")}
        if m.tool_calls:
            # model_dump behält Zusatzfelder (z. B. Geminis thought_signature), die zurückgeschickt werden müssen
            entry["tool_calls"] = [tc.model_dump(exclude_none=True) for tc in m.tool_calls]
        history.append(entry)
        if not m.tool_calls:
            return reply or "Erledigt."

        images = []
        for tc in m.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            out = await run_tool(tc.function.name, args, send, ask)
            if isinstance(out, list):
                images += [c["source"]["data"] for c in out if c.get("type") == "image"]
                out = " ".join(c.get("text", "") for c in out if c.get("type") == "text") or "ok"
            history.append({"role": "tool", "tool_call_id": tc.id, "name": tc.function.name,
                            "content": str(out)[:limit]})
        if images:
            history.append({"role": "user", "content": [
                {"type": "text", "text": "Hier ist der angeforderte Screenshot."},
                *({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{d}"}} for d in images)]})
            oa_strip_old_images(history)
        await send({"type": "status", "text": "denkt nach"})
    history.append({"role": "assistant", "content": "Abgebrochen."})
    return "Das hat zu viele Schritte gebraucht, ich habe abgebrochen."


# --------------------------------------------------------------------------
# Spracherkennung (Whisper, lokal) – das eigene Programmfenster hat keine Edge-Spracherkennung
# --------------------------------------------------------------------------
import threading

STT = {"model": None, "name": None, "state": "idle", "error": None}
_stt_lock = threading.Lock()
STT_SIZES = {"base": "ca. 150 MB", "small": "ca. 500 MB", "medium": "ca. 1,5 GB"}
# Typische Whisper-"Halluzinationen" bei Stille/Rauschen (stammen aus Untertitel-Trainingsdaten)
STT_JUNK = ("untertitel", "amara.org", "vielen dank für's zuschauen", "vielen dank fürs zuschauen",
            "danke fürs zuschauen", "bis zum nächsten mal", "swr 20", "zdf", "copyright")


def stt_model():
    """Lädt das Whisper-Modell (beim ersten Mal wird es heruntergeladen)."""
    name = cfg("STT_MODEL") if cfg("STT_MODEL") in STT_SIZES else "small"
    with _stt_lock:
        if STT["model"] is None or STT["name"] != name:
            STT.update(state="loading", error=None, model=None)
            try:
                os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from faster_whisper import WhisperModel
                print(f"Spracherkennung: lade Whisper-{name} …")
                STT["model"] = WhisperModel(name, device="cpu", compute_type="int8",
                                            download_root=str(DATA_DIR / "whisper"),
                                            cpu_threads=max(2, min(8, (os.cpu_count() or 4) // 2)))
                STT.update(name=name, state="ready")
                print("Spracherkennung bereit.")
            except Exception as e:
                STT.update(state="error", error=f"{type(e).__name__}: {e}")
                print("Spracherkennung-Fehler:", STT["error"])
                raise
    return STT["model"]


def stt_preload():
    if cfg("STT_ENGINE") == "whisper":
        try:
            stt_model()
        except Exception:
            pass


def transcribe(pcm16: bytes) -> str:
    import numpy as np
    audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
    if audio.size < 16000 * 0.3:
        return ""
    model = stt_model()
    with _stt_lock:
        segs, _info = model.transcribe(audio, language="de", beam_size=2, vad_filter=True,
                                       vad_parameters={"min_silence_duration_ms": 400},
                                       condition_on_previous_text=False, hotwords=cfg("ASSISTANT_NAME"))
        parts = [sg.text for sg in segs if sg.no_speech_prob < 0.6 and sg.avg_logprob > -1.0]
    text = " ".join(t.strip() for t in parts).strip()
    low = text.lower()
    if not re.search(r"\w", low) or any(j in low for j in STT_JUNK):
        return ""
    return text


# --------------------------------------------------------------------------
# Ablauf pro Nachricht
# --------------------------------------------------------------------------
async def run_tool(name, inp, send, ask):
    await send({"type": "tool", "text": describe(name, inp)})
    try:
        return await exec_tool(name, inp, ask)
    except Exception as e:
        return f"Fehler: {type(e).__name__}: {e}"


def friendly_error(e):
    s = f"{type(e).__name__}: {e}"
    low = s.lower()
    if "401" in s or "authentication" in low or "api key not valid" in low or "api_key_invalid" in low:
        return "Der API-Key wurde abgelehnt – bitte über ⚙ prüfen."
    if "429" in s or "rate" in low and "limit" in low or "quota" in low:
        return "Limit erreicht (zu viele Anfragen). Kurz warten und nochmal versuchen."
    if is_overloaded(e):
        return ("Die Server der KI sind gerade überlastet (Fehler 503). Das liegt nicht an dir – "
                "versuch es in ein, zwei Minuten nochmal oder wechsle über ⚙ das Gehirn.")
    if "connect" in low and "11434" in low:
        return "Ollama antwortet nicht. Läuft die Ollama-App?"
    if "does not support tools" in low:
        return f"Das Modell {cfg('OLLAMA_MODEL')} kann keine Werkzeuge benutzen – wähle über ⚙ z. B. qwen3:8b."
    return s


async def handle(text, conv, send, ask):
    provider = cfg("PROVIDER") or "ollama"
    history = conv.for_provider(provider)
    snap = len(history)
    await send({"type": "status", "text": "denkt nach"})
    try:
        if provider == "claude":
            reply = await run_claude(text, history, send, ask)
        else:
            reply = await run_openai_style(provider, text, history, send, ask)
    except BaseException:              # auch bei Abbruch (Stopp) den halben Verlauf verwerfen
        del history[snap:]
        raise
    finally:
        if provider == "claude":
            trim_history(history, lambda m: m["role"] == "user" and isinstance(m["content"], str))
        else:
            trim_history(history, lambda m: m["role"] == "user" and isinstance(m["content"], str)
                         and not m["content"].startswith("["))
    await send({"type": "reply", "text": reply})
    await speak(reply, send)


# --------------------------------------------------------------------------
# Web-Server
# --------------------------------------------------------------------------
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    tasks = [asyncio.create_task(shutdown_watcher())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
CLIENTS = set()
LIFE = {"seen_client": False, "last_client": time.time(), "window_opened": 0.0, "port": PORT}


async def shutdown_watcher():
    """Beendet Nova, wenn 20 s lang keine Nova-Seite mehr verbunden war (Fenster geschlossen)."""
    if os.getenv("OPEN_WINDOW", "1") != "1" or SELFTEST:
        return
    started = time.time()
    while True:
        await asyncio.sleep(5)
        if WINDOW["win"] or LIFE.get("app_mode"):   # eigenes Fenster: Nova endet, wenn das Fenster zu ist
            started = LIFE["last_client"] = time.time()
            continue
        # Nach einem Update verbindet sich normalerweise das alte Fenster neu. Passiert das nicht,
        # öffnet Nova selbst ein Fenster, statt unsichtbar im Hintergrund zu laufen.
        if not LIFE["seen_client"] and not LIFE["window_opened"] and time.time() - started > 45:
            import threading
            threading.Thread(target=open_window, args=(LIFE["port"], False), daemon=True).start()
        if CLIENTS:
            LIFE["last_client"] = time.time()
        elif LIFE["seen_client"] and UPDATE.get("state") != "restarting" \
                and time.time() - LIFE["last_client"] > 20:
            print(f"{datetime.now():%H:%M:%S} Kein Fenster mehr offen – Nova beendet sich.")
            os._exit(0)


@app.get("/")
async def index():
    return FileResponse(BASE / "static" / "index.html")


def public_config():
    p = cfg("PROVIDER") or "ollama"
    model = {"ollama": cfg("OLLAMA_MODEL"), "gemini": cfg("GEMINI_MODEL"), "claude": cfg("CLAUDE_MODEL")}[p]
    return {
        "name": cfg("ASSISTANT_NAME"), "provider": p, "providerLabel": PROVIDERS.get(p, p), "model": model,
        "OLLAMA_MODEL": cfg("OLLAMA_MODEL"), "OLLAMA_VISION": cfg("OLLAMA_VISION") == "1",
        "GEMINI_MODEL": cfg("GEMINI_MODEL"), "CLAUDE_MODEL": cfg("CLAUDE_MODEL"),
        "TTS_VOICE": cfg("TTS_VOICE"), "CONFIRM_COMMANDS": cfg("CONFIRM_COMMANDS") == "1",
        "MIC_DEVICE": cfg("MIC_DEVICE"), "CAM_DEVICE": cfg("CAM_DEVICE"),
        "STT_ENGINE": cfg("STT_ENGINE"), "STT_MODEL": cfg("STT_MODEL"), "WINDOW_MODE": cfg("WINDOW_MODE"),
        "appWindow": bool(WINDOW["win"]),
        "hasGeminiKey": bool(os.getenv("GEMINI_API_KEY")), "hasClaudeKey": bool(os.getenv("ANTHROPIC_API_KEY")),
        "ollamaInstalled": bool(ollama_installed()), "version": _bundled_text("version.txt", "dev"),
    }


@app.get("/ping")
async def ping():
    """Für einen zweiten Start: Läuft hier Nova, und ist schon ein Fenster offen?"""
    return JSONResponse({"nova": True, "clients": len(CLIENTS), "mode": "app" if WINDOW["win"] else "edge",
                         "opening": time.time() - LIFE["window_opened"] < 30})


@app.get("/config")
async def config():
    return JSONResponse(public_config())


@app.post("/settings")
async def settings(req: Request):
    data = await req.json()
    allowed = {"PROVIDER", "OLLAMA_MODEL", "GEMINI_MODEL", "CLAUDE_MODEL", "TTS_VOICE", "ASSISTANT_NAME",
               "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "STT_ENGINE", "STT_MODEL", "WINDOW_MODE"}
    values = {k: str(v).strip() for k, v in data.items() if k in allowed and str(v).strip()}
    for k in ("MIC_DEVICE", "CAM_DEVICE"):          # leer = Windows-Standardgerät
        if k in data:
            values[k] = re.sub(r"[\r\n]", " ", str(data[k] or "")).strip()
    if "OLLAMA_VISION" in data:
        values["OLLAMA_VISION"] = "1" if data["OLLAMA_VISION"] else "0"
    if "CONFIRM_COMMANDS" in data:
        values["CONFIRM_COMMANDS"] = "1" if data["CONFIRM_COMMANDS"] else "0"
    if values.get("PROVIDER") and values["PROVIDER"] not in PROVIDERS:
        return JSONResponse({"error": "unbekanntes Gehirn"}, status_code=400)
    if values.get("STT_ENGINE", "whisper") not in ("whisper", "browser") or \
            values.get("STT_MODEL", "small") not in STT_SIZES or values.get("WINDOW_MODE", "app") not in ("app", "edge"):
        return JSONResponse({"error": "ungültiger Wert"}, status_code=400)
    save_settings(values)
    _gemini_model_cache.clear()
    if cfg("STT_ENGINE") == "whisper" and STT["name"] != cfg("STT_MODEL"):
        threading.Thread(target=stt_preload, daemon=True).start()
    return JSONResponse(public_config())


@app.post("/open-sound-settings")
async def open_sound_settings():
    try:
        t_open("ms-settings:sound" if IS_WIN else "about:blank")
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)
    return JSONResponse({"ok": True})


async def stt_job(msg, send):
    try:
        if STT["state"] != "ready":
            await send({"type": "stt_status", "text": f"lade Spracherkennung (einmalig {STT_SIZES.get(cfg('STT_MODEL'), '')})…"})
        pcm = base64.b64decode(msg.get("data") or "")
        text = await asyncio.to_thread(transcribe, pcm)
        await send({"type": "transcript", "text": text, "id": msg.get("id")})
    except Exception as e:
        await send({"type": "transcript", "text": "", "id": msg.get("id"),
                    "error": f"Spracherkennung fehlgeschlagen: {type(e).__name__}: {e}"})


WINDOW = {"win": None}


@app.post("/focus")
async def focus():
    """Zweiter Start der Nova.exe: vorhandenes Fenster nach vorne holen."""
    w = WINDOW["win"]
    if w:
        try:
            w.restore()
            w.show()
            w.on_top = True
            await asyncio.sleep(0.3)
            w.on_top = False
        except Exception as e:
            print("Fokus:", e)
    return JSONResponse({"ok": bool(w)})


@app.get("/stt/status")
async def stt_status():
    return JSONResponse({k: STT[k] for k in ("name", "state", "error")})


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    CLIENTS.add(ws)
    LIFE["seen_client"] = True
    conv, pending = Conversation(), {}
    queue: asyncio.Queue = asyncio.Queue()
    lock = asyncio.Lock()

    async def send(obj):
        async with lock:
            await ws.send_json(obj)

    async def ask(title, detail):
        cid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        pending[cid] = fut
        await send({"type": "confirm", "id": cid, "title": title, "detail": detail})
        try:
            return await asyncio.wait_for(fut, 120)
        except asyncio.TimeoutError:
            return False
        finally:
            pending.pop(cid, None)

    current = {"job": None}

    async def worker():
        while True:
            item = await queue.get()
            if item is None:                       # "neues Gespräch" – erst nach laufender Anfrage leeren
                conv.msgs.clear()
                continue
            job = asyncio.create_task(handle(item, conv, send, ask))
            current["job"] = job
            try:
                await job
            except asyncio.CancelledError:
                if not job.cancelled():            # der Worker selbst wurde beendet (Fenster zu)
                    raise
                await send({"type": "stopped"})
            except Exception as e:
                print("Fehler:", repr(e))
                await send({"type": "error", "text": friendly_error(e)})
            finally:
                current["job"] = None

    def stop_current():
        for fut in pending.values():               # offene Rückfragen als "Nein" beantworten
            if not fut.done():
                fut.set_result(False)
        while not queue.empty():
            queue.get_nowait()
        if current["job"] and not current["job"].done():
            current["job"].cancel()

    task = asyncio.create_task(worker())
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "user" and str(msg.get("text", "")).strip():
                await queue.put(str(msg["text"]).strip())
            elif kind == "confirm_reply":
                fut = pending.get(msg.get("id"))
                if fut and not fut.done():
                    fut.set_result(bool(msg.get("ok")))
            elif kind == "audio_in":
                asyncio.create_task(stt_job(msg, send))
            elif kind == "stop":
                stop_current()
            elif kind == "reset":
                stop_current()
                await queue.put(None)
                await send({"type": "status", "text": "neues Gespräch"})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        CLIENTS.discard(ws)
        LIFE["last_client"] = time.time()
        if current["job"]:
            current["job"].cancel()
        task.cancel()


# --------------------------------------------------------------------------
# Auto-Updater über GitHub-Releases
# --------------------------------------------------------------------------
def _bundled_text(name, default=""):
    try:
        return (BASE / name).read_text(encoding="utf-8-sig").strip() or default
    except Exception:
        return default


VERSION = _bundled_text("version.txt", "dev")
UPDATE_REPO = os.getenv("UPDATE_REPO") or _bundled_text("update_repo.txt")   # z. B. "deinname/nova"
EXE_PATH = Path(sys.executable) if FROZEN else None
EDGE_PROC = None
UPDATE = {"available": False, "latest": None, "notes": "", "url": None, "digest": None,
          "page": None, "state": "idle", "progress": 0, "error": None, "checked": None}


def _vtuple(v):
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums[:4]) if nums else (0,)


def _valid_repo(repo):
    return bool(re.fullmatch(r"[\w.-]+/[\w.-]+", repo or "")) and "DEIN" not in repo.upper()


async def check_update():
    if not _valid_repo(UPDATE_REPO):
        UPDATE.update(error="Kein GitHub-Repo eingetragen (update_repo.txt).")
        return UPDATE
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as h:
            r = await h.get(f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
                            headers={"Accept": "application/vnd.github+json", "User-Agent": "Nova-Updater"})
        if r.status_code == 404:
            UPDATE.update(error="Noch kein Release auf GitHub gefunden.", checked=time.time())
            return UPDATE
        r.raise_for_status()
        rel = r.json()
        tag = rel.get("tag_name", "")
        asset = next((a for a in rel.get("assets", []) if a.get("name", "").lower() == "nova.exe"), None)
        newer = VERSION == "dev" or _vtuple(tag) > _vtuple(VERSION)
        UPDATE.update(latest=tag, notes=(rel.get("body") or "")[:1500], page=rel.get("html_url"),
                      url=asset and asset.get("browser_download_url"), digest=asset and asset.get("digest"),
                      available=bool(newer and asset), error=None if asset else "Release hat noch keine Nova.exe "
                      "(GitHub baut sie evtl. gerade – ein paar Minuten warten).", checked=time.time())
        print(f"Update-Check: installiert {VERSION}, neueste {tag}, Update: {UPDATE['available']}")
    except Exception as e:
        UPDATE.update(error=f"Update-Prüfung fehlgeschlagen: {e}", checked=time.time())
    return UPDATE


async def install_update():
    """Lädt die neue Nova.exe, tauscht sie gegen die laufende aus und startet neu."""
    import hashlib
    if not FROZEN:
        raise RuntimeError("Automatisches Installieren geht nur in der Nova.exe.")
    if not UPDATE.get("url"):
        raise RuntimeError("Kein Update zum Installieren gefunden.")
    UPDATE.update(state="downloading", progress=0, error=None)
    new_path = EXE_PATH.with_name("Nova.new.exe")
    old_path = EXE_PATH.with_name("Nova.old.exe")
    sha = hashlib.sha256()
    async with httpx.AsyncClient(timeout=None, follow_redirects=True) as h:
        async with h.stream("GET", UPDATE["url"], headers={"User-Agent": "Nova-Updater"}) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            done = 0
            with open(new_path, "wb") as f:
                async for chunk in r.aiter_bytes(1 << 16):
                    f.write(chunk)
                    sha.update(chunk)
                    done += len(chunk)
                    if total:
                        UPDATE["progress"] = int(done * 100 / total)
    digest = UPDATE.get("digest") or ""
    if digest.startswith("sha256:") and digest[7:].lower() != sha.hexdigest():
        new_path.unlink(missing_ok=True)
        UPDATE.update(state="idle", error="Download beschädigt (Prüfsumme falsch) – Update abgebrochen.")
        raise RuntimeError(UPDATE["error"])
    if new_path.stat().st_size < 5_000_000:
        new_path.unlink(missing_ok=True)
        raise RuntimeError("Download unvollständig – Update abgebrochen.")

    UPDATE["state"] = "restarting"
    old_path.unlink(missing_ok=True)
    os.replace(EXE_PATH, old_path)       # laufende .exe darf umbenannt werden
    os.replace(new_path, EXE_PATH)
    print(f"Update installiert ({UPDATE['latest']}) – starte neu.")

    def restart():
        time.sleep(1.0)                  # Antwort an das Fenster noch rausschicken
        relaunch_after_update()
    import threading
    threading.Thread(target=restart, daemon=True).start()


def relaunch_after_update(old_style=False):
    """Startet die (neue) Nova.exe und beendet diese Instanz.
    Die neue exe muss sich frisch entpacken. Ohne saubere Umgebung würde sie den Temp-Ordner (_MEI…)
    dieser Instanz weiterbenutzen, der beim Beenden gelöscht wird. old_style = Verhalten alter
    Versionen nachstellen (nur für den Build-Test)."""
    if old_style:
        subprocess.Popen([str(EXE_PATH), "--after-update"], cwd=str(EXE_PATH.parent))
        os._exit(0)
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        except Exception:
            pass
    subprocess.Popen([str(EXE_PATH), "--after-update"], cwd=str(EXE_PATH.parent), env=fresh_env(),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=0x00000008 | 0x00000200 if IS_WIN else 0)  # DETACHED + NEW_GROUP
    os._exit(0)


def fresh_env():
    """Umgebung ohne PyInstaller-Variablen der laufenden Nova (für einen sauberen Neustart)."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_MEIPASS", "_PYI_"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env["NOVA_FRESH"] = "1"
    return env


def cleanup_old_exe():
    if FROZEN:
        for _ in range(10):
            try:
                EXE_PATH.with_name("Nova.old.exe").unlink(missing_ok=True)
                EXE_PATH.with_name("Nova.new.exe").unlink(missing_ok=True)
                return
            except PermissionError:
                time.sleep(0.5)


@app.get("/update/status")
async def update_status(check: int = 0):
    if check or UPDATE["checked"] is None:
        await check_update()
    return JSONResponse({**UPDATE, "version": VERSION, "repo": UPDATE_REPO if _valid_repo(UPDATE_REPO) else "",
                         "canInstall": FROZEN})


@app.post("/update/install")
async def update_install():
    try:
        await install_update()
        return JSONResponse({"ok": True})
    except Exception as e:
        UPDATE.update(state="idle", error=str(e))
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


def show_error(title, text):
    """Zeigt einen Fehler als Fenster (wichtig, weil die .exe keine Konsole hat)."""
    print(f"[{title}] {text}")
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk(); r.withdraw()
        messagebox.showerror(title, text)
        r.destroy()
    except Exception:
        pass


def port_free(port):
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def nova_running_on(port):
    try:
        return "provider" in httpx.get(f"http://127.0.0.1:{port}/config", timeout=1.5).json()
    except Exception:
        return False


def wait_for_server(port, timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/config", timeout=1).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def open_window(port, wait=True):
    """Öffnet Nova als eigenes App-Fenster in Edge – erst, wenn der Server wirklich antwortet."""
    LIFE["window_opened"] = time.time()
    if wait and not wait_for_server(port):
        show_error("Nova", "Der Nova-Server ist nicht gestartet.\n\nDetails stehen in:\n" + str(DATA_DIR / "nova.log"))
        os._exit(1)
    LIFE["window_opened"] = time.time()
    launch_window(port)   # Nova beendet sich über shutdown_watcher, sobald das Fenster zu ist


def make_server(port):
    import uvicorn
    ucfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None,
                          ws=("websockets-sansio" if "websockets-sansio" in uvicorn.config.WS_PROTOCOLS
                              else "websockets") if FROZEN else "auto", http="h11" if FROZEN else "auto",
                          loop="asyncio")
    return uvicorn.Server(ucfg)


def run_app_window(port):
    """Nova als eigenes Programmfenster (WebView2, ohne Edge-Browser). False = nicht möglich."""
    try:
        import webview
    except Exception as e:
        print("Programmfenster nicht verfügbar (pywebview):", repr(e))
        return False
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        "--disable-features=ElasticOverscroll --autoplay-policy=no-user-gesture-required "
        "--use-fake-ui-for-media-stream")
    if not wait_for_server(port):
        show_error("Nova", "Der Nova-Server ist nicht gestartet.\n\nDetails stehen in:\n" + str(DATA_DIR / "nova.log"))
        os._exit(1)
    try:
        win = webview.create_window(cfg("ASSISTANT_NAME"), f"http://127.0.0.1:{port}/?app=1", width=1280, height=800,
                                    min_size=(760, 520), background_color="#02030a")
        WINDOW["win"] = win
        LIFE["app_mode"] = True
        webview.start(gui="edgechromium" if IS_WIN else None, private_mode=False,
                      storage_path=str(DATA_DIR / "webview"))
    except Exception as e:
        print("Programmfenster fehlgeschlagen – nehme Edge:", repr(e))
        WINDOW["win"] = None
        LIFE["app_mode"] = False
        return False
    return True


def selftest():
    """Wird vom GitHub-Build aufgerufen (Nova.exe --selftest): prüft, ob alles in der exe steckt."""
    results, ok = [], True

    def check(name, fn):
        nonlocal ok
        t0 = time.time()
        try:
            info = fn()
            results.append(f"OK    {name} ({time.time() - t0:.1f}s) {info or ''}")
        except Exception as e:
            ok = False
            results.append(f"FEHLER {name}: {type(e).__name__}: {e}")

    def static_files():
        for f in ("index.html", "three.module.min.js"):
            if not (BASE / "static" / f).exists():
                raise FileNotFoundError(f)

    def server():
        port = next(p for p in range(PORT + 100, PORT + 150) if port_free(p))
        srv = make_server(port)
        threading.Thread(target=srv.run, daemon=True).start()
        if not wait_for_server(port, 20):
            raise RuntimeError("Server antwortet nicht")
        r = httpx.get(f"http://127.0.0.1:{port}/static/three.module.min.js", timeout=5)
        r.raise_for_status()
        srv.should_exit = True
        return f"Port {port}"

    def window_libs():
        import webview  # noqa: F401
        if IS_WIN:
            import clr  # noqa: F401  (pythonnet für WebView2)
            from webview.platforms import winforms  # noqa: F401
        return "pywebview " + getattr(webview, "__version__", "?")

    def whisper():
        import asyncio as aio
        import io as _io

        import numpy as np
        os.environ["STT_MODEL"] = "base"
        # 1) Modell laden + Stille (prüft Download, ctranslate2 und den VAD über onnxruntime)
        silence = transcribe(np.zeros(16000 * 2, dtype=np.int16).tobytes())
        if silence:
            raise RuntimeError(f"Stille erkannt als {silence!r}")
        # 2) echte deutsche Testsprache
        sample = "Nova, öffne bitte Spotify und mach die Musik leiser."
        try:
            import edge_tts

            async def tts():
                buf = bytearray()
                async for ch in edge_tts.Communicate(sample, "de-DE-KatjaNeural").stream():
                    if ch["type"] == "audio":
                        buf.extend(ch["data"])
                return bytes(buf)
            mp3 = aio.run(tts())
        except Exception as e:
            return f"Modell läuft; keine Testsprache verfügbar ({e})"
        import av
        pcm = bytearray()
        with av.open(_io.BytesIO(mp3)) as cont:
            res = av.AudioResampler(format="s16", layout="mono", rate=16000)
            for frame in cont.decode(audio=0):
                for f in res.resample(frame):
                    pcm += f.to_ndarray().tobytes()
            for f in res.resample(None):
                pcm += f.to_ndarray().tobytes()
        text = transcribe(bytes(pcm))
        if "spotify" not in text.lower():
            raise RuntimeError(f"falsch erkannt: {text!r}")
        return f"erkannt: {text!r}"

    check("Statische Dateien", static_files)
    check("Web-Server", server)
    check("Programmfenster-Bibliotheken", window_libs)
    check("Spracherkennung Whisper", whisper)
    report = f"Nova-Selbsttest {VERSION}\n" + "\n".join(results) + f"\nERGEBNIS: {'OK' if ok else 'FEHLER'}\n"
    print(report)
    (DATA_DIR / "selftest.txt").write_text(report, encoding="utf-8")
    os._exit(0 if ok else 1)


if __name__ == "__main__":
    import traceback

    print(f"\n===== Start {datetime.now():%d.%m.%Y %H:%M:%S} – Version {VERSION} =====")
    if SELFTEST:
        selftest()
    for a in sys.argv:
        if a.startswith("--test-restart=") and FROZEN:     # Build-Test: Update-Neustart nachstellen
            print("Test: Neustart wie nach einem Update,", a)
            time.sleep(1.0)
            relaunch_after_update(old_style=a.endswith("old"))
    port = PORT
    if "--after-update" in sys.argv:
        for _ in range(40):              # warten, bis die alte Version den Port freigibt
            if port_free(port):
                break
            time.sleep(0.25)
    threading.Thread(target=cleanup_old_exe, daemon=True).start()
    if not port_free(port):
        if nova_running_on(port):
            # Nova läuft schon (z. B. noch im Hintergrund) -> nur Fenster öffnen
            print("Nova läuft bereits – öffne nur das Fenster.")
            show_existing_window()
            sys.exit(0)
        port = next((p for p in range(PORT + 1, PORT + 50) if port_free(p)), PORT)
        print(f"Port {PORT} ist belegt – nutze {port}.")

    LIFE["port"] = port
    print(f"{cfg('ASSISTANT_NAME')} startet auf http://127.0.0.1:{port} – Gehirn: {PROVIDERS.get(cfg('PROVIDER'), '?')}")
    threading.Thread(target=stt_preload, daemon=True).start()
    want_window = os.getenv("OPEN_WINDOW", "1") == "1"
    try:
        srv = make_server(port)
        if want_window and cfg("WINDOW_MODE") == "app":
            # Server im Hintergrund, Fenster im Hauptthread (muss bei WebView2 so sein)
            errors = []

            def serve():
                try:
                    srv.run()
                except BaseException as e:
                    errors.append(e)
                    print(traceback.format_exc())
            t = threading.Thread(target=serve, daemon=True)
            t.start()
            if run_app_window(port):
                print(f"{datetime.now():%H:%M:%S} Fenster geschlossen – Nova beendet sich.")
                os._exit(0)
            if errors:
                raise errors[0]
            # Programmfenster ging nicht -> wie früher mit Edge weitermachen
            open_window(port, wait=True)
            t.join()
            os._exit(0)
        if want_window and "--after-update" not in sys.argv:
            threading.Thread(target=open_window, args=(port,), daemon=True).start()
        srv.run()
    except BaseException as e:
        if isinstance(e, KeyboardInterrupt):
            os._exit(0)
        if nova_running_on(port):          # Port wurde von einer anderen Nova belegt -> kein Fehler zeigen
            print("Port gehört bereits einer laufenden Nova – beende diese Instanz.")
            os._exit(0)
        tb = traceback.format_exc()
        print(tb)
        show_error("Nova – Startfehler", f"{type(e).__name__}: {e}\n\nDetails in {DATA_DIR / 'nova.log'}")
    os._exit(1)
