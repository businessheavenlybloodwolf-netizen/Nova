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
import shutil
import subprocess
import time
import secrets
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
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
    "ANREDE": "Sir",
    "VOICE_VOLUME": "100",                     # Lautstärke der Stimme (0-100)
    "VOICE_NATIVE": "1",                       # Stimme direkt aus Nova.exe abspielen (eigener Eintrag im Lautstärkemixer)                           # wie Nova Sie anspricht: Sir, Miss oder Madam
    "PROVIDER": "",
    "OLLAMA_MODEL": "qwen3:8b",
    "OLLAMA_VISION": "0",
    "OLLAMA_CTX": "12288",                     # Kontextlänge für Ollama (Werkzeuge + Verlauf; Ollama-Standard ist zu klein)
    "GEMINI_MODEL": "auto",
    "CLAUDE_MODEL": "claude-sonnet-5-5",       # alt, nur noch für ältere .env-Dateien
    # Claude: automatisches Modell-Routing
    "CLAUDE_ROUTING": "auto",                  # auto | fast | strong
    "CLAUDE_MODEL_FAST": "claude-haiku-5-5",
    "CLAUDE_MODEL_STRONG": "claude-sonnet-5-5",
    "CLAUDE_MAX_TOKENS_FAST": "1024",
    "CLAUDE_MAX_TOKENS_STRONG": "4096",
    "CLAUDE_EFFORT_FAST": "low",
    "CLAUDE_EFFORT_STRONG": "medium",
    "CLAUDE_HISTORY": "10",                    # so viele letzte Nachrichten gehen mit
    "CLAUDE_SUMMARY": "1",                     # ältere Nachrichten von Haiku zusammenfassen lassen
    "CLAUDE_LIMIT_USD": "",                    # Monatslimit in Dollar, leer = kein Limit
    # Preise in USD pro 1 Mio. Tokens: Input / Output / Cache-Lesen / Cache-Schreiben (5 Min.)
    "CLAUDE_PRICE_FAST": "0.10/0.50/0.01/0.125",
    "CLAUDE_PRICE_STRONG": "2.00/10.00/0.10/2.50",
    # Websuche
    "CLAUDE_SEARCH": "server",                 # server = offizielles Claude-Tool, own = eigene Suche
    "CLAUDE_SEARCH_TOOL_FAST": "web_search_20250305",    # schnell + günstig für kurze Fakten
    "CLAUDE_SEARCH_TOOL_STRONG": "web_search_20260209",  # mit dynamischem Filtern für Recherchen
    "WEB_SEARCH_MAX_USES": "3",
    "CLAUDE_PRICE_SEARCH": "0.01",             # USD pro Websuche (10 $ pro 1000)
    "SEARCH_PROVIDER": "auto",                 # auto | brave | tavily | duckduckgo (Gemini/Ollama)
    "SEARCH_COUNTRY": "DE",
    "SEARCH_TIMEZONE": "Europe/Berlin",
    "SEARCH_CITY": "",
    # PC-Steuerung, Persönlichkeit, Gedächtnis, Sprache
    "ALLOW_CONSOLE": "0",                      # freie PowerShell-Befehle (immer mit Nachfrage)
    "PERSONALITY_FILE": "",                    # leer = %APPDATA%\Nova\personality.txt
    "MEMORY_ENABLED": "1",
    "BARGE_IN": "1",                           # Nova verstummt, wenn du dazwischenredest
    "CONVO_MODE": "1",                         # nach der Antwort ohne Codewort weiter zuhören
    "WAKE_WORD": "1",                          # dauerhaft auf "Nova" lauschen (Codewort-Knopf)
    "REMOTE_ACCESS": "0",                      # Handy-Zugriff (auch unterwegs) über Tailscale
    "REMOTE_PIN": "",
    "PHONE_LAN": "0",                          # Handy-App darf sich im Heimnetz mit Nova verbinden
    "PHONE_TOKEN": "",                         # Kopplungsschlüssel der Handy-App
    "PHONE_LAN_PORT": "8770",
    "PHONE_SHARE_KEY": "1",                    # Claude-Key beim Koppeln an die Handy-App geben
    "CLAUDE_CACHE_TTL": "1h",                  # fester Teil (Persönlichkeit, Regeln, Werkzeuge): 1h oder 5m im Cache
    "GOOGLE_SCRIPT_URL": "", "GOOGLE_SCRIPT_TOKEN": "",   # einfacher Weg: Apps-Script-Web-App (ohne Cloud Console)
    "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "",   # eigenes Google-Cloud-Projekt (OAuth "Desktop-App")
    "CALLS": "1",                              # Nova darf anrufen (zuerst über die Handy-App, dann per Telefon)
    "CALL_RING_SECONDS": "45",                 # so lange klingelt die App, bevor der Telefonanruf kommt
    "TWILIO_SID": "", "TWILIO_TOKEN": "", "TWILIO_FROM": "", "CALL_NUMBER": "",
    "TWILIO_VOICE": "Polly.Daniel-Neural",     # männliche deutsche Stimme beim Telefonanruf
    "RELAY": "0",                              # Fernverbindung zum Handy, wenn es in einem anderen Netz ist
    "RELAY_URL": "https://ntfy.sh",            # Vermittlungsdienst (nur verschlüsselte Nachrichten)
    "RELAY_ID": "",
    "RELAY_KEY": "",
    "GRAPHICS": "normal",                     # Grafik im Hauptfenster: high | normal | eco (spart Leistung)
    "NOISE_REDUCTION": "normal",               # off | normal (Mikrofon-Filter) | strong (+ Rauschentfernung in Nova)
    "MIC_GATE": "off",                         # Hintergrund ignorieren: off | medium | strong (nur nahe Stimme)
    "CONVO_TIMEOUT": "8",                      # Sekunden Stille, bis das Gespräch endet
    "OVERLAY_AUTO": "1",                       # Partikel-Kugel einblenden, wenn Nova im Hintergrund ist
    "OVERLAY_SIZE": "180",
    "OVERLAY_CORNER": "top_right",             # top_right | top_left | bottom_right | bottom_left
    "HOTKEYS": "1",                            # Strg+Alt+N / Strg+Alt+Leertaste
    "STARTUP_ANIMATION": "1",                  # Cyber-Startanimation beim Öffnen und beim Overlay-Start
    "GREETING": "auto",                        # Begrüßung beim Start: auto (passend zur Tageszeit),
                                               # eigene Sätze mit | getrennt, oder leer = still
    "LAST_MODE": "window",                     # window | overlay – so startet Nova beim nächsten Mal
    "TTS_VOICE": "de-DE-ConradNeural",
    "TTS_ENGINE": "edge",                      # edge (Microsoft, kostenlos) | gemini (Google, steuerbar) | elevenlabs
    "GEMINI_TTS_VOICE": "Charon",              # Gemini-Stimme (männlich, ruhig)
    "GEMINI_TTS_MODEL": "auto",
    "TTS_STYLE": ("Ein erfahrener, kultivierter britischer Butler, der Deutsch spricht: ruhig, warm und würdevoll, "
                  "mit feinem, trockenem Humor, natürlichem Tempo und echten kleinen Pausen zum Atmen. "
                  "Klingt wie ein Mensch, nicht wie eine Ansage."),
    "ELEVEN_API_KEY": "",
    "ELEVEN_VOICE": "JBFqnCBsd6RMkjVDRZzb",    # "George" – warmer britischer Erzähler (spricht auch Deutsch)
    "ELEVEN_MODEL": "eleven_multilingual_v2",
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


CLAUDE_SETTING_KEYS = ("CLAUDE_ROUTING", "CLAUDE_MODEL_FAST", "CLAUDE_MODEL_STRONG", "CLAUDE_HISTORY",
                       "CLAUDE_SUMMARY", "CLAUDE_LIMIT_USD", "CLAUDE_PRICE_FAST", "CLAUDE_PRICE_STRONG",
                       "CLAUDE_MAX_TOKENS_FAST", "CLAUDE_MAX_TOKENS_STRONG",
                       "CLAUDE_SEARCH", "CLAUDE_SEARCH_TOOL_FAST", "CLAUDE_SEARCH_TOOL_STRONG", "WEB_SEARCH_MAX_USES",
                       "CLAUDE_PRICE_SEARCH", "SEARCH_PROVIDER", "SEARCH_COUNTRY", "SEARCH_CITY",
                       "ALLOW_CONSOLE", "PERSONALITY_FILE", "MEMORY_ENABLED", "BARGE_IN", "CONVO_MODE", "CONVO_TIMEOUT",
                       "OVERLAY_AUTO", "OVERLAY_SIZE", "OVERLAY_CORNER", "HOTKEYS", "STARTUP_ANIMATION", "GREETING",
                       "WAKE_WORD", "NOISE_REDUCTION", "MIC_GATE", "GRAPHICS")
CLEARABLE_KEYS = ("CLAUDE_LIMIT_USD", "SEARCH_CITY", "PERSONALITY_FILE", "GREETING")      # dürfen leer gespeichert werden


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
    tk.Label(root, text="Können Sie später jederzeit über ⚙ in Nova ändern.", font=("Segoe UI", 9),
             fg="#8899bb", bg="#0b1020").pack(padx=24, anchor="w")

    options = [
        ("ollama", "Lokal mit Ollama", "Kostenlos, kein Key, läuft offline auf Ihrem PC.\n"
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
                                  "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                                  "--disable-backgrounding-occluded-windows",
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
import contextvars

import pc_control as pc
import speech
import web_tools


def _schema(props=None, required=()):
    return {"type": "object", "properties": props or {}, "required": list(required)}


_S = {"type": "string"}
import google_api
import media_ctl
import adb_ctl
import smarthome
adb_ctl.setup(DATA_DIR, log=print)
SMART = smarthome.SmartHome(DATA_DIR, log=print)
GOOGLE_ACTIONS = google_api.ACTIONS
PHONE_ACTIONS_LIST = ("app_oeffnen", "anrufen", "sms", "whatsapp", "wecker", "timer", "navigation", "webseite",
                      "lautstaerke", "klingelmodus", "taschenlampe", "musik", "medien", "akku", "einstellungen",
                      "bildschirm", "tippen", "lange_tippen", "eingeben", "scrollen", "taste",
                      "ziehen", "wischen", "aktion", "benachrichtigungen", "antworten", "rechte", "adb_wlan")
_PATH = {"type": "string", "description": "Pfad, z. B. 'Downloads/rechnung.pdf' oder 'C:\\\\Users\\\\...'"}

TOOLS = [
    {"name": "open", "description": "Startet ein Programm per Name (sucht auch Startmenü-, Desktop- und Store-Apps, "
     "z. B. 'Discord', 'VRChat', 'Unity Hub', 'Rechner') oder öffnet eine Datei, einen Ordner oder eine Webseite "
     "(z. B. 'https://www.twitch.tv'; für Suchen direkt die Such-URL, etwa https://www.youtube.com/results?search_query=...).",
     "input_schema": _schema({"target": {"type": "string", "description": "Programmname, Pfad oder URL"}}, ["target"])},
    {"name": "close_app", "description": "Schließt ein Programm. Normal wird es nur zum Schließen aufgefordert "
     "(es darf nach Speichern fragen). force=true beendet es hart (wird vorher bestätigt).",
     "input_schema": _schema({"name": _S, "force": {"type": "boolean"}}, ["name"])},
    {"name": "window", "description": "Fenster eines Programms nach vorne holen, minimieren, maximieren oder wiederherstellen.",
     "input_schema": _schema({"action": {"type": "string", "enum": ["focus", "minimize", "maximize", "restore"]},
                              "name": {"type": "string", "description": "Programm- oder Fenstername"}}, ["action", "name"])},
    {"name": "list_apps", "description": "Liste der gerade offenen Programme und Fenster.", "input_schema": _schema()},
    {"name": "volume", "description": "Lautstärke: set (level 0-100), up/down (step in Prozent, Standard 10), mute, unmute, get.",
     "input_schema": _schema({"action": {"type": "string", "enum": ["set", "up", "down", "mute", "unmute", "get"]},
                              "level": {"type": "integer"}, "step": {"type": "integer"}}, ["action"])},
    {"name": "media", "description": "Medientasten (wirkt auf das, was gerade spielt): play_pause, next, previous, stop. Zum Starten bestimmter Videos/Musik 'video' bzw. 'musik' nehmen.",
     "input_schema": _schema({"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}}, ["action"])},
    {"name": "video", "description": "Videos im Browser (YouTube, Twitch, Netflix, Prime Video, Disney+, Vimeo, TikTok, "
     "ARD/ZDF-Mediathek, Joyn, ARTE …). liste = sichtbare Videos der aktuellen Seite nummeriert (wie man liest: oben "
     "links = 1). abspielen mit nummer ('spiel Video 2') oder titel (sucht auf der Seite, sonst auf der Plattform); "
     "mit suche (+ optional plattform) wird gesucht und der beste Treffer gestartet. suchen = Suchergebnisse nummeriert "
     "zeigen. pause, weiter, vollbild, vorspulen/zurueckspulen (sekunden), stumm, naechstes, vorheriges.",
     "input_schema": _schema({"aktion": {"type": "string", "enum": list(media_ctl.VIDEO_ACTIONS)},
                              "nummer": {"type": "integer"}, "titel": _S, "suche": _S,
                              "plattform": {"type": "string", "description": "youtube (Standard), twitch, netflix, prime, "
                                            "disney, vimeo, dailymotion, tiktok, ard, zdf, joyn, arte, crunchyroll …"},
                              "sekunden": {"type": "integer"}}, ["aktion"])},
    {"name": "musik", "description": "Musik: abspielen mit suche (Lied, Künstler, Album, Playlist) – Spotify-App, wenn "
     "installiert, sonst YouTube Music; plattform wählbar (spotify, youtube_music, youtube, deezer, soundcloud, "
     "amazon_music, apple_music). Ohne suche: Wiedergabe fortsetzen. pause, weiter, stopp, naechstes, vorheriges.",
     "input_schema": _schema({"aktion": {"type": "string", "enum": list(media_ctl.MUSIC_ACTIONS)}, "suche": _S,
                              "plattform": _S}, ["aktion"])},
    {"name": "app_lautstaerke", "description": "Lautstärke EINES Programms im Windows-Mixer (z. B. Spotify leiser, "
     "Browser/YouTube stumm, Discord auf 30 %). aktion: liste, setzen (wert 0-100), lauter, leiser (schritt, Standard "
     "20), stumm, laut (Ton wieder an), abfragen. Für die Gesamtlautstärke 'volume' nehmen.",
     "input_schema": _schema({"app": _S, "aktion": {"type": "string", "enum": ["liste", "setzen", "lauter", "leiser",
                              "stumm", "laut", "abfragen"]}, "wert": {"type": "integer"}, "schritt": {"type": "integer"}},
                             ["aktion"])},
    {"name": "jetzt_laeuft", "description": "Was gerade spielt (Programm, Titel, Künstler, läuft/pausiert). Mit app + "
     "aktion (pause, weiter, naechstes, vorheriges, stopp) gezielt ein Programm steuern, z. B. nur Spotify pausieren.",
     "input_schema": _schema({"app": _S, "aktion": {"type": "string", "enum": ["info", "pause", "weiter", "naechstes",
                              "vorheriges", "stopp"]}})},
    {"name": "brightness", "description": "Bildschirmhelligkeit (nur Laptop-Bildschirme): set (level 0-100), up, down, get.",
     "input_schema": _schema({"action": {"type": "string", "enum": ["set", "up", "down", "get"]},
                              "level": {"type": "integer"}}, ["action"])},
    {"name": "power", "description": "PC sperren (lock), Energiesparen (sleep), neu starten (restart), herunterfahren "
     "(shutdown), abmelden (logoff) oder geplantes Herunterfahren abbrechen (cancel). restart/shutdown/logoff werden "
     "vom System automatisch beim Nutzer bestätigt – frag nicht selbst nach.",
     "input_schema": _schema({"action": {"type": "string", "enum": ["lock", "sleep", "restart", "shutdown", "logoff", "cancel"]}}, ["action"])},
    {"name": "system_info", "description": "CPU-, RAM-, GPU-Auslastung, Akku, freier Speicherplatz, offene Fenster und Uhrzeit.",
     "input_schema": _schema()},
    {"name": "save_screenshot", "description": "Speichert ein Bildschirmfoto für den Nutzer im Bilder-Ordner.",
     "input_schema": _schema()},
    {"name": "screenshot", "description": "Schaut dir den Bildschirm an (Bild nur für dich), z. B. um zu sagen, was zu "
     "sehen ist, oder vor einem Mausklick. Koordinaten für 'mouse' beziehen sich auf dieses Bild.",
     "input_schema": _schema()},
    {"name": "mouse", "description": "Maus-Aktion an Koordinaten aus dem letzten Screenshot.",
     "input_schema": _schema({"action": {"type": "string", "enum": ["click", "double_click", "right_click", "move", "scroll_up", "scroll_down"]},
                              "x": {"type": "number"}, "y": {"type": "number"},
                              "amount": {"type": "integer", "description": "Scroll-Schritte (nur scroll)"}}, ["action", "x", "y"])},
    {"name": "find_files", "description": "Sucht Dateien/Ordner nach Name oder Namensteilen in den Benutzerordnern "
     "(Desktop, Dokumente, Downloads, Bilder, Musik, Videos, OneDrive). Optional where = Ordner, kind = file/folder.",
     "input_schema": _schema({"name": _S, "where": _S, "kind": {"type": "string", "enum": ["any", "file", "folder"]}}, ["name"])},
    {"name": "show_in_explorer", "description": "Zeigt eine Datei/einen Ordner im Explorer an (markiert).",
     "input_schema": _schema({"path": _PATH}, ["path"])},
    {"name": "create", "description": "Legt eine Datei (optional mit Inhalt) oder einen Ordner an.",
     "input_schema": _schema({"path": _PATH, "kind": {"type": "string", "enum": ["file", "folder"]}, "content": _S}, ["path"])},
    {"name": "rename", "description": "Benennt eine Datei/einen Ordner um.",
     "input_schema": _schema({"path": _PATH, "new_name": _S}, ["path", "new_name"])},
    {"name": "move", "description": "Verschiebt eine Datei/einen Ordner (destination = Zielordner oder neuer Pfad).",
     "input_schema": _schema({"source": _PATH, "destination": _PATH}, ["source", "destination"])},
    {"name": "copy", "description": "Kopiert eine Datei/einen Ordner (destination = Zielordner oder neuer Pfad).",
     "input_schema": _schema({"source": _PATH, "destination": _PATH}, ["source", "destination"])},
    {"name": "delete", "description": "Verschiebt eine Datei/einen Ordner in den Papierkorb (nie endgültig). "
     "Das System fragt den Nutzer automatisch – frag nicht selbst nach.",
     "input_schema": _schema({"path": _PATH}, ["path"])},
    {"name": "read_file", "description": "Liest eine Textdatei (max. ca. 8000 Zeichen), z. B. um sie zusammenzufassen.",
     "input_schema": _schema({"path": _PATH}, ["path"])},
    {"name": "clipboard", "description": "Zwischenablage lesen (get) oder Text hineinlegen (set).",
     "input_schema": _schema({"action": {"type": "string", "enum": ["get", "set"]}, "text": _S}, ["action"])},
    {"name": "type_text", "description": "Tippt Text in das aktive Fenster (Umlaute gehen). Optional danach Enter.",
     "input_schema": _schema({"text": _S, "enter": {"type": "boolean"}}, ["text"])},
    {"name": "press_keys", "description": "Drückt eine Tastenkombination, z. B. ['ctrl','s'], ['win','d'], ['alt','tab'], ['enter'].",
     "input_schema": _schema({"keys": {"type": "array", "items": _S},
                              "repeat": {"type": "integer", "description": "Wie oft (Standard 1)"}}, ["keys"])},
    {"name": "web_search", "description": "Sucht im Internet (aktuelle Infos, Nachrichten, Wetter, Preise). "
     "Danach die 2-3 besten Treffer mit web_fetch lesen, wenn die Ausschnitte nicht reichen.",
     "input_schema": _schema({"query": _S}, ["query"])},
    {"name": "web_fetch", "description": "Lädt eine Webseite und gibt den Haupttext zurück (max. ca. 8000 Zeichen).",
     "input_schema": _schema({"url": _S}, ["url"])},
    {"name": "show_details", "description": "Zeigt eine ausführlichere Antwort mit Quellen-Links im Nova-Fenster an "
     "(wird NICHT vorgelesen). Nutze das, wenn es mehr Infos gibt, als in 2-4 gesprochene Sätze passen.",
     "input_schema": _schema({"title": _S, "text": _S, "links": {"type": "array", "items": _S}}, ["text"])},
    {"name": "set_reminder", "description": "Stellt einen Timer/eine Erinnerung/einen Termin: in minutes Minuten ODER "
     "at ('HH:MM', 'morgen 9:00', '24.12. 18:00'). text = woran erinnert werden soll. Wird mit der Handy-App abgeglichen. call=true: den Nutzer dann auf dem Handy anrufen "
     "(z. B. 'ruf mich um 15 Uhr an', oder wenn er unterwegs ist).",
     "input_schema": _schema({"text": _S, "minutes": {"type": "number"}, "at": _S, "call": {"type": "boolean"}}, ["text"])},
    {"name": "google", "description": "Google-Dienste des Nutzers: aktion = kalender_termine (zeitraum=heute/morgen/woche/monat "
     "oder Datum, suche), kalender_anlegen (titel, start='morgen 15:00'/'24.12. 18:00', ende oder dauer_minuten, ort, beschreibung, "
     "erinnerung_minuten), kalender_loeschen (suche), mails_suchen (suche=Gmail-Suche z. B. 'is:unread' oder 'from:anna', anzahl), "
     "mail_lesen (id), mail_entwurf / mail_senden (an=E-Mail-Adresse, betreff, text), aufgaben, aufgabe_anlegen (titel, faellig, notiz), "
     "aufgabe_erledigt (suche), drive_suchen (suche), kontakt_suchen (name), youtube_suchen (suche). "
     "Mails vorher dem Nutzer kurz zusammenfassen; Senden und Löschen bestätigt das System beim Nutzer.",
     "input_schema": _schema({"aktion": {"type": "string", "enum": list(GOOGLE_ACTIONS)}, "zeitraum": _S, "suche": _S, "titel": _S,
                              "start": _S, "ende": _S, "dauer_minuten": {"type": "number"}, "ort": _S, "beschreibung": _S,
                              "erinnerung_minuten": {"type": "number"}, "id": _S, "an": _S, "betreff": _S, "text": _S,
                              "anzahl": {"type": "number"}, "faellig": _S, "notiz": _S, "name": _S}, ["aktion"])},
    {"name": "phone_control", "description": "Steuert das Handy des Nutzers über die Nova-App (auch unterwegs): "
     "aktion = app_oeffnen (ziel=App), anrufen (ziel=Kontakt/Nummer), sms/whatsapp (ziel, text – nur vorbereitet), "
     "wecker (zeit=HH:MM, text), timer (sekunden, text), navigation (ziel), webseite (ziel), lautstaerke (wert=0-100/lauter/leiser/stumm), "
     "klingelmodus (wert=normal/vibrieren/lautlos), taschenlampe (wert=an/aus), musik (wert=play/pause/weiter/zurück), "
     "medien (ziel=Lied/Künstler/Video, wert=spotify/youtube music/deezer/youtube/netflix/prime/disney/twitch/tiktok "
     "oder musik/video – Musik startet sofort, bei Videos öffnet sich die Suche: danach bildschirm + tippen), akku, "
     "einstellungen (ziel=wlan/bluetooth/mobile daten/flugmodus/display/akku/standort/töne/apps). "
     "Jede App bedienen (braucht die Bedienhilfe in der App): bildschirm (liest den Handy-Bildschirm, nummerierte Elemente), "
     "tippen / lange_tippen (ziel=sichtbarer Text oder Nummer), eingeben (text, optional ziel), scrollen (wert=runter/hoch/links/rechts), "
     "taste (wert=zurück/home/letzte apps/benachrichtigungen/schnelleinstellungen/sperren/screenshot). Schritt für Schritt: "
     "öffnen → bildschirm → tippen/eingeben → Ergebnis prüfen. "
     "Freie Hand: tippen/lange_tippen auch an Koordinaten (ziel=\"x,y\" in Pixeln oder \"50%,80%\"); "
     "bildschirm mit wert=positionen zeigt zu jedem Element die Mitte (@x,y) und die Bildschirmgröße; ziehen (ziel=was: "
     "Element/x,y, wert=wohin: Element, x,y oder links/rechts/oben/unten – z. B. App-Symbol in einen Ordner oder auf "
     "die nächste Seite, Listeneintrag umsortieren, Datei in einen Ordner); wischen (wert=Richtung oder x,y, optional "
     "ziel=Startpunkt). aktion (ziel=Element, wert leer = Liste der Bedienhilfe-Aktionen, sonst ausführen, z. B. "
     "\"Verschieben\", \"Entfernen\", \"App-Info\", \"Nach oben\") – zuverlässiger als ziehen, wenn die App es anbietet. "
     "Arbeite selbstständig Schritt für Schritt, bis die Aufgabe erledigt ist. "
     "Nachrichten: benachrichtigungen (wert=neu [Standard]/alle, optional ziel=App/Person) liest neue Benachrichtigungen "
     "(WhatsApp, SMS, Mails …) vor; antworten (ziel=Person/App, text) antwortet direkt darauf (wird bestätigt). "
     "rechte = welche Rechte die App hat; adb_wlan (wert=an/aus) schaltet WLAN-Debugging für handy_adb. Ohne Bedienhilfe öffnet Android Apps aus dem Hintergrund "
     "nicht direkt – dann liegt eine Benachrichtigung zum Antippen bereit.",
     "input_schema": _schema({"aktion": {"type": "string", "enum": list(PHONE_ACTIONS_LIST)}, "ziel": _S, "text": _S, "zeit": _S,
                              "sekunden": {"type": "number"}, "wert": _S}, ["aktion"])},
    {"name": "handy_adb", "description": "Handy per ADB vom PC (nur wenn eingerichtet und im selben WLAN/USB): "
     "wlan, mobile_daten, bluetooth, flugmodus, standort, nfc, hotspot (ziel=Passwort), energiesparen, nicht_stoeren, "
     "auto_helligkeit, drehen (wert=an/aus); helligkeit (wert 0-100); bildschirm_an, sperren, akku; screenshot (zeigt den "
     "Handy-Bildschirm) und dann tippen (x, y) / wischen (x, y, x2, y2) / ziehen (x, y -> x2, y2, z. B. Symbol verschieben) / text (wert) / taste (wert=zurück, home, apps, "
     "enter, lauter, leiser, play …); app_starten / app_beenden / app_deinstallieren (ziel=App); apk_installieren "
     "(ziel=Pfad am PC); datei_senden (ziel=Datei am PC, landet in Download); datei_holen (ziel=Pfad am Handy, z. B. "
     "DCIM/Camera); shell (befehl + erklaerung, wird bestätigt); status, verbinden. Für alles, was ohne ADB geht, "
     "lieber phone_control.",
     "input_schema": _schema({"aktion": {"type": "string", "enum": list(adb_ctl.ACTIONS)}, "wert": _S, "ziel": _S,
                              "x": {"type": "number"}, "y": {"type": "number"}, "x2": {"type": "number"},
                              "y2": {"type": "number"}, "befehl": _S, "erklaerung": _S}, ["aktion"])},
    {"name": "smart_home", "description": "Steuert das Smart Home (Lampen, Steckdosen, Heizung, Rollläden, Schlösser, "
     "Saugroboter, Szenen und Haushaltsgeräte wie Kaffeevollautomat, Backofen, Spülmaschine, Waschmaschine) über alle "
     "verbundenen Marken (Home Assistant, Philips Hue, Home Connect = Bosch/Siemens/Neff/Gaggenau, Shelly, FRITZ!DECT, "
     "IKEA, Govee, Tuya/Smart Life). aktion: geraete (Liste mit Zustand, optional raum/typ), status (geraet), an/aus/"
     "umschalten (geraet – auch ein Raum wie 'Wohnzimmer' oder 'alle' + typ=licht), helligkeit (wert 0-100/heller/dunkler), "
     "farbe (wert=rot/blau/#ff8800), farbtemperatur (wert=warm/neutral/kalt/2700), temperatur (wert °C, Heizung/Kühlschrank), "
     "position (wert 0-100 % offen), auf/zu/stopp (Rollladen), lautstaerke (Lautsprecher), szene (geraet=Szenenname), "
     "programm (Haushaltsgerät: wert=Programm wie Espresso, Cappuccino, Kaffee, Eco, Baumwolle, Heißluft; optional menge in ml, "
     "staerke=mild/normal/stark/sehr stark, temperatur °C, dauer Minuten), programme (Programme eines Geräts auflisten), "
     "stopp (Programm abbrechen), sperren/entsperren (Schloss), befehl (wert=freier Satz an Home Assistant Assist), "
     "einrichtung (welche Marken verbunden sind). geraet = Name wie gesagt (z. B. 'Stehlampe', 'Licht Küche', 'Kaffeemaschine'). "
     "Kennst du die Namen nicht, zuerst geraete.",
     "input_schema": _schema({"aktion": {"type": "string", "enum": list(smarthome.ACTIONS)}, "geraet": _S, "wert": _S,
                              "raum": _S, "typ": {"type": "string", "description": "licht, steckdose, thermostat, rollladen, …"},
                              "menge": {"type": "number"}, "staerke": _S, "temperatur": {"type": "number"},
                              "dauer": {"type": "number"}}, ["aktion"])},
    {"name": "call_user", "description": "Ruft den Nutzer JETZT auf dem Handy an und sagt ihm text (zuerst klingelt die "
     "Nova-App, nimmt er nicht ab, kommt ein normaler Telefonanruf). Nur wenn er darum bittet oder etwas wirklich "
     "Wichtiges/Dringendes passiert ist. Für einen späteren Anruf set_reminder mit call=true.",
     "input_schema": _schema({"text": {"type": "string", "description": "Was du ihm am Telefon sagst, kurz"}}, ["text"])},
    {"name": "list_reminders", "description": "Zeigt die offenen Erinnerungen und Timer.", "input_schema": _schema()},
    {"name": "cancel_reminder", "description": "Löscht eine Erinnerung (what = Teil des Textes oder 'alle').",
     "input_schema": _schema({"what": _S}, ["what"])},
    {"name": "remember", "description": "Merkt sich dauerhaft etwas über den Nutzer (Name, Hobbys, Projekte, Vorlieben). "
     "Nutze es auch ungefragt, wenn der Nutzer etwas Persönliches erzählt, das später nützlich ist.",
     "input_schema": _schema({"fact": {"type": "string", "description": "Kurzer Satz, z. B. 'Heißt Max und spielt gern VRChat.'"}}, ["fact"])},
    {"name": "forget", "description": "Löscht gemerkte Infos, die zu 'what' passen ('alles' = alles vergessen).",
     "input_schema": _schema({"what": _S}, ["what"])},
    {"name": "wait", "description": "Wartet ein paar Sekunden (z. B. bis ein Programm geladen ist). Max 15.",
     "input_schema": _schema({"seconds": {"type": "number"}}, ["seconds"])},
]
CONSOLE_TOOL = {"name": "run_command", "description": "Führt einen PowerShell-Befehl aus (nur wenn kein anderes Werkzeug "
                "passt). erklaerung = in einfachen Worten, was der Befehl tut – das wird dem Nutzer vor der Bestätigung "
                "vorgelesen. Timeout 60 s.",
                "input_schema": _schema({"command": _S, "erklaerung": _S}, ["command", "erklaerung"])}
OLLAMA_TOOL_NAMES = {"open", "close_app", "window", "list_apps", "volume", "media", "video", "musik", "app_lautstaerke", "phone_control", "handy_adb", "smart_home", "power", "system_info",
                     "find_files", "read_file", "type_text", "press_keys", "web_search", "web_fetch", "set_reminder",
                     "remember", "forget", "create", "delete", "move", "screenshot", "mouse", "run_command"}

_shot_scale = 1.0  # Bildschirm-Pixel pro Screenshot-Pixel
TURN = contextvars.ContextVar("nova_turn", default=None)   # Speaker, Quellen usw. der laufenden Anfrage


def _find_shortcut(name: str):
    """Sucht Startmenü-/Desktop-Verknüpfungen, deren Name den Suchbegriff enthält."""
    dirs = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path.home() / "Desktop",
        Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
    ]
    n = pc._norm(name)
    best = None
    for d in dirs:
        if not d.exists():
            continue
        for f in d.rglob("*"):
            if f.suffix.lower() in (".lnk", ".url", ".exe") and n and n in pc._norm(f.stem):
                if "uninstall" in f.stem.lower() or "deinstall" in f.stem.lower():
                    continue
                score = (0 if pc._norm(f.stem) == n else 1, len(f.stem))
                if best is None or score < best[0]:
                    best = (score, f)
    return best[1] if best else None


def t_open(target: str):
    target = target.strip()
    if re.match(r"^[a-z]+://", target) or re.match(r"^(www\.)?[\w-]+\.(com|de|tv|net|org|io|gg|me)(/\S*)?$", target, re.I):
        import webbrowser
        url = target if "://" in target else "https://" + target
        webbrowser.open(url)
        return f"Im Browser geöffnet: {url}"
    alias = pc.APP_ALIASES.get(target.lower())
    if alias:
        target = alias
    if not IS_WIN:
        subprocess.Popen(["xdg-open", target], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"Geöffnet: {target}"
    p = pc.user_path(target) if re.search(r"[\\/]|^\w:", target) else None
    try:
        os.startfile(str(p) if p and p.exists() else target)  # type: ignore[attr-defined]
        return f"Geöffnet: {target}"
    except OSError:
        pass
    sc = _find_shortcut(target)
    if sc:
        os.startfile(str(sc))  # type: ignore[attr-defined]
        return f"{sc.stem} wird gestartet."
    res = pc.start_app_fallback(target)
    return res or f"Fehler: '{target}' habe ich weder als Programm noch als Datei gefunden."


def t_run_command(command: str, erklaerung: str = ""):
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
    keys = ["winleft" if k in ("win", "windows") else {"strg": "ctrl", "entf": "delete"}.get(k, k) for k in keys]
    for _ in range(max(1, min(int(repeat or 1), 50))):
        if len(keys) == 1:
            pyautogui.press(keys[0])
        else:
            pyautogui.hotkey(*keys)
        time.sleep(0.05)
    return f"Gedrückt: {'+'.join(keys)} x{repeat or 1}"


def t_system_info():
    import psutil
    vm = psutil.virtual_memory()
    lines = [f"Zeit: {now_de()}",
             f"CPU: {psutil.cpu_percent(interval=0.5)} %",
             f"RAM: {vm.percent} % belegt von {vm.total / 2**30:.1f} GB",
             pc.gpu_info()]
    bat = psutil.sensors_battery()
    if bat:
        lines.append(f"Akku: {bat.percent:.0f} % {'(lädt)' if bat.power_plugged else ''}")
    for part in psutil.disk_partitions():
        try:
            u = psutil.disk_usage(part.mountpoint)
            lines.append(f"Laufwerk {part.mountpoint}: {u.free / 2**30:.0f} GB frei von {u.total / 2**30:.0f} GB")
        except Exception:
            pass
    titles = [w["title"][:50] for w in pc.list_windows()][:20]
    if titles:
        lines.append("Fenster: " + " | ".join(titles))
    return "\n".join(lines)


def t_web_search(query: str):
    results, source, err = web_tools.search(query, cfg("SEARCH_PROVIDER"), os.getenv("SEARCH_API_KEY", ""),
                                            count=5, country=cfg("SEARCH_COUNTRY") or "DE")
    if err:
        return f"Fehler: {err}"
    ctx = TURN.get()
    if ctx is not None:
        ctx["sources"] += [{"title": r["title"], "url": r["url"]} for r in results]
    return web_tools.format_results(results, source)


def t_web_fetch(url: str):
    title, text, err = web_tools.fetch(url)
    if err:
        return f"Fehler: {err}"
    ctx = TURN.get()
    if ctx is not None:
        ctx["sources"].append({"title": title or url, "url": url})
    return f"{title}\n{url}\n\n{text}" if title else text


# --------------------------------------------------------------------------
# Gedächtnis (Langzeit, lokal in memory.json)
# --------------------------------------------------------------------------
MEMORY_FILE = DATA_DIR / "memory.json"


def mem_id(fact):
    import hashlib
    return "m" + hashlib.sha1(pc._norm(fact).encode()).hexdigest()[:11]


def load_memory():
    try:
        data = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        items = [m for m in data if isinstance(m, dict) and m.get("fact")]
    except Exception:
        return []
    for m in items:                                  # ältere Einträge: Kennung nachtragen
        m.setdefault("id", mem_id(m["fact"]))
    return items


def save_memory(items, _from_sync=False):
    """Speichert das Gedächtnis. Neue Einträge bekommen Kennung + Zeit, entfernte werden für den Abgleich
    mit der Handy-App als gelöscht vermerkt."""
    now = time.time()
    if not _from_sync:
        old = {m["id"] for m in load_memory()}
        for m in items:
            m.setdefault("id", mem_id(m["fact"]))
            m.setdefault("mt", now)
        for gone in old - {m["id"] for m in items}:
            sync_tomb("mem", gone, now)
    MEMORY_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def t_remember(fact: str):
    if cfg("MEMORY_ENABLED") != "1":
        return "Das Gedächtnis ist in den Einstellungen ausgeschaltet."
    fact = re.sub(r"\s+", " ", fact or "").strip()
    if not fact:
        return "Fehler: Was soll ich mir merken?"
    items = load_memory()
    if any(pc._norm(m["fact"]) == pc._norm(fact) for m in items):
        return "Wusste ich schon."
    items.append({"fact": fact[:300], "ts": datetime.now().strftime("%Y-%m-%d")})
    save_memory(items[-200:])
    return "Gemerkt."


def t_forget(what: str):
    items = load_memory()
    if re.search(r"^\s*(alles|all|alle)\s*$", what or "", re.I):
        save_memory([])
        return f"Alles vergessen ({len(items)} Einträge)."
    words = [pc._norm(w) for w in re.split(r"\W+", what or "") if len(w) > 2]
    keep, gone = [], []
    for m in items:
        nf = pc._norm(m["fact"])
        (gone if words and all(w in nf for w in words) else keep).append(m)
    if not gone and words:                       # lockerer: mindestens ein Wort
        keep, gone = [], []
        for m in items:
            nf = pc._norm(m["fact"])
            (gone if any(w in nf for w in words) else keep).append(m)
    save_memory(keep)
    return f"Vergessen: {'; '.join(m['fact'] for m in gone)}" if gone else "Dazu hatte ich mir nichts gemerkt."


def memory_prompt():
    if cfg("MEMORY_ENABLED") != "1":
        return ""
    items = load_memory()[-60:]
    if not items:
        return "Über den Nutzer weißt du noch nichts Persönliches."
    return ("Was du dir über den Nutzer gemerkt hast (bau es natürlich ein, wenn es passt, zähl es nicht auf; "
            "auf 'Was weißt du über mich?' fass es locker zusammen):\n" + "\n".join(f"- {m['fact']}" for m in items))


# --------------------------------------------------------------------------
# Abgleich mit der Handy-App: Gedächtnis, Termine/Erinnerungen, "Was wurde gemacht"
# --------------------------------------------------------------------------
SYNC_FILE = DATA_DIR / "sync.json"
_sync = {"data": None}


def sync_data():
    if _sync["data"] is None:
        try:
            _sync["data"] = json.loads(SYNC_FILE.read_text(encoding="utf-8"))
        except Exception:
            _sync["data"] = {}
        _sync["data"].setdefault("tomb", {})
        _sync["data"].setdefault("log", [])
    return _sync["data"]


def sync_save():
    d = sync_data()
    cutoff = time.time() - 60 * 86400                     # Lösch-Vermerke 60 Tage behalten
    d["tomb"] = {k: v for k, v in d["tomb"].items() if v > cutoff}
    d["log"] = d["log"][-200:]
    try:
        SYNC_FILE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        print("Abgleich nicht gespeichert:", e)


def sync_tomb(kind, item_id, mt):
    sync_data()["tomb"][f"{kind}:{item_id}"] = mt
    sync_save()


SYNC_LOG_TOOLS = {"open", "close_app", "window", "volume", "media", "video", "musik", "app_lautstaerke", "brightness", "power", "create", "rename", "move",
                  "copy", "delete", "set_reminder", "cancel_reminder", "remember", "forget", "call_user", "phone_control", "handy_adb", "smart_home",
                  "clipboard", "save_screenshot", "anruf"}


def sync_log(text, origin="pc"):
    """Gemeinsames Protokoll: was Nova (PC oder Handy) erledigt hat."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:180]
    if not text:
        return
    d = sync_data()
    d["log"].append({"id": secrets.token_hex(5), "ts": time.time(), "origin": origin, "text": text})
    sync_save()


def sync_export(since=0.0):
    since = float(since or 0)
    mem = [{"id": m["id"], "fact": m["fact"], "mt": m.get("mt", 0)} for m in load_memory() if m.get("mt", 0) > since or since == 0]
    rem = [{k: r.get(k) for k in ("id", "text", "due", "call", "mt", "origin")} for r in reminders()
           if r.get("mt", 0) > since or since == 0]
    d = sync_data()
    return {"now": time.time(), "memory": mem, "reminders": rem,
            "tomb": {k: v for k, v in d["tomb"].items() if v > since},
            "log": [e for e in d["log"] if e["ts"] > since][-80:]}


def sync_merge(data, origin="handy"):
    """Änderungen vom Handy übernehmen (neuere gewinnen, Löschungen werden beachtet). -> Anzahl Änderungen"""
    d, changed = sync_data(), 0
    tomb = d["tomb"]
    for k, v in (data.get("tomb") or {}).items():
        if re.match(r"^(mem|rem):[\w-]{1,40}$", str(k)) and float(v) > tomb.get(k, 0):
            tomb[k] = float(v)
    # Gedächtnis
    items = load_memory()
    by_id = {m["id"]: m for m in items}
    norms = {pc._norm(m["fact"]): m for m in items}
    for m in (data.get("memory") or [])[:300]:
        mid, fact, mt = str(m.get("id", ""))[:40], re.sub(r"\s+", " ", str(m.get("fact", ""))).strip()[:300], float(m.get("mt") or 0)
        if not mid or not fact or tomb.get(f"mem:{mid}", 0) >= mt:
            continue
        if mid in by_id:
            if mt > by_id[mid].get("mt", 0) and by_id[mid]["fact"] != fact:
                by_id[mid].update(fact=fact, mt=mt); changed += 1
        elif pc._norm(fact) not in norms:
            new = {"id": mid, "fact": fact, "ts": datetime.fromtimestamp(mt or time.time()).strftime("%Y-%m-%d"), "mt": mt}
            items.append(new); by_id[mid] = new; norms[pc._norm(fact)] = new; changed += 1
    keep = [m for m in items if tomb.get(f"mem:{m['id']}", 0) < m.get("mt", 0) or f"mem:{m['id']}" not in tomb]
    changed += len(items) - len(keep)
    save_memory(keep[-200:], _from_sync=True)
    # Termine/Erinnerungen
    rems = reminders()
    rby = {r.get("id"): r for r in rems}
    for r in (data.get("reminders") or [])[:200]:
        rid, mt = str(r.get("id", ""))[:40], float(r.get("mt") or 0)
        try:
            due = float(r.get("due"))
        except (TypeError, ValueError):
            continue
        if not rid or tomb.get(f"rem:{rid}", 0) >= mt or due < time.time() - 3600:
            continue
        item = {"id": rid, "text": str(r.get("text", "Erinnerung"))[:200], "due": due, "mt": mt, "origin": r.get("origin") or origin}
        if r.get("call"):
            item["call"] = True
        if rid in rby:
            if mt > rby[rid].get("mt", 0):
                rby[rid].clear(); rby[rid].update(item); changed += 1
        elif not any(pc._norm(x.get("text", "")) == pc._norm(item["text"]) and abs(x.get("due", 0) - due) < 90 for x in rems):
            rems.append(item); rby[rid] = item; changed += 1                     # (gleicher Termin nicht doppelt)
    before = len(rems)
    rems[:] = [r for r in rems if not (f"rem:{r.get('id')}" in tomb and tomb[f"rem:{r.get('id')}"] >= r.get("mt", 0))]
    changed += before - len(rems)
    save_reminders(_from_sync=True)
    # Protokoll
    have = {e["id"] for e in d["log"]}
    for e in (data.get("log") or [])[:100]:
        if e.get("id") and e["id"] not in have and e.get("text"):
            d["log"].append({"id": str(e["id"])[:20], "ts": float(e.get("ts") or time.time()), "origin": str(e.get("origin") or origin)[:10],
                             "text": str(e["text"])[:180]})
            changed += 1
    d["log"].sort(key=lambda e: e["ts"])
    sync_save()
    return changed


def sync_prompt():
    """Für den Systemprompt: anstehende Termine und was zuletzt (PC oder Handy) erledigt wurde."""
    out = []
    up = sorted((r for r in reminders() if r.get("due", 0) > time.time()), key=lambda r: r["due"])[:6]
    if up:
        out.append("Anstehende Termine/Erinnerungen:\n" + "\n".join(f"- {_when(r['due'])}: {r['text']}" for r in up))
    recent = [e for e in sync_data()["log"] if e["ts"] > time.time() - 3 * 86400][-8:]
    if recent:
        out.append("Zuletzt erledigt (PC und Handy-App teilen das):\n" + "\n".join(
            f"- [{'Handy' if e['origin'] == 'handy' else 'PC'}, {datetime.fromtimestamp(e['ts']):%d.%m. %H:%M}] {e['text']}" for e in recent))
    return "\n".join(out)


# --------------------------------------------------------------------------
# Erinnerungen & Timer
# --------------------------------------------------------------------------
REMINDER_FILE = DATA_DIR / "reminders.json"
_reminders = {"items": None}


def reminders():
    if _reminders["items"] is None:
        try:
            _reminders["items"] = json.loads(REMINDER_FILE.read_text(encoding="utf-8"))
        except Exception:
            _reminders["items"] = []
        _reminders["ids"] = {r.get("id") for r in _reminders["items"]}
    return _reminders["items"]


def save_reminders(_from_sync=False):
    now = time.time()
    if not _from_sync:
        for r in reminders():
            r.setdefault("mt", now)
        for gone in _reminders.get("ids", set()) - {r.get("id") for r in reminders()}:
            if gone:
                sync_tomb("rem", gone, now)              # erledigt/gelöscht -> auch auf dem Handy weg
    _reminders["ids"] = {r.get("id") for r in reminders()}
    try:
        REMINDER_FILE.write_text(json.dumps(reminders(), ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        print("Erinnerungen nicht gespeichert:", e)


def _when(ts):
    d = datetime.fromtimestamp(ts)
    day = "" if d.date() == datetime.now().date() else ("morgen " if (d.date() - datetime.now().date()).days == 1
                                                         else f"am {d:%d.%m.} ")
    return f"{day}um {d:%H:%M} Uhr"


def parse_when(at):
    """'15:30' | '9 Uhr' | 'morgen 9:00' | 'übermorgen 8' | '24.12. 18:00' | '2026-12-24 18:00' -> Zeitstempel"""
    now = datetime.now()
    a = at.strip().lower()
    day = now.date()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", a)
    explicit = False
    if m:
        day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date(); explicit = True
        a = a.replace(m.group(0), " ")
    else:
        m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})?", a)
        if m:
            y = int(m.group(3)) if m.group(3) else now.year
            y = y + 2000 if y < 100 else y
            day = datetime(y, int(m.group(2)), int(m.group(1))).date(); explicit = True
            if not m.group(3) and day < now.date():
                day = day.replace(year=now.year + 1)
            a = a.replace(m.group(0), " ")
        elif "übermorgen" in a or "uebermorgen" in a:
            day = (now + timedelta(days=2)).date(); explicit = True
        elif "morgen" in a:
            day = (now + timedelta(days=1)).date(); explicit = True
    t = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?", a)
    if not t:
        if not explicit:
            return None
        hh, mm = 9, 0                                     # nur Datum -> 9 Uhr
    else:
        hh, mm = int(t.group(1)) % 24, int(t.group(2) or 0)
    d = datetime(day.year, day.month, day.day, hh, mm)
    ts = d.timestamp()
    if not explicit and ts <= time.time():
        ts += 86400                                       # Uhrzeit schon vorbei -> morgen
    return ts


def t_set_reminder(text: str, minutes: float = None, at: str = None, call: bool = False):
    now = time.time()
    if minutes not in (None, ""):
        due = now + max(0.1, float(minutes)) * 60
    elif at:
        due = parse_when(str(at))
        if due is None:
            return "Fehler: Zeitpunkt nicht verstanden (z. B. '15:30', 'morgen 9:00' oder '24.12. 18:00')."
    else:
        return "Fehler: Wann soll ich erinnern? (minutes oder at)"
    item = {"id": uuid.uuid4().hex[:8], "text": (text or "Timer").strip()[:200], "due": due}
    if call in (True, "true", "1", 1):
        item["call"] = True
    reminders().append(item)
    save_reminders()
    mins = round((due - now) / 60)
    how = " – ich rufe Sie dann an" if item.get("call") else ""
    return f"Erinnerung gestellt {_when(due)} (in {mins} Minuten){how}: {item['text']}"


def t_list_reminders():
    items = sorted(reminders(), key=lambda r: r["due"])
    if not items:
        return "Keine offenen Erinnerungen."
    return "Offene Erinnerungen:\n" + "\n".join(f"- {_when(r['due'])}: {r['text']}" for r in items)


def t_cancel_reminder(what: str):
    items = reminders()
    if re.search(r"^\s*(alle|alles)\s*$", what or "", re.I):
        n = len(items)
        items.clear()
        save_reminders()
        return f"{n} Erinnerungen gelöscht."
    n = pc._norm(what)
    gone = [r for r in items if n and n in pc._norm(r["text"])]
    for r in gone:
        items.remove(r)
    save_reminders()
    return f"Gelöscht: {', '.join(r['text'] for r in gone)}" if gone else "Keine passende Erinnerung gefunden."


def windows_toast(title, text):
    """Windows-Benachrichtigung (ohne Zusatzpakete, über PowerShell)."""
    if not IS_WIN:
        return
    t = html_escape(title)
    b = html_escape(text)
    script = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
              "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] > $null;"
              f"$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml('<toast><visual><binding template=\"ToastGeneric\">"
              f"<text>{t}</text><text>{b}</text></binding></visual><audio src=\"ms-winsoundevent:Notification.Reminder\"/></toast>');"
              "$app='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
              "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show("
              "[Windows.UI.Notifications.ToastNotification]::new($x))")
    pc._ps(script, 15)


def html_escape(s):
    import html as _h
    return _h.escape(s or "").replace("'", "&apos;")


# --------------------------------------------------------------------------
# Anrufe: zuerst klingelt die Nova-App (kostenlos, über die Fernverbindung), sonst Telefonanruf über Twilio
# --------------------------------------------------------------------------
CALLS = {"pending": {}, "last": None}


def twilio_ready():
    return all(cfg(k) for k in ("TWILIO_SID", "TWILIO_TOKEN", "TWILIO_FROM", "CALL_NUMBER"))


async def twilio_call(text):
    """Echter Telefonanruf: Twilio ruft CALL_NUMBER an und liest den Text vor (zweimal)."""
    from xml.sax.saxutils import escape, quoteattr
    voice = cfg("TWILIO_VOICE") or "Polly.Daniel-Neural"
    say = escape(speech.clean_for_speech(text))[:900]
    name = escape(cfg("ASSISTANT_NAME") or "Nova")
    v = quoteattr(voice)
    twiml = addr(f'<Response><Pause length="1"/><Say language="de-DE" voice={v}>Guten Tag, Sir, hier ist {name}. {say}</Say>'
                 f'<Pause length="2"/><Say language="de-DE" voice={v}>Ich wiederhole: {say}</Say>'
                 f'<Say language="de-DE" voice={v}>Auf Wiederhören, Sir.</Say></Response>')
    sid = cfg("TWILIO_SID")
    async with httpx.AsyncClient(timeout=25) as c:
        r = await c.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json", auth=(sid, cfg("TWILIO_TOKEN")),
                         data={"To": cfg("CALL_NUMBER"), "From": cfg("TWILIO_FROM"), "Twiml": twiml})
    if r.status_code >= 300:
        try:
            msg = r.json().get("message") or r.text
        except Exception:
            msg = r.text
        raise RuntimeError(f"Twilio {r.status_code}: {msg[:200]}")
    return True


async def call_user(text, reason="", mode="auto"):
    """Ruft den Nutzer an. -> Ergebnis als Text. mode: auto | app | phone"""
    text = (text or "").strip()[:600]
    if not text:
        return "Kein Text für den Anruf."
    if cfg("CALLS") != "1" and mode == "auto":
        return "Anrufe sind ausgeschaltet."
    print(f"{datetime.now():%H:%M:%S} Anruf ({reason or 'Nova'}): {text[:80]}")
    log_action("anruf", {"text": text, "grund": reason}, "gestartet")
    answered = None
    r = RELAY["r"]
    if mode in ("auto", "app") and r:
        rid = secrets.token_hex(6)
        fut = asyncio.get_running_loop().create_future()
        CALLS["pending"][rid] = fut
        try:
            await r.send({"t": "call", "id": rid, "text": text, "reason": reason, "name": cfg("ASSISTANT_NAME")})
            answered = await asyncio.wait_for(fut, int(cfg("CALL_RING_SECONDS") or 45) + 10)
        except asyncio.TimeoutError:
            answered = None
        except Exception as e:
            print("Anruf über die App fehlgeschlagen:", repr(e))
        finally:
            CALLS["pending"].pop(rid, None)
    result = None
    if answered is True:
        result = "Der Nutzer hat den Anruf in der Nova-App angenommen."
    elif answered is False:
        result = "Der Nutzer hat den Anruf abgelehnt."
    elif mode in ("auto", "phone") and twilio_ready():
        try:
            await twilio_call(text)
            result = f"In der App nicht angenommen – Telefonanruf an {cfg('CALL_NUMBER')} gestartet."
        except Exception as e:
            result = f"Telefonanruf fehlgeschlagen: {e}"
    elif mode == "phone":
        result = "Für Telefonanrufe fehlen noch die Twilio-Angaben (⚙ → Anrufe)."
    else:
        result = ("Nicht erreicht: In der App wurde nicht abgenommen" if r else
                  "Nicht erreicht: Keine Fernverbindung zur Handy-App") + \
                 ("" if twilio_ready() else " (und kein Telefonanruf eingerichtet).")
    CALLS["last"] = {"ts": time.time(), "text": text, "result": result}
    log_action("anruf", {"text": text}, result)
    print("Anruf:", result)
    return result


PHONE_CMDS = {}
PHONE_ACTIONS = PHONE_ACTIONS_LIST


async def phone_command(action, args):
    r = RELAY["r"]
    if not r:
        return "Ich erreiche Ihr Handy nicht: Die Nova-App ist nicht mit Fernverbindung gekoppelt (⚙ → Handy-App)."
    rid = secrets.token_hex(6)
    fut = asyncio.get_running_loop().create_future()
    PHONE_CMDS[rid] = fut
    try:
        await r.send({"t": "phone_cmd", "id": rid, "action": action, "args": args})
        res = await asyncio.wait_for(fut, 60)          # Bestätigung am Handy kann etwas dauern
        return res.get("text") or ("Erledigt." if res.get("ok") else "Hat nicht geklappt.")
    except asyncio.TimeoutError:
        return "Das Handy antwortet nicht (kein Internet, oder die Nova-App ist dort nicht eingerichtet)."
    finally:
        PHONE_CMDS.pop(rid, None)


PHONE_RISKY = (r"\b(senden|send|absenden|abschicken|kaufen|buy|bezahlen|zahlen|pay|bestellen|order|kostenpflichtig|überweisen|"
               r"löschen|delete|entfernen|deinstallieren|uninstall|zurücksetzen|reset|abonnieren|posten|veröffentlichen|teilen|"
               r"share|anrufen|bestätigen|confirm|abmelden)\b")


def t_handy_adb(aktion, wert=None, ziel=None, x=None, y=None, x2=None, y2=None, befehl=None, erklaerung=None):
    """ADB-Werkzeug. Ist das Handy nicht verbunden, bittet Nova die App (über die Fernverbindung), das WLAN-Debugging
    einzuschalten, und versucht es dann nochmal."""
    try:
        dev = adb_ctl.connect()
    except Exception as e:
        return f"Fehler: ADB nicht verfügbar ({e}). Einrichten: Nova ⚙ → „Handy per ADB“."
    if not dev and aktion != "verbinden" and RELAY["r"] and OVERLAY["loop"]:
        try:
            asyncio.run_coroutine_threadsafe(phone_command("adb_wlan", {"wert": "an"}), OVERLAY["loop"]).result(20)
        except Exception:
            pass
        for _ in range(4):
            time.sleep(2)
            if adb_ctl.connect():
                break
    return adb_ctl.tool(aktion, wert=wert, ziel=ziel, x=x, y=y, x2=x2, y2=y2, befehl=befehl, erklaerung=erklaerung)


def t_phone_control(aktion, ziel=None, text=None, zeit=None, sekunden=None, wert=None, bestaetigt=None):
    if aktion not in PHONE_ACTIONS:
        return f"Unbekannte Handy-Aktion {aktion}."
    loop = OVERLAY["loop"]
    if not loop:
        return "Gerade nicht möglich."
    args = {k: v for k, v in (("ziel", ziel), ("text", text), ("zeit", zeit), ("sekunden", sekunden), ("wert", wert),
                              ("bestaetigt", bestaetigt)) if v not in (None, "")}
    return asyncio.run_coroutine_threadsafe(phone_command(aktion, args), loop).result(70)


GOOGLE = google_api.Google(DATA_DIR, cfg, parse_when=lambda t: parse_when(t))
GOOGLE_WRITES = {"kalender_anlegen", "kalender_loeschen", "mail_entwurf", "mail_senden", "aufgabe_anlegen", "aufgabe_erledigt"}


def t_google(aktion, **kw):
    loop = OVERLAY["loop"]
    if not loop:
        return "Gerade nicht möglich."
    try:
        res = asyncio.run_coroutine_threadsafe(GOOGLE.run(aktion, kw), loop).result(60)
    except Exception as e:
        return f"Google: {e}"
    if aktion in GOOGLE_WRITES and not str(res).startswith(("Wann", "An ", "Welche", "Kein", "Unbekannt")):
        sync_log(res)
    return res


def t_call_user(text):
    """Werkzeug: Anruf im Hintergrund starten (das Klingeln dauert, Nova soll derweil weiterreden)."""
    if cfg("CALLS") != "1":
        return "Anrufe sind ausgeschaltet (⚙ → Anrufe)."
    if not RELAY["r"] and not twilio_ready():
        return "Ich kann Sie nicht anrufen: Weder die Handy-App (Fernverbindung) noch ein Telefonanruf ist eingerichtet."
    loop = OVERLAY["loop"]
    if not loop:
        return "Anruf gerade nicht möglich."
    asyncio.run_coroutine_threadsafe(call_user(text, "Auftrag"), loop)
    return "Anruf wird gestartet – zuerst klingelt die Nova-App, sonst kommt ein Telefonanruf."


async def reminder_loop():
    while True:
        await asyncio.sleep(1)
        now = time.time()
        due = [r for r in reminders() if r["due"] <= now]
        if not due:
            continue
        for r in due:
            reminders().remove(r)
        save_reminders()
        for r in due:
            print(f"{datetime.now():%H:%M:%S} Erinnerung: {r['text']}")
            log_action("erinnerung", {"text": r["text"]}, "ausgelöst")
            threading.Thread(target=windows_toast, args=(cfg("ASSISTANT_NAME"), r["text"]), daemon=True).start()
            text = f"Sir, Sie wollten erinnert werden: {r['text']}"
            if r.get("call"):                       # Erinnerung per Anruf (Handy-App, sonst Telefon)
                asyncio.create_task(call_user(f"Sie wollten erinnert werden: {r['text']}", "Erinnerung"))
            elif RELAY["r"]:                         # sonst als Benachrichtigung aufs Handy
                asyncio.create_task(RELAY["r"].send({"t": "reminder", "text": r["text"]}))
            for i, send in enumerate(list(CLIENT_SENDS.values())):
                try:
                    await send({"type": "reminder", "text": r["text"]})
                    if i == 0:
                        await speak(text, send)
                except Exception:
                    pass


# --------------------------------------------------------------------------
# Ausführen, Sicherheit, Log
# --------------------------------------------------------------------------
IMPL = {"open": t_open, "run_command": t_run_command, "screenshot": t_screenshot, "mouse": t_mouse,
        "type_text": t_type_text, "press_keys": t_press_keys, "system_info": t_system_info,
        "close_app": pc.close_app, "window": pc.window, "list_apps": pc.list_apps, "volume": pc.volume,
        "media": pc.media, "video": media_ctl.video, "musik": media_ctl.musik,
        "app_lautstaerke": media_ctl.app_lautstaerke, "jetzt_laeuft": media_ctl.jetzt_laeuft, "brightness": pc.brightness, "power": pc.power, "save_screenshot": pc.save_screenshot,
        "find_files": pc.find_files, "show_in_explorer": pc.show_in_explorer, "create": pc.create,
        "rename": pc.rename, "move": pc.move, "copy": pc.copy, "delete": pc.delete, "read_file": pc.read_file,
        "clipboard": pc.clipboard, "web_search": t_web_search, "web_fetch": t_web_fetch,
        "set_reminder": t_set_reminder, "list_reminders": t_list_reminders, "cancel_reminder": t_cancel_reminder,
        "remember": t_remember, "forget": t_forget, "call_user": lambda text: t_call_user(text),
        "phone_control": t_phone_control, "handy_adb": t_handy_adb, "smart_home": SMART.tool, "google": lambda aktion, **kw: t_google(aktion, **kw)}
SLOW_TOOLS = {"web_search": "web", "web_fetch": "web", "find_files": "files"}
ACTION_LOG = DATA_DIR / "actions.log"
LAST_POWER = {"ts": 0.0}


def log_action(name, inp, result):
    """Jede ausgeführte Aktion landet in %APPDATA%\\Nova\\actions.log."""
    if name in SYNC_LOG_TOOLS and isinstance(result, str) and not re.match(r"^(Fehler|Unbekannt|Fehlende)", result):
        try:
            sync_log(result if name != "anruf" else f"Anruf: {result}")
        except Exception:
            pass
    try:
        args = json.dumps(inp or {}, ensure_ascii=False)[:300]
        res = (result if isinstance(result, str) else "[Bild/Daten]").replace("\n", " ")[:200]
        with open(ACTION_LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{name}\t{args}\t{res}\n")
    except OSError:
        pass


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
        "web_search": lambda: f"suche: {inp.get('query')}",
        "web_fetch": lambda: f"lese {inp.get('url', '')[:70]}",
        "find_files": lambda: f"suche Dateien: {inp.get('name')}",
        "volume": lambda: f"Lautstärke {inp.get('action')} {inp.get('level') or ''}".strip(),
        "close_app": lambda: f"schließe {inp.get('name')}",
        "window": lambda: f"Fenster {inp.get('action')}: {inp.get('name')}",
        "set_reminder": lambda: f"Erinnerung: {inp.get('text')}",
        "remember": lambda: f"merke mir: {inp.get('fact')}",
        "forget": lambda: f"vergesse: {inp.get('what')}",
        "delete": lambda: f"Papierkorb: {inp.get('path')}",
        "power": lambda: {"lock": "sperre den PC", "sleep": "Energiesparmodus", "restart": "Neustart",
                          "shutdown": "herunterfahren", "logoff": "abmelden", "cancel": "Herunterfahren abbrechen"
                          }.get(inp.get("action"), inp.get("action")),
        "media": lambda: f"Medien: {inp.get('action')}",
        "video": lambda: f"Video {inp.get('aktion')} {inp.get('nummer') or inp.get('titel') or inp.get('suche') or ''}".strip(),
        "musik": lambda: f"Musik {inp.get('aktion')} {inp.get('suche') or ''}".strip(),
        "app_lautstaerke": lambda: f"Lautstärke {inp.get('app') or ''} {inp.get('aktion')} {inp.get('wert') or ''}".strip(),
        "jetzt_laeuft": lambda: "schaue, was gerade läuft",
        "smart_home": lambda: f"Smart Home: {inp.get('aktion')} {inp.get('geraet') or inp.get('raum') or ''} {inp.get('wert') or ''}".strip(),
        "handy_adb": lambda: f"Handy (ADB): {inp.get('aktion')} {inp.get('wert') or inp.get('ziel') or ''}".strip(),
        "brightness": lambda: f"Helligkeit {inp.get('action')} {inp.get('level') or ''}".strip(),
        "show_details": lambda: f"zeige Details: {inp.get('title') or ''}".strip(),
        "list_apps": lambda: "schaue, was offen ist",
        "clipboard": lambda: "lese Zwischenablage" if inp.get("action") == "get" else "Text in die Zwischenablage",
        "create": lambda: f"lege an: {inp.get('path')}",
        "rename": lambda: f"benenne um: {inp.get('path')} → {inp.get('new_name')}",
        "move": lambda: f"verschiebe {inp.get('source')} → {inp.get('destination')}",
        "copy": lambda: f"kopiere {inp.get('source')} → {inp.get('destination')}",
        "read_file": lambda: f"lese {inp.get('path')}",
        "show_in_explorer": lambda: f"zeige im Explorer: {inp.get('path')}",
        "save_screenshot": lambda: "speichere Screenshot",
        "list_reminders": lambda: "schaue nach Erinnerungen",
        "cancel_reminder": lambda: f"lösche Erinnerung: {inp.get('what')}",
    }.get(name, lambda: f"{name} {json.dumps(inp, ensure_ascii=False)[:80] if inp else ''}".strip())()


async def exec_tool(name, inp, ask):
    inp = inp if isinstance(inp, dict) else {}
    if name == "run_command":
        if cfg("ALLOW_CONSOLE") != "1":
            return ("Fehler: Konsolen-Befehle sind in den Einstellungen ausgeschaltet. Nutze ein anderes Werkzeug "
                    "oder sag dem Nutzer, dass er sie unter ⚙ erlauben kann.")
        expl = (inp.get("erklaerung") or "einen Konsolenbefehl ausführen").strip().rstrip(".")
        if not await ask("Konsolenbefehl ausführen?", inp.get("command", ""), f"Ich würde jetzt {expl}. Soll ich?"):
            return "Der Nutzer hat die Ausführung abgelehnt."
    q = pc.needs_confirm(name, inp)
    if name == "google" and inp.get("aktion") in google_api.CONFIRM:
        q = (f"Soll ich die Mail an {inp.get('an')} wirklich senden?", f"Betreff: {inp.get('betreff', '')}\n\n{inp.get('text', '')}") \
            if inp.get("aktion") == "mail_senden" else (f"Soll ich den Termin „{inp.get('suche', '')}“ wirklich löschen?", "Google-Kalender")
    if name == "phone_control":
        inp.pop("bestaetigt", None)                   # bestätigen darf nur der Nutzer
        if inp.get("aktion") in ("tippen", "lange_tippen") and re.search(PHONE_RISKY, str(inp.get("ziel", "")), re.I):
            q = (f"Soll ich auf dem Handy „{inp.get('ziel')}“ antippen?", "Handy-Steuerung")
        if inp.get("aktion") == "aktion" and re.search(PHONE_RISKY, str(inp.get("wert", "")), re.I):
            q = (f"Soll ich auf dem Handy bei „{inp.get('ziel')}“ „{inp.get('wert')}“ ausführen?", "Handy-Steuerung")
        if inp.get("aktion") == "ziehen" and re.search(PHONE_RISKY, str(inp.get("wert", "")), re.I):
            q = (f"Soll ich auf dem Handy „{inp.get('ziel')}“ auf „{inp.get('wert')}“ ziehen?", "Handy-Steuerung")
        if inp.get("aktion") == "antworten":
            q = (f"Soll ich {inp.get('ziel') or 'der Person'} auf dem Handy antworten?", f"„{inp.get('text', '')}“")
    if name == "handy_adb" and inp.get("aktion") in adb_ctl.RISKY:
        what = {"shell": f"am Handy ausführen: {inp.get('befehl', '')}", "app_deinstallieren": f"„{inp.get('ziel')}“ vom Handy deinstallieren",
                "apk_installieren": f"{inp.get('ziel')} aufs Handy installieren"}[inp["aktion"]]
        q = (f"Soll ich {(inp.get('erklaerung') or what).rstrip('.')}?", what)
    if name == "smart_home":
        q = await asyncio.to_thread(SMART.confirm_question, inp) or q
    if q and not await ask("Wirklich?", q[1], q[0]):
        return "Der Nutzer hat abgelehnt – nichts gemacht."
    if q and name == "phone_control":
        inp["bestaetigt"] = True                      # am PC bestätigt -> Handy fragt nicht nochmal
    if name == "wait":
        await asyncio.sleep(max(0.0, min(float(inp.get("seconds", 1)), 15)))
        return "Gewartet."
    if name == "show_details":
        ctx = TURN.get()
        links = [str(x) for x in inp.get("links") or []]
        if ctx is not None:
            await ctx["send"]({"type": "details", "title": inp.get("title") or "Details", "text": inp.get("text", ""),
                               "links": links})
        return "Wird im Fenster angezeigt (nicht vorgelesen). Sag kurz, dass die Details im Fenster stehen."
    fn = IMPL.get(name)
    if not fn:
        return f"Unbekanntes Werkzeug {name}"
    import inspect
    params = inspect.signature(fn).parameters
    args = {k: v for k, v in inp.items() if k in params and v is not None}
    missing = [k for k, p in params.items() if p.default is inspect.Parameter.empty and k not in args]
    if missing:
        return f"Fehlende Angabe(n) für {name}: {', '.join(missing)}"
    if name == "power" and args.get("action") in ("restart", "shutdown"):
        LAST_POWER["ts"] = time.time()
    return await asyncio.to_thread(fn, **args)


# --------------------------------------------------------------------------
# Sprachausgabe: satzweise, damit Nova schon beim ersten Satz losredet
# --------------------------------------------------------------------------
TTS_ENGINES = ("edge", "gemini", "elevenlabs")
TTS_STATE = {"pause_until": {}, "gemini_model": None, "last_error": ""}


def tts_error_text(msg):
    """Technische Fehlermeldung der Stimmen-Dienste -> verständlicher Hinweis."""
    m = msg or ""
    low = m.lower()
    if "kein gemini-key" in low:
        return "Kein Gemini-API-Key eingetragen – bei der Stimme unter ⚙ eintragen (kostenlos auf aistudio.google.com/apikey)."
    if "kein elevenlabs-key" in low:
        return "Kein ElevenLabs-Key eingetragen."
    if "expired" in low:
        return "Der Gemini-API-Key ist abgelaufen – auf aistudio.google.com/apikey einen neuen erstellen und unter ⚙ eintragen."
    if "api_key_invalid" in low or "api key not valid" in low or "invalid api key" in low or m.startswith("401"):
        return "Der API-Key wurde abgelehnt (ungültig oder gelöscht) – bitte einen neuen von aistudio.google.com/apikey eintragen."
    if "service_disabled" in low or "has not been used" in low or "api_key_service_blocked" in low or "blocked" in low:
        return ("Dieser Key darf die Gemini-Schnittstelle nicht benutzen (Einschränkung im Google-Projekt). "
                "Am einfachsten einen neuen Key auf aistudio.google.com/apikey erstellen.")
    if "permission_denied" in low or m.startswith("403"):
        return "Google verweigert den Zugriff mit diesem Key (403) – Key auf aistudio.google.com/apikey prüfen oder neu erstellen."
    if "resource_exhausted" in low or "quota" in low or m.startswith("429"):
        return ("Das kostenlose Tageskontingent der Gemini-Stimme ist aufgebraucht – bis morgen spricht die Microsoft-Stimme. "
                "(Mehr geht mit aktivierter Abrechnung im Google-Konto.)")
    if m.startswith("404"):
        return "Google hat das Sprachmodell geändert – Nova sucht das neue automatisch. Bitte gleich noch einmal probieren."
    if "user location is not supported" in low or "failed_precondition" in low:
        return "Gemini-Sprachausgabe ist für diesen Key/Standort nicht freigeschaltet."
    return m


async def tts_bytes(text):
    """Sprachausgabe als MP3. Natürlichere Dienste (Gemini/ElevenLabs) mit automatischem Rückfall auf Microsoft."""
    text = addr(text)
    eng = cfg("TTS_ENGINE")
    if eng in ("gemini", "elevenlabs") and time.time() > TTS_STATE["pause_until"].get(eng, 0):
        try:
            data = await (tts_gemini(text) if eng == "gemini" else tts_eleven(text))
            TTS_STATE["last_error"] = ""
            return data
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:200]
            TTS_STATE["last_error"] = msg
            # Kontingent/Schlüssel-Problem: eine Weile direkt Microsoft nehmen statt jedes Mal zu warten
            wait = 600 if re.search(r"\b(401|403|429|quota|RESOURCE_EXHAUSTED|credits?)\b", msg, re.I) else 60
            TTS_STATE["pause_until"][eng] = time.time() + wait
            print(f"Stimme {eng} nicht verfügbar ({msg}) – nehme Microsoft.")
    return await tts_edge(text)


def pcm_to_mp3(pcm: bytes, rate: int) -> bytes:
    """Rohes 16-Bit-PCM (mono) -> MP3 (für alle Wiedergabewege gleich)."""
    import io as _io

    import av
    import numpy as np
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    # Gegen das Knacken: sanft ein- und ausblenden, Gleichanteil weg, kurze Stille am Ende
    if a.size:
        a -= float(a.mean())
        fi, fo = min(a.size, int(rate * 0.012)), min(a.size, int(rate * 0.06))
        a[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
        a[a.size - fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32) ** 2
    a = np.concatenate([a, np.zeros(int(rate * 0.15), dtype=np.float32)])
    samples = np.clip(a, -32768, 32767).astype("<i2")
    out = _io.BytesIO()
    cont = av.open(out, "w", format="mp3")
    st = cont.add_stream("libmp3lame", rate=rate)
    st.layout = "mono"
    frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
    frame.sample_rate = rate
    for p in st.encode(frame):
        cont.mux(p)
    for p in st.encode(None):
        cont.mux(p)
    cont.close()
    return out.getvalue()


async def gemini_tts_model(key):
    """Bestes verfügbares Gemini-Sprachmodell (Flash bevorzugt: schneller)."""
    m = cfg("GEMINI_TTS_MODEL")
    if m and m != "auto":
        return m
    if TTS_STATE["gemini_model"]:
        return TTS_STATE["gemini_model"]
    chosen = "gemini-2.5-flash-preview-tts"
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 200},
                            headers={"x-goog-api-key": key})
        ids = [x["name"].replace("models/", "") for x in r.json().get("models", [])]
        cands = []
        for i in ids:
            mm = re.match(r"gemini-(\d+(?:\.\d+)?)-(flash|pro)(-lite)?(?:-preview)?-tts", i)
            if mm:
                cands.append((mm.group(3) is None, mm.group(2) == "flash", float(mm.group(1)), "preview" not in i, i))
        if cands:
            chosen = sorted(cands, reverse=True)[0][-1]
    except Exception as e:
        print("Gemini-Sprachmodelle:", e)
    TTS_STATE["gemini_model"] = chosen
    return chosen


async def tts_gemini(text):
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("kein Gemini-Key")
    model = await gemini_tts_model(key)
    voice = cfg("GEMINI_TTS_VOICE") or "Charon"
    style = tts_style_clean(cfg("TTS_STYLE")).rstrip(". ")
    # Googles Aufbau für Sprachmodelle: Regie-Hinweise getrennt, gesprochen wird nur der Teil unter TRANSCRIPT.
    # Hat Nova gemerkt, dass Gemini die Hinweise trotzdem mitspricht, geht nur noch der reine Text hin.
    styled = f"### DIRECTOR'S NOTES\n{style}. Sprache: Deutsch.\n\n#### TRANSCRIPT\n{text}"
    prompts = [text] if TTS_STATE.get("gemini_plain") else [styled, text]
    best = None
    for prompt in prompts:
        try:
            pcm, rate = await _gemini_tts_call(key, model, voice, prompt)
        except RuntimeError as e:
            # Sprachmodell von Google abgeschaltet/umbenannt -> neu suchen und einmal wiederholen
            if not str(e).startswith("404") or cfg("GEMINI_TTS_MODEL") not in ("", "auto") or TTS_STATE.get("retried"):
                raise
            TTS_STATE["gemini_model"] = ""
            TTS_STATE["retried"] = True
            try:
                model = await gemini_tts_model(key)
                pcm, rate = await _gemini_tts_call(key, model, voice, prompt)
            finally:
                TTS_STATE["retried"] = False
        pcm = speech_trim(pcm, rate)
        if prompt is styled:
            gemini_leak_check(pcm, rate, text)
        secs = len(pcm) / 2 / rate
        if best is None or secs < best[2]:
            best = (pcm, rate, secs)
        if secs <= tts_max_secs(text):
            break
        print(f"Gemini-Stimme: {secs:.1f} s für {len(text)} Zeichen – vermutlich doppelt/Anweisung gelesen, neu.")
    pcm, rate, _ = best
    return await asyncio.to_thread(pcm_to_mp3, pcm, rate)


LEAK_WORDS = ("sag auf deutsch", "sprich auf deutsch", "director", "transcript", "transkript", "regie", "butler",
              "sprache deutsch", "sprache: deutsch", "audio profile", "kultiviert")


def gemini_leak_check(pcm, rate, text):
    """Im Hintergrund mit der eigenen Spracherkennung prüfen, ob Gemini die Regie-Hinweise mitgesprochen hat
    (die ersten Sätze nach dem Start). Wenn ja: ab sofort nur noch den reinen Text schicken."""
    if TTS_STATE.get("gemini_plain") or TTS_STATE.get("leak_checks", 0) >= 4 or cfg("STT_ENGINE") != "whisper":
        return
    TTS_STATE["leak_checks"] = TTS_STATE.get("leak_checks", 0) + 1

    def run():
        try:
            import numpy as np
            a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
            n = int(a.size * 16000 / rate)
            a16 = np.interp(np.linspace(0, a.size - 1, n), np.arange(a.size), a).astype("<i2")
            heard = norm_leak(transcribe(a16.tobytes()))
            said = norm_leak(text)
            if any(w in heard and w not in said for w in LEAK_WORDS):
                TTS_STATE["gemini_plain"] = True
                print(f"Gemini-Stimme hat die Regie-Hinweise mitgesprochen ({heard[:80]!r}) – ab jetzt nur noch reiner Text.")
        except Exception as e:
            print("Gemini-Prüfung:", e)
    threading.Thread(target=run, daemon=True).start()


def norm_leak(t):
    return re.sub(r"[^a-zäöüß: ]+", " ", (t or "").lower()).replace("  ", " ")


def tts_max_secs(text):
    """Höchstens plausible Sprechdauer (ruhiger Butler ~12 Zeichen/s, mit Luft für Pausen)."""
    return len(text) / 12 * 1.6 + 1.5


def speech_trim(pcm, rate):
    """Knackser/Störgeräusche nach dem letzten Wort entfernen (Gemini hängt oft einen kurz nach dem Satz an).

    Sprache = anhaltend laute Abschnitte (>= 70 ms). Danach bleibt nur, was direkt anschließt und wie Sprache klingt
    (z. B. ein leises End-t); kurze, impulsartige Stöße werden verworfen – auch wenn sie dicht am Wort liegen.
    Am Ende ein kurzer, weicher Ausklang statt 150 ms Rest, in dem früher der Knackser stecken blieb."""
    import numpy as np
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    fr = max(1, int(rate * 0.005))                                  # 5-ms-Rahmen
    n = a.size // fr
    if n < 40:
        return pcm
    blocks = a[: n * fr].reshape(n, fr)
    rms = np.sqrt((blocks ** 2).mean(axis=1))
    peak = np.abs(blocks).max(axis=1)
    ref = float(np.percentile(rms, 95)) or 1.0
    floor = float(np.percentile(rms, 10))
    thr = max(ref * 0.025, floor * 3, 30.0)
    loud = rms > thr
    segs, i = [], 0                                                 # laute Abschnitte, Lücken < 20 ms zusammenfassen
    while i < n:
        if loud[i]:
            j = i
            while j < n and (loud[j] or (j + 4 < n and loud[j:j + 4].any())):
                j += 1
            segs.append((i, j))
            i = j
        else:
            i += 1
    if not segs:
        return pcm
    speech = [k for k, (s0, s1) in enumerate(segs) if s1 - s0 >= 14 and rms[s0:s1].max() > ref * 0.08]
    if not speech:
        return pcm
    last = speech[-1]
    keep_end = segs[last][1]
    for s0, s1 in segs[last + 1:]:
        dur, gap = s1 - s0, s0 - keep_end
        seg = a[s0 * fr:s1 * fr]
        crest = float(np.abs(seg).max()) / (float(np.sqrt((seg ** 2).mean())) or 1.0)
        plosive = gap <= 20 and 6 <= dur < 14 and crest < 5.5 and rms[s0:s1].max() < ref * 0.7
        if not plosive:
            break                                                    # ab hier nur noch Knackser/Rauschen
        keep_end = s1
    # Knackser, der direkt am letzten Laut klebt (Lücke < 20 ms): plötzlicher Spitzenwert nach dem Abklingen
    for j in range(max(segs[last][0] + 10, keep_end - 8), keep_end):
        before = peak[max(0, j - 3):j - 1].max() if j - 1 > max(0, j - 3) else 0
        if peak[j] > 3 * before and peak[j] > thr * 4 and peak[j] / (rms[j] or 1) > 5 and rms[j - 1] < ref * 0.3:
            segs.append((j, keep_end))
            keep_end = j
            break
    tail = int(0.07 * rate)                                          # 70 ms weicher Ausklang
    end = min(a.size, keep_end * fr + tail)
    out = a[:end].copy()
    ramp = max(1, int(rate * 0.002))
    for s0, s1 in segs:                                              # verworfene Stöße im Ausklang stummschalten
        if s0 >= keep_end and s0 * fr < end:
            x0, x1 = max(keep_end * fr, s0 * fr - ramp), min(end, s1 * fr + ramp)
            out[x0:x1] = 0
    base = float(np.percentile(peak, 10)) + 1.0                      # leise Einzel-Klicks im Ausklang
    for j in range(keep_end, min(n, end // fr)):
        if peak[j] > max(6 * base, thr) and peak[j] / (rms[j] or 1) > 4:
            out[max(0, j * fr - ramp):min(end, (j + 1) * fr + ramp)] = 0
    fade = min(out.size, tail + 2 * fr)
    out[out.size - fade:] *= (np.cos(np.linspace(0, np.pi, fade, dtype=np.float32)) + 1) / 2
    return np.clip(out, -32768, 32767).astype("<i2").tobytes()


def tts_style_clean(style):
    """Alte Stil-Texte ("Lies den folgenden Text … vor:") in eine reine Beschreibung umwandeln."""
    s = (style or DEFAULTS["TTS_STYLE"]).strip()
    s = re.sub(r"(?i)^lies (den folgenden|diesen|den) text (auf deutsch )?vor\s*[–-]?\s*(wie )?", "", s)
    s = re.sub(r"(?i)\s*lies nur den text,? füge nichts hinzu\s*:?\s*$", "", s).rstrip(" :")
    return s[:1].upper() + s[1:] if s else DEFAULTS["TTS_STYLE"]


async def _gemini_tts_call(key, model, voice, prompt):
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                         headers={"x-goog-api-key": key}, json=body)
    if r.status_code >= 300:
        raise RuntimeError(f"{r.status_code} {r.text[:300]}")
    try:
        parts = [p["inlineData"] for p in r.json()["candidates"][0]["content"]["parts"] if "inlineData" in p]
    except (KeyError, IndexError, TypeError):
        parts = []
    if not parts:
        raise RuntimeError(f"keine Audiodaten von Gemini ({r.text[:150]})")
    mm = re.search(r"rate=(\d+)", parts[0].get("mimeType", ""))
    pcm = b"".join(base64.b64decode(p["data"]) for p in parts)
    if pcm[:4] == b"RIFF" and b"data" in pcm[:200]:                 # falls doch mit WAV-Kopf: Kopf weg
        pcm = pcm[pcm.index(b"data", 0, 200) + 8:]
    gemini_sample_save(pcm, int(mm.group(1)) if mm else 24000)
    return pcm, int(mm.group(1)) if mm else 24000


def gemini_sample_save(pcm, rate):
    """Die letzten 3 Roh-Aufnahmen von Gemini als WAV aufheben (%APPDATA%\\Nova\\stimme_proben) – zum Nachhören,
    falls doch noch etwas knackt."""
    try:
        import wave
        d = DATA_DIR / "stimme_proben"
        d.mkdir(exist_ok=True)
        old = sorted(d.glob("gemini_*.wav"))
        for f in old[:-2]:
            f.unlink(missing_ok=True)
        with wave.open(str(d / f"gemini_{datetime.now():%Y%m%d_%H%M%S_%f}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm[: len(pcm) // 2 * 2])
    except Exception:
        pass


async def tts_eleven(text):
    key = cfg("ELEVEN_API_KEY")
    if not key:
        raise RuntimeError("kein ElevenLabs-Key")
    voice = cfg("ELEVEN_VOICE") or "JBFqnCBsd6RMkjVDRZzb"
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}", params={"output_format": "mp3_44100_128"},
                         headers={"xi-api-key": key},
                         json={"text": text, "model_id": cfg("ELEVEN_MODEL") or "eleven_multilingual_v2",
                               "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.25, "use_speaker_boost": True}})
    if r.status_code >= 300:
        raise RuntimeError(f"{r.status_code} {r.text[:150]}")
    return r.content


async def tts_edge(text):
    import edge_tts
    comm = edge_tts.Communicate(text, cfg("TTS_VOICE"), rate=cfg("TTS_RATE"))
    buf = bytearray()
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            buf.extend(chunk["data"])
    if not buf:
        raise RuntimeError("keine Audiodaten")
    return bytes(buf)


class Speaker:
    """Nimmt Text (auch stückweise beim Streaming) an, teilt ihn in Sätze und schickt jeden Satz als Audio,
    sobald er fertig ist. Die Oberfläche spielt die Teile nacheinander ab."""
    def __init__(self, send):
        self.send = send
        self.split = speech.SentenceSplitter()
        self.queue = asyncio.Queue()
        self.task = None
        self.spoken = []
        self.gen = 0

    @property
    def said_anything(self):
        return bool(self.spoken)

    def feed(self, text):
        for s in self.split.feed(text):
            self._enqueue(s)

    def say(self, text):
        """Ganzen Text sofort einreihen (z. B. Denk-Füller oder eine fertige Antwort)."""
        self.flush()
        sp = speech.SentenceSplitter(min_len=1)
        for s in sp.feed((text or "") + " ") + sp.flush():
            self._enqueue(s)

    def flush(self):
        for s in self.split.flush():
            self._enqueue(s)

    def _enqueue(self, sentence):
        clean = speech.clean_for_speech(sentence)
        if not re.search(r"\w", clean):
            return
        self.spoken.append(sentence)
        self.queue.put_nowait((self.gen, clean))
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._worker())

    async def _worker(self):
        while not self.queue.empty():
            gen, text = await self.queue.get()
            try:
                if gen != self.gen:
                    continue
                try:
                    data = await tts_bytes(text)
                    if gen == self.gen:
                        await self.send({"type": "audio", "data": base64.b64encode(data).decode()})
                except Exception as e:
                    print("TTS-Fallback:", e)
                    if gen == self.gen:
                        await self.send({"type": "noaudio", "text": text})
            finally:
                self.queue.task_done()

    async def finish(self):
        self.flush()
        if self.task:
            try:
                await self.task
            except Exception:
                pass
        await self.send({"type": "done"})

    def cancel(self):
        self.gen += 1
        self.split.flush()
        while not self.queue.empty():
            self.queue.get_nowait()
            self.queue.task_done()


async def speak(text, send):
    sp = Speaker(send)
    sp.say(text)
    await sp.finish()


# --------------------------------------------------------------------------
# Gehirn: gemeinsame Hilfen
# --------------------------------------------------------------------------
ANREDEN = ("Sir", "Miss", "Madam")


def anrede():
    a = (cfg("ANREDE") or "Sir").strip()
    return a if a in ANREDEN else "Sir"


def addr(text):
    """Feste Sätze ("Sehr wohl, Sir.") mit der gewählten Anrede ausgeben."""
    a = anrede()
    if a == "Sir" or not isinstance(text, str) or "Sir" not in text:
        return text
    return re.sub(r"(?<![\w/+=])Sir(?![\w/+=])", a, text)


def addr_obj(obj):
    """Anrede in allen Texten einer Nachricht an Oberfläche/Handy (Audio- und Bilddaten bleiben unberührt)."""
    if anrede() == "Sir":
        return obj
    if isinstance(obj, str):
        return addr(obj)
    if isinstance(obj, list):
        return [addr_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: (v if k in ("audio", "data", "image", "b64", "png", "key", "token") else addr_obj(v)) for k, v in obj.items()}
    return obj


def personality_path():
    custom = cfg("PERSONALITY_FILE")
    return Path(os.path.expandvars(custom)) if custom else DATA_DIR / "personality.txt"


# Hashes früherer Standard-Persönlichkeiten: unveränderte alte Dateien werden durch die neue ersetzt
OLD_DEFAULT_PERSONALITIES = {"23c4fd6b8473d3922bbb193dcb69adccc919673c7e2e4405e4a4e13619d243e0"}


def _personality_norm(t):
    return re.sub(r"\s+", " ", "\n".join(ln for ln in t.splitlines() if not ln.lstrip().startswith("#"))).strip()


def load_personality():
    p = personality_path()
    if p.exists() and not cfg("PERSONALITY_FILE"):
        try:
            import hashlib
            cur = hashlib.sha256(_personality_norm(p.read_text(encoding="utf-8-sig")).encode()).hexdigest()
            if cur in OLD_DEFAULT_PERSONALITIES:      # nie selbst bearbeitet -> auf die neue Standard-Persönlichkeit
                backup = p.with_name("personality_backup_kumpel.txt")
                if not backup.exists():               # alte Persönlichkeit als Backup behalten
                    backup.write_text(p.read_text(encoding="utf-8-sig"), encoding="utf-8")
                p.write_text((BASE / "personality_default.txt").read_text(encoding="utf-8"), encoding="utf-8")
                print("Persönlichkeit auf den neuen Standard aktualisiert.")
        except Exception as e:
            print("Persönlichkeit prüfen:", e)
    if not p.exists() and not cfg("PERSONALITY_FILE"):
        try:
            p.write_text((BASE / "personality_default.txt").read_text(encoding="utf-8"), encoding="utf-8")
        except Exception as e:
            print("Persönlichkeitsdatei nicht angelegt:", e)
    try:
        raw = p.read_text(encoding="utf-8-sig")
    except Exception:
        raw = (BASE / "personality_default.txt").read_text(encoding="utf-8")
    text = "\n".join(ln for ln in raw.splitlines() if not ln.lstrip().startswith("#")).strip()
    text = text.replace("{name}", cfg("ASSISTANT_NAME"))
    if anrede() != "Sir":
        text = addr(text).replace("siezt ihn", "siezt sie")
    return text


def system_prompt(provider):
    static, dynamic = system_prompt_parts(provider)
    return static + "\n\n" + dynamic


def system_prompt_parts(provider):
    """(fester Teil, wechselnder Teil). Der feste Teil ändert sich nur, wenn du die Persönlichkeit oder
    Einstellungen änderst, und wird bei Claude gecacht; Uhrzeit und Gedächtnis stehen im wechselnden Teil."""
    os_name = "Windows" if IS_WIN else platform.system()
    vision = provider != "ollama" or ollama_vision()
    see = ("Mit 'screenshot' kannst du den Bildschirm sehen und dann gezielt mit 'mouse' klicken." if vision else
           "Du kannst den Bildschirm nicht sehen – nutze Tastenkürzel und type_text statt Mausklicks.")
    console = ("Konsolenbefehle (run_command) nur, wenn kein anderes Werkzeug passt."
               if cfg("ALLOW_CONSOLE") == "1" else "Konsolenbefehle sind ausgeschaltet.")
    rules = f"""Du läufst auf einem {os_name}-PC und kannst ihn mit Werkzeugen steuern. Die Eingaben kommen aus einer Spracherkennung und können Hörfehler enthalten – interpretiere sie sinnvoll.
Wenn etwas am PC erledigt werden soll, mach es mit den Werkzeugen, statt zu erklären, wie es geht. {see} {console}
Medien steuerst du mit den passenden Werkzeugen: Programme starten/beenden (open, close_app), Videos im Browser (video – "spiel Video 2" = nummer 2, sonst titel/suche), Musik (musik), Lautstärke gesamt (volume) oder pro Programm (app_lautstaerke), was gerade läuft (jetzt_laeuft). Das Handy steuerst du mit phone_control; WLAN/mobile Daten/Bluetooth/Flugmodus, Handy-Screenshots, Apps beenden/installieren und Dateien übertragen per handy_adb. Licht, Steckdosen, Heizung, Rollläden, Szenen und Haushaltsgeräte (z. B. Kaffeevollautomat: "mach mir einen Espresso") steuerst du mit smart_home – Gerätenamen bei Unklarheit erst mit aktion=geraete nachsehen.
Lösch-, Überschreib- und Herunterfahr-Aktionen bestätigt das System automatisch beim Nutzer – ruf das Werkzeug einfach auf. Bei Nachrichten, E-Mails, Käufen oder Sicherheitseinstellungen fragst du vorher selbst nach.
Für aktuelle Infos (Nachrichten, Wetter, Preise, Öffnungszeiten, Ergebnisse) suchst du im Web, liest bei Bedarf die besten Treffer und fasst in eigenen Worten zusammen. Gesprochen bleibst du dabei kurz (2-4 Sätze), ohne Links vorzulesen. Gibt es deutlich mehr Infos, frag "Soll ich dir mehr Details geben?" oder zeig sie mit show_details im Fenster.
Ihr redet per Sprache hin und her wie in einem echten Gespräch: Nach deiner Antwort hört Nova automatisch weiter zu. Verabschiedet sich der Nutzer, verabschiede dich kurz.
Benutzerordner: {Path.home()}"""
    p = load_personality() + "\n\n" + rules
    if anrede() != "Sir":
        p += (f"\nSprich die Nutzerin immer mit „{anrede()}“ an (nie mit „Sir“) und siez sie.")
    if provider == "claude":
        p += ("\nDu kannst den Nutzer auf dem Handy anrufen (call_user, oder set_reminder mit call=true) – wenn er darum "
              "bittet oder etwas wirklich Wichtiges passiert.")
        p += ("\nIst eine Aufgabe für dich zu schwierig (tiefere Recherche, Programmieren, ausführliche Analyse), "
              "rufe 'schwierige_aufgabe' auf, statt zu raten.")
    dynamic = f"Aktuelle Zeit: {now_de()} Uhr."
    sp = sync_prompt()
    if sp:
        dynamic += "\n" + sp
    city = cfg("SEARCH_CITY")
    if city:
        dynamic += f" Der Nutzer wohnt in/bei {city}."
    mem = memory_prompt()
    if mem:
        dynamic += "\n" + mem
    if provider == "ollama" and ollama_thinks(cfg("OLLAMA_MODEL")):
        dynamic += "\n/no_think"
    return p, dynamic


def client_tools(provider):
    """Werkzeugliste je Gehirn (bei Ollama eine kleinere Auswahl, damit der Kontext nicht überläuft)."""
    tools = [t for t in TOOLS if t["name"] != "google" or GOOGLE.connected()]
    if cfg("ALLOW_CONSOLE") == "1":
        tools.append(CONSOLE_TOOL)
    if provider == "ollama":
        tools = [t for t in tools if t["name"] in OLLAMA_TOOL_NAMES]
        if not ollama_vision():
            tools = [t for t in tools if t["name"] not in ("screenshot", "mouse")]
    return tools


def active_tools(provider):
    return client_tools(provider)


def clean_reply(text):
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


class Conversation:
    """Verlauf pro Fenster. Wird beim Wechsel des Gehirns geleert, weil die Formate verschieden sind."""
    def __init__(self):
        self.provider = None
        self.msgs = []
        self.summary = ""          # Claude: Zusammenfassung älterer Nachrichten
        self.next_role = None      # Claude: "denk gründlich nach" ohne Frage -> gilt für die nächste

    def for_provider(self, provider):
        if provider != self.provider:
            self.provider, self.msgs, self.summary = provider, [], ""
        return self.msgs

    def claude_window(self):
        """Claude bekommt nur die letzten N Nachrichten (Frage + Endantwort, ohne Werkzeug-Details)
        und davor ggf. die Zusammenfassung."""
        window = self.msgs[-claude_history_limit():]
        while window and window[0]["role"] != "user":
            window = window[1:]
        if self.summary:
            window = [{"role": "user", "content": f"[Zusammenfassung des bisherigen Gesprächs: {self.summary}]"},
                      {"role": "assistant", "content": "Alles klar."}] + window
        return window

    def add_claude_exchange(self, text, reply):
        """Speichert Frage + Antwort; was aus dem Fenster fällt, wird zurückgegeben (für die Zusammenfassung)."""
        self.msgs += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        n = claude_history_limit()
        old = self.msgs[:-n] if len(self.msgs) > n else []
        self.msgs = self.msgs[-n:]
        return old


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


# Zusätzliches Werkzeug nur für Claude: Haiku kann damit an Sonnet abgeben.
ESCALATE_TOOL = {
    "name": "schwierige_aufgabe",
    "description": "Gibt die Anfrage an ein stärkeres Modell ab. Nur aufrufen, wenn die Aufgabe für dich zu "
                   "komplex ist (z. B. gründliche Recherche, Code schreiben, ausführliche Analyse). "
                   "Ist schon das starke Modell aktiv, löse die Aufgabe selbst.",
    "input_schema": {"type": "object", "properties": {
        "grund": {"type": "string", "description": "Kurz, warum die Aufgabe zu schwierig ist"}}},
}
CLAUDE_TOOLS = TOOLS + [CONSOLE_TOOL, ESCALATE_TOOL]       # alle denkbaren (für Prüfungen)

# Begriffe, bei denen Nova direkt das starke Modell nimmt
STRONG_KEYWORDS = [          # (Suchmuster, Name fürs Log)
    (r"recherch", "recherchieren"), (r"vergleich", "vergleichen"), (r"analys", "analysieren"),
    (r"programmier", "programmieren"), (r"\bdebug", "debuggen"), (r"\bcode\b", "Code"), (r"\bskript", "Skript"),
    (r"\berklär\w*\b.{0,40}\bausführlich|\bausführlich\w*\b.{0,40}\berklär", "ausführlich erklären"),
    (r"\bplan(e|en|ung|st|t)?\b", "planen"), (r"\btabelle", "Tabelle"),
    # Websuche mit Recherche-Charakter (einfache Fakten wie Wetter bleiben bei Haiku, siehe FAST_FACTS)
    (r"\bsuch\w*\b.{0,40}\b(im internet|online|im netz|im web)\b|\bgoogle\w*\b|was gibt'?s neues|"
     r"\bneuigkeiten\b|\bnachrichten\b|\bnews\b|aktuelle?n? (stand|infos|lage)|\bschau\w* mal nach\b", "Websuche"),
    # tiefe / emotionale Gespräche
    (r"\btraurig|\beinsam|deprimiert|depression|\bangst\b|panik|verzweifel|liebeskummer|trennung|schluss gemacht|"
     r"gestorben|\btrauer|überfordert|burn-?out|sinn des lebens|philosoph|lass uns (mal )?(drüber )?(reden|diskutieren)|"
     r"diskutier|was hältst du (eigentlich )?(davon|von)", "tiefes Gespräch"),
]
# Kurze Fakten aus dem Netz reichen mit Haiku
FAST_FACTS = r"\bwetter|wie spät ist es in|uhrzeit in|\bwas kostet|umrechn|wechselkurs|öffnungszeit|wie hoch ist|wie alt ist"
OVERRIDE_STRONG = (r"denk\w*\s+(mal\s+)?(gründlich|genau|ausführlich|richtig)\s+nach"
                   r"|(nutz|nimm|verwende|benutz)\w*\s+(das\s+|dein\s+)?stark\w*\s+modell|\bstarkes\s+modell"
                   r"|\b(nimm|nutz|mit)\w*\s+sonnet\b")
OVERRIDE_FAST = (r"^\W*(nova\W+)?(mach\s+)?schnell\b"
                 r"|(nutz|nimm|verwende|benutz)\w*\s+(das\s+)?schnell\w*\s+modell|\b(nimm|nutz|mit)\w*\s+haiku\b")


def claude_role_model(role):
    return cfg("CLAUDE_MODEL_STRONG") if role == "strong" else cfg("CLAUDE_MODEL_FAST")


def model_label(model):
    m = (model or "").lower()
    for key, label in (("haiku", "⚡ Haiku"), ("sonnet", "🧠 Sonnet"), ("opus", "🧠 Opus"), ("fable", "🧠 Fable")):
        if key in m:
            return label
    return model


def route_request(text, conv=None):
    """Welches Modell beantwortet die Anfrage? -> (rolle, grund). rolle = 'fast' oder 'strong'."""
    low = text.lower()
    if limit_state()["over"]:
        return "fast", "Monatslimit erreicht"
    mode = cfg("CLAUDE_ROUTING")
    if mode in ("fast", "strong"):
        return mode, "fest eingestellt"
    if re.search(OVERRIDE_STRONG, low):
        return "strong", "auf Wunsch gründlich"
    if re.search(OVERRIDE_FAST, low):
        return "fast", "auf Wunsch schnell"
    if conv is not None and conv.next_role:
        role, conv.next_role = conv.next_role, None
        return role, "vorher angesagt"
    for pattern, name in STRONG_KEYWORDS:
        if re.search(pattern, low):
            if name == "Websuche" and re.search(FAST_FACTS, low):
                continue
            return "strong", f"Stichwort „{name}“"
    if conv is not None:                 # lange Diskussion: die letzten Beiträge des Nutzers sind ausführlich
        recent = [m["content"] for m in conv.msgs if m["role"] == "user"][-3:]
        if len(recent) == 3 and sum(len(str(t).split()) for t in recent) / 3 > 30:
            return "strong", "lange Diskussion"
    return "fast", "Standard"


def only_override(text):
    """Bestand die Anfrage nur aus 'denk gründlich nach' / 'schnell'? Dann gilt es für die nächste Frage."""
    rest = re.sub(OVERRIDE_STRONG + "|" + OVERRIDE_FAST, " ", text.lower())
    rest = re.sub(r"\b(nova|bitte|mal|jetzt|ab jetzt|okay|ok|und|für|die|nächste|frage)\b", " ", rest)
    return not re.search(r"\w", rest)


# ---------- Kosten-Tracking ----------
USAGE_FILE = DATA_DIR / "claude_usage.jsonl"
_usage_month = {"month": None, "by_model": {}, "warned80": None, "warned100": None}


def model_prices(model, role=None):
    """USD pro 1 Mio. Tokens: (input, output, cache_read, cache_write)."""
    if role is None:
        role = "strong" if model == cfg("CLAUDE_MODEL_STRONG") else "fast"
    raw = cfg("CLAUDE_PRICE_STRONG" if role == "strong" else "CLAUDE_PRICE_FAST")
    try:
        nums = [float(x.replace(",", ".")) for x in raw.split("/") if x.strip()]
    except ValueError:
        nums = []
    if not nums:
        nums = [float(x) for x in DEFAULTS["CLAUDE_PRICE_STRONG" if role == "strong" else "CLAUDE_PRICE_FAST"].split("/")]
    inp = nums[0]
    out = nums[1] if len(nums) > 1 else inp * 5
    cread = nums[2] if len(nums) > 2 else inp * 0.1
    cwrite = nums[3] if len(nums) > 3 else inp * 1.25
    return inp, out, cread, cwrite


def usage_cost(model, u, role=None):
    inp, out, cread, cwrite = model_prices(model, role)
    w1h = min(u.get("cache_write_1h", 0), u["cache_write"])          # 1-Stunden-Cache schreiben kostet 2x Eingabe
    return (u["input"] * inp + u["output"] * out + u["cache_read"] * cread
            + (u["cache_write"] - w1h) * cwrite + w1h * 2 * inp) / 1e6


def _month_key(ts=None):
    return datetime.fromtimestamp(ts or time.time()).strftime("%Y-%m")


def _load_month():
    """Summen des aktuellen Monats aus der Datei (einmal pro Monat bzw. beim Start)."""
    month = _month_key()
    if _usage_month["month"] == month:
        return _usage_month["by_model"]
    by_model = {}
    try:
        with open(USAGE_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("month") != month:
                    continue
                _add_usage(by_model, r)
    except FileNotFoundError:
        pass
    _usage_month.update(month=month, by_model=by_model)
    return by_model


def _add_usage(by_model, r):
    m = by_model.setdefault(r["model"], {"requests": 0, "input": 0, "output": 0, "cache_read": 0,
                                         "cache_write": 0, "searches": 0, "usd": 0.0})
    m["requests"] += 1
    m["searches"] = m.get("searches", 0) + int(r.get("searches", 0))
    for k in ("input", "output", "cache_read", "cache_write"):
        m[k] += int(r.get(k, 0))
    m["usd"] += float(r.get("usd", 0))


def record_usage(model, usage, role, purpose="antwort"):
    """Speichert Tokens + Kosten einer API-Antwort (eine Zeile pro Aufruf) und gibt die Kosten zurück."""
    u = {"input": getattr(usage, "input_tokens", 0) or 0, "output": getattr(usage, "output_tokens", 0) or 0,
         "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
         "cache_write": getattr(usage, "cache_creation_input_tokens", 0) or 0}
    cc = getattr(usage, "cache_creation", None)
    w1h = int(getattr(cc, "ephemeral_1h_input_tokens", 0) or 0) if cc else 0
    if w1h:
        u["cache_write_1h"] = w1h
    usd = usage_cost(model, u, role)
    stu = getattr(usage, "server_tool_use", None)
    searches = int(getattr(stu, "web_search_requests", 0) or 0) if stu else 0
    if searches:
        try:
            usd += searches * float(cfg("CLAUDE_PRICE_SEARCH").replace(",", "."))
        except ValueError:
            usd += searches * 0.01
    rec = {"ts": round(time.time()), "month": _month_key(), "model": model, "role": role, "purpose": purpose,
           **u, "searches": searches, "usd": round(usd, 6)}
    by_model = _load_month()
    _add_usage(by_model, rec)
    try:
        with open(USAGE_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError as e:
        print("Kosten konnten nicht gespeichert werden:", e)
    return usd


def month_usage():
    by_model = _load_month()
    total = sum(m["usd"] for m in by_model.values())
    return {"month": _usage_month["month"], "by_model": by_model, "usd": total,
            "tokens": sum(m["input"] + m["output"] + m["cache_read"] + m["cache_write"] for m in by_model.values())}


def limit_usd():
    try:
        v = float(cfg("CLAUDE_LIMIT_USD").replace(",", "."))
        return v if v > 0 else 0.0
    except ValueError:
        return 0.0


def limit_state():
    lim = limit_usd()
    used = month_usage()["usd"] if lim else 0.0
    return {"limit": lim, "used": used, "pct": used / lim * 100 if lim else 0.0,
            "warn": bool(lim) and used >= 0.8 * lim, "over": bool(lim) and used >= lim}


def fmt_usd(v):
    return f"{v:.2f}".replace(".", ",") if v >= 0.01 or v == 0 else f"{v:.4f}".replace(".", ",")


def fmt_tokens(n):
    if n >= 1_000_000:
        return f"{n / 1e6:.1f}".replace(".", ",") + " Millionen"
    if n >= 1000:
        return f"{n / 1000:.0f} tausend"
    return str(n)


def usage_report():
    """Antwort auf 'Wie viel hab ich diesen Monat verbraucht?' – ohne KI, also kostenlos."""
    mu = month_usage()
    if not mu["by_model"]:
        return "Diesen Monat haben Sie noch nichts mit Claude verbraucht, Sir."
    parts = []
    for model, m in sorted(mu["by_model"].items(), key=lambda kv: -kv[1]["usd"]):
        name = model_label(model).split(" ", 1)[-1]
        tokens = m["input"] + m["output"] + m["cache_read"] + m["cache_write"]
        extra = f" und {m['searches']} Websuchen" if m.get("searches") else ""
        parts.append(f"{name} {m['requests']} Aufrufe mit {fmt_tokens(tokens)} Tokens{extra} für {fmt_usd(m['usd'])} Dollar")
    text = f"Diesen Monat haben Sie mit Claude {fmt_usd(mu['usd'])} Dollar verbraucht, Sir. " + ", ".join(parts) + "."
    lim = limit_state()
    if lim["limit"]:
        text += f" Das sind {lim['pct']:.0f} Prozent Ihres Limits von {fmt_usd(lim['limit'])} Dollar."
    return text


USAGE_QUESTION = (r"(wie\s*viel|was|wieviel).{0,50}\b(verbraucht|ausgegeben|gekostet|verbrauch)\b.{0,40}"
                  r"|\b(api|token|claude)[- ]?(kosten|verbrauch)\b")


def is_usage_question(text):
    low = text.lower()
    return bool(re.search(USAGE_QUESTION, low)) and bool(
        re.search(r"\b(ich|hab|habe|mich|mir|monat|tokens?|api|claude|wir)\b", low))


OLLAMA_INFO = {}          # Modell -> {"caps": set, "ctx": int, "size": int}
OLLAMA_PULL = {"model": "", "pct": 0, "state": "", "error": ""}


async def ollama_info(model, h=None):
    """Was kann das Modell? (Ollama /api/show: tools, vision, thinking …) – gilt für jedes Modell, auch künftige."""
    if model in OLLAMA_INFO:
        return OLLAMA_INFO[model]
    info = {"caps": set(), "ctx": 0, "family": ""}
    try:
        async with httpx.AsyncClient(timeout=10) as hh:
            d = (await hh.post(f"{OLLAMA_URL}/api/show", json={"model": model})).json()
        info["caps"] = set(d.get("capabilities") or [])
        mi = d.get("model_info") or {}
        info["ctx"] = next((int(v) for k, v in mi.items() if k.endswith(".context_length")), 0)
        info["family"] = (d.get("details") or {}).get("family", "")
        if d.get("error"):
            return info                      # nicht installiert -> nicht merken
        OLLAMA_INFO[model] = info
    except Exception:
        pass
    return info


def ollama_vision():
    """Bilder sehen: per Haken erzwungen oder vom Modell gemeldet (vision)."""
    return cfg("OLLAMA_VISION") == "1" or "vision" in OLLAMA_INFO.get(cfg("OLLAMA_MODEL"), {}).get("caps", set())


def ollama_thinks(model):
    caps = OLLAMA_INFO.get(model, {}).get("caps", set())
    return "thinking" in caps or model.startswith("qwen3")


async def ollama_ctx_model(model):
    """Ollama nimmt über die OpenAI-Schnittstelle nur seinen (kleinen) Standard-Kontext. Darum legt Nova eine
    Variante mit größerem Kontext an (teilt sich die Modelldatei, kostet keinen Speicherplatz)."""
    try:
        want = max(4096, int(cfg("OLLAMA_CTX") or 12288))
    except ValueError:
        want = 12288
    info = await ollama_info(model)
    if info.get("ctx"):
        want = min(want, info["ctx"])
    name = "nova-" + re.sub(r"[^a-z0-9._-]+", "-", model.lower()).strip("-") + f"-{want // 1024}k"
    if OLLAMA_INFO.get("_ctx", {}).get(model) == name:
        return name
    async with httpx.AsyncClient(timeout=120) as h:
        try:
            names = {m["name"] for m in (await h.get(f"{OLLAMA_URL}/api/tags")).json().get("models", [])}
            if name not in names and f"{name}:latest" not in names:
                r = await h.post(f"{OLLAMA_URL}/api/create",
                                 json={"model": name, "from": model, "parameters": {"num_ctx": want}, "stream": False})
                if r.status_code >= 400 or "error" in r.text[:200]:
                    r = await h.post(f"{OLLAMA_URL}/api/create", json={"name": name, "stream": False,
                                     "modelfile": f"FROM {model}\nPARAMETER num_ctx {want}"})
                if r.status_code >= 400 or '"error"' in r.text[:200]:
                    print("Ollama: Kontext-Variante nicht möglich:", r.text[:200])
                    return model
                print(f"Ollama: {name} angelegt (Kontext {want})")
            OLLAMA_INFO.setdefault("_ctx", {})[model] = name
            OLLAMA_INFO[name] = info
            return name
        except Exception as e:
            print("Ollama: Kontext-Variante:", e)
            return model


async def ollama_usable():
    """Ist Ollama eingerichtet (läuft und das Modell ist schon da)? Dann darf es nach dem Limit übernehmen."""
    if not ollama_installed():
        return False
    try:
        async with httpx.AsyncClient(timeout=2) as h:
            names = {m["name"] for m in (await h.get(f"{OLLAMA_URL}/api/tags")).json().get("models", [])}
    except Exception:
        return False
    model = cfg("OLLAMA_MODEL")
    return model in names or f"{model}:latest" in names


# ---------- Claude-Aufruf ----------
def claude_history_limit():
    try:
        return max(2, min(100, int(cfg("CLAUDE_HISTORY"))))
    except ValueError:
        return 10


def claude_search_tool(role):
    """Offizielles Web-Search-Tool der Claude-API (läuft bei Anthropic) – oder None für das eigene Tool."""
    if cfg("CLAUDE_SEARCH") != "server" or _CLAUDE_COMPAT.get("own_search"):
        return None
    try:
        max_uses = max(1, min(10, int(cfg("WEB_SEARCH_MAX_USES"))))
    except ValueError:
        max_uses = 3
    tool = {"type": cfg("CLAUDE_SEARCH_TOOL_STRONG" if role == "strong" else "CLAUDE_SEARCH_TOOL_FAST"),
            "name": "web_search", "max_uses": max_uses}
    loc = {"type": "approximate", "country": (cfg("SEARCH_COUNTRY") or "DE").upper()[:2],
           "timezone": cfg("SEARCH_TIMEZONE") or "Europe/Berlin"}
    if cfg("SEARCH_CITY"):
        loc["city"] = cfg("SEARCH_CITY")
    tool["user_location"] = loc
    return tool


def claude_request_parts(role="fast"):
    """Systemprompt und Werkzeuge mit Cache-Markierungen (bleiben innerhalb einer Anfrage byte-gleich)."""
    static, dynamic = system_prompt_parts("claude")
    server_search = claude_search_tool(role)
    tools = [dict(t) for t in client_tools("claude") if not (server_search and t["name"] == "web_search")]
    if server_search:
        tools.insert(0, server_search)
    tools.append(dict(ESCALATE_TOOL))
    # Fester Teil bleibt 1 Stunde im Cache (zwischen zwei Gesprächen liegen oft mehr als 5 Minuten);
    # der wachsende Verlauf wird mit dem automatischen 5-Minuten-Cache am Ende mitgecacht.
    mark = {"type": "ephemeral", "ttl": "1h"} if cfg("CLAUDE_CACHE_TTL") == "1h" else {"type": "ephemeral"}
    tools[-1]["cache_control"] = dict(mark)
    system = [{"type": "text", "text": static, "cache_control": dict(mark)},
              {"type": "text", "text": dynamic}]
    return system, tools


class Escalate(Exception):
    """Haiku schafft es nicht -> dieselbe Anfrage mit dem starken Modell."""
    def __init__(self, reason, done=()):
        super().__init__(reason)
        self.reason, self.done = reason, list(done)


def tool_call_problem(name, inp):
    """Fehlerhafter Werkzeugaufruf (unbekannt / Pflichtangaben fehlen)? -> Beschreibung, sonst None."""
    tool = next((t for t in CLAUDE_TOOLS if t["name"] == name), None)
    if name == "run_command" and cfg("ALLOW_CONSOLE") != "1":
        tool = None
    if not tool:
        return f"unbekanntes Werkzeug {name}"
    if not isinstance(inp, dict):
        return f"ungültige Angaben für {name}"
    missing = [k for k in tool["input_schema"].get("required", []) if inp.get(k) in (None, "")]
    return f"{name} ohne {', '.join(missing)}" if missing else None


def tool_failed(out):
    s = out if isinstance(out, str) else ""
    return (s.startswith(("Fehler", "Unbekanntes Werkzeug", "Fehlende Angabe"))
            or bool(re.match(r"Exit-Code [1-9]", s)) or "nicht gefunden" in s[:200])


_CLAUDE_COMPAT = {"on": False}


def is_optional_feature_rejected(e):
    """400 wegen fallbacks / Beta / top-level cache_control (nicht wegen Guthaben o. Ä.)?"""
    try:
        import anthropic
    except ImportError:
        return False
    low = str(e).lower()
    return isinstance(e, anthropic.BadRequestError) and "credit" not in low and any(
        w in low for w in ("fallback", "beta", "cache_control", "extra inputs", "unexpected"))


def is_search_rejected(e):
    """400, weil das Web-Search-Tool für dieses Modell/Konto nicht geht -> eigenes Such-Tool nehmen."""
    try:
        import anthropic
    except ImportError:
        return False
    low = str(e).lower()
    return isinstance(e, anthropic.BadRequestError) and "web_search" in low and "credit" not in low


async def _stream_once(create_stream, kw):
    """Streamt eine Antwort: Text geht sofort satzweise an die Sprachausgabe, bei Websuchen kommt ein Füller."""
    ctx = TURN.get() or {}
    speaker = ctx.get("speaker")
    async with create_stream(**kw) as stream:
        async for ev in stream:
            if ev.type == "text" and speaker:
                speaker.feed(ev.text)
            elif ev.type == "content_block_start":
                block = getattr(ev, "content_block", None)
                if getattr(block, "type", "") == "server_tool_use" and speaker and not speaker.said_anything:
                    speaker.say(speech.filler("web"))
                    await ctx["send"]({"type": "tool", "text": "suche im Web"})
        return await stream.get_final_message()


async def claude_call(client, role, model, system, tools, messages, send):
    """Ein Aufruf an die Claude-API (gestreamt, mit Wiederholung bei Überlastung). Zählt die Kosten mit."""
    kw = dict(model=model, system=system, tools=tools, messages=messages,
              max_tokens=int(cfg("CLAUDE_MAX_TOKENS_STRONG" if role == "strong" else "CLAUDE_MAX_TOKENS_FAST") or 1024),
              output_config={"effort": cfg("CLAUDE_EFFORT_STRONG" if role == "strong" else "CLAUDE_EFFORT_FAST")},
              cache_control={"type": "ephemeral"})      # Verlauf im Werkzeug-Ablauf mitcachen
    for attempt in range(4):
        try:
            if _CLAUDE_COMPAT["on"]:
                kw.pop("cache_control", None)
            if role == "strong" and "sonnet-5-5" in model and not _CLAUDE_COMPAT["on"]:
                # Lehnt Sonnet 5.5 aus Sicherheitsgründen ab, übernimmt serverseitig ein passendes Modell
                resp = await _stream_once(client.beta.messages.stream,
                                          dict(kw, betas=["server-side-fallback-2026-07-01"], fallbacks="default"))
            else:
                resp = await _stream_once(client.messages.stream, kw)
            break
        except Exception as e:
            if is_search_rejected(e) and not _CLAUDE_COMPAT.get("own_search"):
                print("Claude: Web-Search-Tool abgelehnt, nutze eigene Suche:", repr(e)[:300])
                _CLAUDE_COMPAT["own_search"] = True
                own = next(t for t in TOOLS if t["name"] == "web_search")
                kw["tools"] = [own if t.get("name") == "web_search" else t for t in kw["tools"]]
                continue
            if is_optional_feature_rejected(e) and not _CLAUDE_COMPAT["on"]:
                # Fallback/Verlaufs-Cache nicht akzeptiert -> ab jetzt ohne diese Extras weitermachen
                print("Claude: Zusatzoptionen abgelehnt, nutze einfachen Modus:", repr(e)[:300])
                _CLAUDE_COMPAT["on"] = True
                continue
            if attempt >= 2 or not is_overloaded(e):
                raise
            await send({"type": "status", "text": "server überlastet – versuche erneut"})
            await asyncio.sleep(2 * (attempt + 1))
    usd = record_usage(model, resp.usage, role)
    u = resp.usage
    print(f"Claude {model}: in {u.input_tokens}, out {u.output_tokens}, "
          f"cache lesen {getattr(u, 'cache_read_input_tokens', 0) or 0}, "
          f"cache schreiben {getattr(u, 'cache_creation_input_tokens', 0) or 0} -> {usd:.5f} $")
    return resp


def collect_sources(resp):
    """Quellen aus Websuche-Ergebnissen und Zitaten der Antwort (für die Anzeige im Fenster)."""
    ctx = TURN.get()
    if ctx is None:
        return
    for b in resp.content:
        if b.type == "web_search_tool_result" and isinstance(getattr(b, "content", None), list):
            for r in b.content:
                if getattr(r, "url", None):
                    ctx["sources"].append({"title": getattr(r, "title", "") or r.url, "url": r.url})
        for c in (getattr(b, "citations", None) or []) if b.type == "text" else []:
            if getattr(c, "url", None):
                ctx["sources"].append({"title": getattr(c, "title", "") or c.url, "url": c.url, "cited": True})


async def claude_turn(client, role, text, history, send, ask, note=None):
    """Eine Anfrage mit einem Modell, inkl. Werkzeug-Schleife. Wirft Escalate, wenn Haiku nicht weiterkommt."""
    model = claude_role_model(role)
    system, tools = claude_request_parts(role)      # pro Anfrage einmal – innerhalb bleibt alles gleich
    user_text = text if not note else f"{text}\n\n[Hinweis von Nova: {note}]"
    msgs = list(history) + [{"role": "user", "content": user_text}]
    await send({"type": "model", "label": model_label(model), "model": model})
    ctx = TURN.get() or {}
    done, fails = [], 0
    for _ in range(MAX_STEPS):
        resp = await claude_call(client, role, model, system, tools, msgs, send)
        # Antwort unverändert zurückgeben (inkl. Denk-Blöcken und Suchergebnissen) – nötig für Werkzeug-Schleifen
        msgs.append({"role": "assistant", "content": [b.to_dict() for b in resp.content]})
        collect_sources(resp)
        texts = [b.text for b in resp.content if b.type == "text" and b.text.strip()]
        uses = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason == "refusal":
            return "Dabei kann ich Ihnen leider nicht helfen, Sir."
        if resp.stop_reason == "pause_turn":         # Websuche läuft bei Anthropic noch weiter -> fortsetzen
            continue
        if not uses:
            if not texts and resp.stop_reason == "max_tokens":
                if role == "fast":
                    raise Escalate("Antwort zu lang für das schnelle Modell", done)
                return "Die Antwort wurde zu lang, Sir. Fragen Sie mich bitte etwas genauer."
            ctx["reply_spoken"] = bool(texts)        # wurde schon beim Streamen vorgelesen
            return "".join(b.text for b in resp.content if b.type == "text").strip() or "Erledigt."
        if texts:                                    # Zwischentext vor Werkzeugen ("Moment, ich schau nach")
            await send({"type": "reply", "text": " ".join(texts).strip(), "partial": True})
        results = []
        for u in uses:
            if u.name == ESCALATE_TOOL["name"]:
                if role == "fast":
                    raise Escalate((u.input or {}).get("grund") or "Haiku hält die Aufgabe für zu schwierig", done)
                results.append({"type": "tool_result", "tool_use_id": u.id,
                                "content": "Du bist bereits das starke Modell – löse die Aufgabe selbst."})
                continue
            problem = tool_call_problem(u.name, u.input)
            if problem and role == "fast":
                raise Escalate(f"fehlerhafter Werkzeugaufruf: {problem}", done)
            out = (f"Fehler: {problem}" if problem else await run_tool(u.name, u.input, send, ask))
            if tool_failed(out):
                fails += 1
                if fails >= 2 and role == "fast":
                    raise Escalate("zwei Werkzeugfehler hintereinander", done)
            else:
                fails = 0
                if not (isinstance(out, str) and "abgelehnt" in out):
                    done.append(describe(u.name, u.input))
            results.append({"type": "tool_result", "tool_use_id": u.id, "content": out})
        msgs.append({"role": "user", "content": results})
        await send({"type": "status", "text": "denkt nach"})
    return "Das hat zu viele Schritte gebraucht, ich habe abgebrochen."


async def run_claude(text, conv, send, ask):
    """Claude mit automatischem Routing: Haiku als Standard, Sonnet für schwierige Aufgaben."""
    history = conv.claude_window()
    if only_override(text):
        conv.next_role = "fast" if re.search(OVERRIDE_FAST, text.lower()) else "strong"
        return ("Sehr wohl, Sir. Die nächste Frage beantworte ich gründlich mit dem starken Modell."
                if conv.next_role == "strong" else "Sehr wohl, Sir. Die nächste Frage beantworte ich schnell.")
    lim = limit_state()
    if lim["over"] and await ollama_usable():
        await send({"type": "model", "label": "🦙 Ollama (Limit)", "model": cfg("OLLAMA_MODEL")})
        await send({"type": "tool", "text": "Claude-Monatslimit erreicht – antworte mit Ollama"})
        return await run_openai_style("ollama", text, [], send, ask)
    client = anthropic_client()
    role, why = route_request(text, conv)
    print(f"Routing: {role} ({why})")
    try:
        reply = await claude_turn(client, role, text, history, send, ask)
    except Escalate as esc:
        if cfg("CLAUDE_ROUTING") == "fast":
            return ("Das ist für das schnelle Modell zu schwierig, Sir. Stellen Sie das Routing in den Einstellungen "
                    "auf automatisch, dann übernimmt das starke Modell solche Aufgaben.")
        if limit_state()["over"]:
            return "Das ist für das schnelle Modell zu schwierig, und Ihr Monatslimit ist erreicht, Sir."
        print(f"Eskalation zu {cfg('CLAUDE_MODEL_STRONG')}: {esc.reason}")
        await send({"type": "tool", "text": f"zu schwierig für Haiku ({esc.reason}) – übernimmt Sonnet"})
        note = ("Ein schnelleres Modell ist an dieser Anfrage gescheitert. "
                + (f"Bereits erledigt: {'; '.join(esc.done)}. Wiederhole erledigte Schritte nicht. " if esc.done else ""))
        reply = await claude_turn(client, "strong", text, history, send, ask, note=note.strip())
    notice = limit_notice()
    if notice:
        ctx = TURN.get() or {}
        if ctx.get("reply_spoken") and ctx.get("speaker"):
            ctx["speaker"].say(notice)            # Antwort ist schon gesprochen -> Hinweis hinterher
    return reply + notice


def limit_notice():
    """Einmal pro Monat ansagen, wenn 80 % bzw. 100 % des Limits erreicht sind."""
    lim = limit_state()
    month = _month_key()
    if lim["over"] and _usage_month["warned100"] != month:
        _usage_month["warned100"] = _usage_month["warned80"] = month
        return (f" Nebenbei, Sir: Ihr Claude-Monatslimit von {fmt_usd(lim['limit'])} Dollar ist erreicht. "
                "Ab jetzt nehme ich nur noch das günstige Modell" + (" oder Ollama." if ollama_installed() else "."))
    if lim["warn"] and _usage_month["warned80"] != month:
        _usage_month["warned80"] = month
        return f" Nebenbei, Sir: {lim['pct']:.0f} Prozent Ihres Claude-Monatslimits sind verbraucht."
    return ""


async def summarize_old(conv, old):
    """Verdichtet herausgefallene Nachrichten mit dem schnellen Modell zu einer kurzen Zusammenfassung."""
    if not old or cfg("CLAUDE_SUMMARY") != "1" or limit_state()["over"]:
        return
    model = cfg("CLAUDE_MODEL_FAST")
    lines = "\n".join(f"{'Nutzer' if m['role'] == 'user' else 'Nova'}: {m['content'][:600]}" for m in old)
    prompt = ("Fasse das bisherige Gespräch zwischen Nutzer und Sprachassistent in höchstens 5 kurzen Sätzen "
              "auf Deutsch zusammen. Behalte Namen, Vorlieben, offene Aufgaben und wichtige Fakten.\n\n"
              + (f"Bisherige Zusammenfassung: {conv.summary}\n\n" if conv.summary else "")
              + f"Neue Nachrichten:\n{lines}")
    try:
        resp = await anthropic_client().messages.create(
            model=model, max_tokens=600, output_config={"effort": "low"},
            messages=[{"role": "user", "content": prompt}])
        record_usage(model, resp.usage, "fast", purpose="zusammenfassung")
        text = " ".join(b.text for b in resp.content if b.type == "text").strip()
        if text:
            conv.summary = text[:1500]
    except Exception as e:
        print("Zusammenfassung fehlgeschlagen:", repr(e))


def claude_error_message(e):
    """Verständliche Sprachmeldung für Claude-API-Fehler (oder None, wenn es keiner ist)."""
    try:
        import anthropic
    except ImportError:
        return None
    if isinstance(e, anthropic.APIConnectionError):
        return "Ich erreiche die Claude-Server gerade nicht. Ist das Internet da?"
    if not isinstance(e, anthropic.APIStatusError):
        return None
    code, low = e.status_code, str(e).lower()
    if code == 401:
        return "Der Claude-API-Key wurde abgelehnt – bitte über das Zahnrad prüfen."
    if code == 402 or "credit balance" in low or "billing" in low:
        return "Ihr Claude-Guthaben ist aufgebraucht, Sir. Bitte laden Sie es in der Anthropic-Konsole auf oder wechseln Sie das Gehirn."
    if code == 403:
        return "Ihr Claude-Konto darf das gerade nicht, Sir. Sehen Sie bitte in der Anthropic-Konsole nach."
    if code == 404:
        return "Dieses Claude-Modell gibt es nicht, Sir. Bitte prüfen Sie die Modellnamen in den Einstellungen."
    if code == 429:
        if "spend" in low or not e.response.headers.get("retry-after"):
            return "Das Ausgabenlimit Ihres Claude-Kontos ist erreicht, Sir. Es geht erst weiter, wenn es erhöht wird."
        return "Ich habe gerade zu viele Anfragen gestellt, Sir. Bitte warten Sie einen Moment und fragen Sie dann erneut."
    if code in (500, 502, 503, 504, 529):
        return "Die Claude-Server sind gerade überlastet, Sir. Versuchen Sie es bitte in ein, zwei Minuten erneut."
    if code == 413:
        return "Die Anfrage war zu groß für Claude."
    return None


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
                raise RuntimeError("Ollama ist nicht installiert. Sie finden es auf ollama.com/download "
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
                raise RuntimeError("Ollama startet nicht. Bitte starten Sie die Ollama-App einmal von Hand.")
    names = {m["name"] for m in tags.get("models", [])}
    if model in names or f"{model}:latest" in names:
        return await ollama_prepare(model)
    await send({"type": "tool", "text": f"lade KI-Modell {model} herunter (einmalig, ein paar GB)…"})
    async with httpx.AsyncClient(timeout=None) as h:
        async with h.stream("POST", f"{OLLAMA_URL}/api/pull", json={"name": model}) as r:
            last = -1
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                d = json.loads(line)
                if d.get("error"):
                    if "not exist" in d["error"] or "not found" in d["error"]:
                        raise RuntimeError(f"Das Modell „{model}“ gibt es bei Ollama nicht. Bitte den genauen Namen von "
                                           "ollama.com/library übernehmen (z. B. qwen3:8b) und über ⚙ eintragen.")
                    raise RuntimeError(f"Modell konnte nicht geladen werden: {d['error']}")
                if d.get("total") and d.get("completed"):
                    pct = int(d["completed"] * 100 / d["total"])
                    if pct != last and pct % 5 == 0:
                        last = pct
                        await send({"type": "status", "text": f"lädt modell {pct} %"})
    await send({"type": "tool", "text": "Modell fertig geladen."})
    return await ollama_prepare(model)


async def ollama_prepare(model):
    """Fähigkeiten prüfen und die Variante mit großem Kontext liefern."""
    info = await ollama_info(model)
    if info["caps"] and "tools" not in info["caps"]:
        raise RuntimeError(f"Das Modell {model} kann keine Werkzeuge benutzen (den PC also nicht steuern). Bitte wählen Sie "
                           "über ⚙ ein Modell mit „tools“ auf ollama.com – z. B. aus der qwen-Reihe.")
    return await ollama_ctx_model(model)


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
        model = await ollama_ready(send) or cfg("OLLAMA_MODEL")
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


def stt_preload(delay=0.0):
    """Spracherkennung im Hintergrund vorladen – beim Programmstart erst nach der Startanimation,
    damit der Start flüssig bleibt und der PC nicht kurz ausgelastet ist."""
    if cfg("STT_ENGINE") != "whisper":
        return
    if delay:
        time.sleep(delay)
    if IS_WIN:
        try:                                                     # Ladethread mit niedriger Priorität
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.GetCurrentThread.restype = ctypes.c_void_p
            k32.SetThreadPriority.argtypes = (ctypes.c_void_p, ctypes.c_int)
            k32.SetThreadPriority(k32.GetCurrentThread(), -1)    # THREAD_PRIORITY_BELOW_NORMAL
        except Exception:
            pass
    try:
        stt_model()
    except Exception:
        pass


def transcribe(pcm16: bytes) -> str:
    import numpy as np
    audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
    if audio.size < 16000 * 0.3:
        return ""
    if cfg("NOISE_REDUCTION") == "strong":                # gleichmäßiges Rauschen herausrechnen
        from audio_clean import reduce_noise
        audio = reduce_noise(audio, 2.0)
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
    inp = inp if isinstance(inp, dict) else {}
    await send({"type": "tool", "text": describe(name, inp)})
    ctx = TURN.get() or {}
    speaker = ctx.get("speaker")
    if name in SLOW_TOOLS and speaker and not speaker.said_anything:
        speaker.say(speech.filler(SLOW_TOOLS[name]))      # keine peinliche Stille bei längeren Aufgaben
    try:
        out = await exec_tool(name, inp, ask)
    except Exception as e:
        out = f"Fehler: {type(e).__name__}: {e}"
    log_action(name, inp, out)
    return out


def friendly_error(e):
    msg = claude_error_message(e)
    if msg:
        return msg
    if getattr(e, "status_code", None) == 402 or "error code: 402" in str(e).lower():
        if (cfg("PROVIDER") or "") == "gemini":
            return ("Google verlangt eine Zahlung (Fehler 402), Sir: Für Ihren Gemini-Key ist die Abrechnung aktiv, "
                    "aber es ist kein Guthaben vorhanden. Laden Sie in Google AI Studio unter Abrechnung auf – dann "
                    "gelten auch die Credits Ihres Abos – oder nutzen Sie einen Key aus einem Projekt ohne Abrechnung "
                    "für die kostenlose Stufe.")
        return "Der KI-Anbieter verlangt eine Zahlung (Fehler 402), Sir. Bitte prüfen Sie Guthaben und Abrechnung."
    s = f"{type(e).__name__}: {e}"
    low = s.lower()
    if "401" in s or "authentication" in low or "api key not valid" in low or "api_key_invalid" in low:
        return "Der API-Key wurde abgelehnt, Sir. Bitte prüfen Sie ihn über das Zahnrad."
    if "429" in s or "rate" in low and "limit" in low or "quota" in low:
        return "Das Anfragelimit ist erreicht, Sir. Bitte warten Sie einen Moment und versuchen Sie es erneut."
    if is_overloaded(e):
        return ("Die Server der KI sind gerade überlastet (Fehler 503), Sir. Das liegt nicht an Ihnen – "
                "versuch es in ein, zwei Minuten nochmal oder wechsle über ⚙ das Gehirn.")
    if "connect" in low and "11434" in low:
        return "Ollama antwortet nicht, Sir. Läuft die Ollama-App?"
    if "does not support tools" in low:
        return f"Das Modell {cfg('OLLAMA_MODEL')} kann keine Werkzeuge benutzen – bitte wählen Sie über ⚙ ein Modell mit „tools“ (z. B. aus der qwen-Reihe)."
    return s


async def handle(text, conv, send, ask, speaker=None):
    provider = cfg("PROVIDER") or "ollama"
    history = conv.for_provider(provider)
    speaker = speaker or Speaker(send)
    ctx = {"speaker": speaker, "send": send, "sources": [], "reply_spoken": False}
    TURN.set(ctx)                                 # gilt nur für diese Anfrage (eigener Task)
    if is_usage_question(text):                 # "Wie viel hab ich diesen Monat verbraucht?" – ohne KI
        reply = usage_report()
        await send({"type": "reply", "text": reply})
        speaker.say(reply)
        await speaker.finish()
        return
    snap = len(history)
    await send({"type": "status", "text": "denkt nach"})
    if provider != "claude":
        await send({"type": "model", "label": None})
    try:
        if provider == "claude":
            reply = await run_claude(text, conv, send, ask)
            old = conv.add_claude_exchange(text, reply)
            if old:
                asyncio.create_task(summarize_old(conv, old))
        else:
            reply = await run_openai_style(provider, text, history, send, ask)
    except BaseException:              # auch bei Abbruch (Stopp) den halben Verlauf verwerfen
        del history[snap:]
        raise
    finally:
        if provider != "claude":
            trim_history(history, lambda m: m["role"] == "user" and isinstance(m["content"], str)
                         and not m["content"].startswith("["))
    sources, seen = [], set()
    for src in sorted(ctx["sources"], key=lambda x: not x.get("cited")):
        if src["url"] not in seen:
            seen.add(src["url"])
            sources.append({"title": src["title"][:120], "url": src["url"]})
    await send({"type": "reply", "text": reply, "sources": sources[:8]})
    if not ctx["reply_spoken"]:
        speaker.say(reply)
    await speaker.finish()


# --------------------------------------------------------------------------
# Web-Server
# --------------------------------------------------------------------------
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    OVERLAY["loop"] = asyncio.get_running_loop()
    tasks = [asyncio.create_task(shutdown_watcher())]
    if not SELFTEST:
        tasks.append(asyncio.create_task(reminder_loop()))
        tasks.append(asyncio.create_task(phone_startup()))
        tasks.append(asyncio.create_task(tablet_startup()))        # Tablet per USB (falls eingerichtet)
    yield
    for t in tasks:
        t.cancel()


try:
    # Neuere FastAPI-Versionen haben eine eingebaute Telemetrie (OpenTelemetry). Nova braucht sie nicht –
    # und eine unpassende OpenTelemetry-Version lässt sonst jede Anfrage abstürzen.
    app = FastAPI(lifespan=lifespan, telemetry={"tracing": False, "metrics": False, "logs": False})
except TypeError:
    app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.exception_handler(json.JSONDecodeError)
async def _bad_json(req, exc):
    """Kaputter JSON-Inhalt einer Anfrage: 400 statt Serverfehler mit Traceback im Log."""
    return JSONResponse({"error": "Ungültiges JSON"}, 400)


CLIENTS = set()
CLIENT_SENDS = {}            # Fenster -> send(), z. B. für Erinnerungen
CLIENT_CONVS = {}            # Fenster -> Gespräch (für die Begrüßung)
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


# --------------------------------------------------------------------------
# Handy-Zugriff (Tailscale + PIN)
# --------------------------------------------------------------------------
import remote

SESSIONS = remote.Sessions(DATA_DIR / "remote_sessions.json")
OPEN_PATHS = ("/login", "/auth/pin", "/manifest.webmanifest", "/sw.js", "/static/icon-", "/favicon")


def request_is_remote(req):
    return remote.is_remote(req.headers.get("host"), req.headers, req.client.host if req.client else None)


@app.middleware("http")
async def remote_guard(request: Request, call_next):
    """Vom Handy (nicht vom PC selbst) geht nur etwas mit eingeschaltetem Handy-Zugriff und PIN-Anmeldung."""
    if request_is_remote(request) and not request.url.path.startswith("/phone/"):   # /phone/ prüft phone_guard
        path = request.url.path
        if cfg("REMOTE_ACCESS") != "1":
            return HTMLResponse(LOGIN_PAGE.replace("{BODY}", "<p>Der Handy-Zugriff ist in Nova ausgeschaltet.<br>"
                                                   "Einschalten: am PC in Nova ⚙ → Handy &amp; unterwegs.</p>"), 403)
        if not SESSIONS.valid(request.cookies.get(remote.Sessions.COOKIE)) and not path.startswith(OPEN_PATHS):
            if path == "/":
                return RedirectResponse("/login", 303)
            return JSONResponse({"error": "Anmeldung nötig"}, 401)
    return await call_next(request)


LOGIN_PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Nova – Anmelden</title>
<link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#02030a">
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#02030a;
color:#d6e6ff;font-family:system-ui,sans-serif;text-align:center}.b{padding:28px;max-width:340px}
h1{letter-spacing:.4em;font-weight:600;color:#3aa8ff}input{font-size:28px;letter-spacing:.4em;text-align:center;width:220px;
padding:12px;border-radius:12px;border:1px solid #ffffff33;background:#0b1020;color:#fff}button{margin-top:18px;font-size:18px;
padding:12px 34px;border:none;border-radius:12px;background:#3aa8ff;color:#02030a;font-weight:600}p{opacity:.8;line-height:1.5}
.e{color:#ff6b80;min-height:1.5em}</style></head><body><div class="b"><h1>NOVA</h1>{BODY}</div></body></html>"""
LOGIN_FORM = """<p>Bitte die PIN eingeben, die Nova am PC unter ⚙ → Handy &amp; unterwegs anzeigt.</p>
<input id="pin" inputmode="numeric" autocomplete="one-time-code" maxlength="6" autofocus>
<div class="e" id="e"></div><button id="go">Anmelden</button>
<script>
const go = async () => {
  const r = await fetch('/auth/pin', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({pin: document.getElementById('pin').value, device: navigator.userAgent})});
  const j = await r.json(); if (j.ok) location.href = '/'; else document.getElementById('e').textContent = j.error;
};
document.getElementById('go').onclick = go;
document.getElementById('pin').addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
</script>"""


@app.get("/login")
async def login_page():
    return HTMLResponse(LOGIN_PAGE.replace("{BODY}", LOGIN_FORM))


@app.post("/auth/pin")
async def auth_pin(req: Request):
    data = await req.json()
    token, err = SESSIONS.login(data.get("pin", ""), cfg("REMOTE_PIN"), str(data.get("device", "")))
    if not token:
        log_action("handy-anmeldung", {"ok": False}, err)
        return JSONResponse({"ok": False, "error": err})
    log_action("handy-anmeldung", {"ok": True}, str(data.get("device", ""))[:80])
    resp = JSONResponse({"ok": True})
    resp.set_cookie(remote.Sessions.COOKIE, token, max_age=365 * 86400, httponly=True, secure=True, samesite="lax")
    return resp


@app.get("/remote/status")
async def remote_status(req: Request):
    st = await asyncio.to_thread(remote.tailscale_status)
    local = not request_is_remote(req)
    return JSONResponse({"enabled": cfg("REMOTE_ACCESS") == "1", "pin": cfg("REMOTE_PIN") if local else "",
                         "devices": len(SESSIONS.tokens), "tailscale": st, "url": st.get("url", ""), "local": local})


@app.post("/remote/enable")
async def remote_enable(req: Request):
    if request_is_remote(req):
        return JSONResponse({"ok": False, "error": "Das geht nur am PC."}, 403)
    on = bool((await req.json()).get("on"))
    if not on:
        save_settings({"REMOTE_ACCESS": "0"})
        await asyncio.to_thread(remote.serve_off)
        return JSONResponse({"ok": True, "enabled": False})
    if not cfg("REMOTE_PIN"):
        save_settings({"REMOTE_PIN": remote.new_pin()})
    ok, info, link = await asyncio.to_thread(remote.serve_on, LIFE["port"])
    if ok:
        save_settings({"REMOTE_ACCESS": "1"})
        log_action("handy-zugriff", {"an": True}, info)
    return JSONResponse({"ok": ok, "enabled": ok, "url": info if ok else "", "error": "" if ok else info,
                         "link": link, "pin": cfg("REMOTE_PIN")})


@app.post("/remote/newpin")
async def remote_newpin(req: Request):
    if request_is_remote(req):
        return JSONResponse({"ok": False, "error": "Das geht nur am PC."}, 403)
    save_settings({"REMOTE_PIN": remote.new_pin()})
    SESSIONS.logout_all()                       # alle Handys müssen sich neu anmelden
    return JSONResponse({"ok": True, "pin": cfg("REMOTE_PIN")})


@app.get("/manifest.webmanifest")
async def manifest():
    return JSONResponse({
        "name": cfg("ASSISTANT_NAME"), "short_name": cfg("ASSISTANT_NAME"), "start_url": "/", "display": "standalone",
        "background_color": "#02030a", "theme_color": "#02030a", "orientation": "portrait",
        "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}]},
        media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker():
    # Minimaler Service Worker – nötig, damit Android "Zum Startbildschirm hinzufügen" als App anbietet
    return Response("self.addEventListener('install', e => self.skipWaiting());\n"
                    "self.addEventListener('activate', e => self.clients.claim());\n"
                    "self.addEventListener('fetch', () => {});\n", media_type="application/javascript")


def remote_startup(port):
    """Beim Start die Tailscale-Freigabe auf den aktuellen Port setzen (falls eingeschaltet)."""
    if cfg("REMOTE_ACCESS") == "1":
        ok, info, _ = remote.serve_on(port)
        print("Handy-Zugriff:", info if ok else f"nicht aktiv – {info}")


# --------------------------------------------------------------------------
# Handy-App: unterwegs denkt sie selbst (Claude direkt), im Heimnetz verbindet sie sich mit Nova am PC
# --------------------------------------------------------------------------
PHONE_APP_DIR = BASE / "mobile"
PHONE = {"server": None, "port": None, "conv": None, "events": [], "seq": 0, "cond": None, "pending": {},
         "job": None, "speaker": None, "last_seen": 0.0}


def phone_app_url():
    repo = (UPDATE_REPO or "").strip()
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return ""


def phone_token_ok(tok):
    want = cfg("PHONE_TOKEN")
    return bool(want) and bool(tok) and secrets.compare_digest(str(tok), want)


def _phone_cors(request, resp):
    origin = request.headers.get("origin")
    if origin:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Headers"] = "content-type, x-nova-token"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Private-Network"] = "true"      # Chrome: Zugriff ins Heimnetz
        resp.headers["Access-Control-Max-Age"] = "600"
    return resp


@app.middleware("http")
async def phone_guard(request: Request, call_next):
    """/phone/… nur mit Kopplungsschlüssel. Über den Heimnetz-Port gibt es ausschließlich /phone/…"""
    path = request.url.path
    srv_port = (request.scope.get("server") or (None, None))[1]
    on_lan_port = PHONE["port"] and srv_port == PHONE["port"]
    # Tablet-Version: nur über die eigenen Tablet-Zugänge (USB per "adb reverse", WLAN falls eingeschaltet)
    on_tablet_port = srv_port is not None and srv_port in (TABLET["port"], TABLET["wlan_port"])
    if path.startswith("/phone/tablet/") or path == "/phone/tablet":
        if not on_tablet_port:
            return JSONResponse({"error": "nur über den Tablet-Zugang"}, 404)
        if path.startswith("/phone/tablet/app"):
            return await call_next(request)             # die Seite selbst ist nicht geheim
        tok = request.headers.get("x-nova-token")
        if not tok and path.startswith("/phone/tablet/map/"):
            tok = request.query_params.get("t")              # Kartenbilder (<img>) können keinen Header schicken
        if not tablet_token_ok(tok):
            return JSONResponse({"error": "nicht gekoppelt"}, 401)
        TABLET["last_seen"] = time.time()
        return await call_next(request)
    if on_tablet_port:
        return JSONResponse({"error": "nicht gefunden"}, 404)
    if not path.startswith("/phone/"):
        if on_lan_port:
            return JSONResponse({"error": "nicht gefunden"}, 404)
        return await call_next(request)
    if request.method == "OPTIONS":
        return _phone_cors(request, Response(status_code=204))
    if path.startswith("/phone/app/") or path == "/phone/app":
        return await call_next(request)                 # die App-Dateien selbst sind nicht geheim
    if cfg("PHONE_LAN") != "1" or not phone_token_ok(request.headers.get("x-nova-token")):
        return _phone_cors(request, JSONResponse({"error": "nicht gekoppelt"}, 401))
    PHONE["last_seen"] = time.time()
    return _phone_cors(request, await call_next(request))


def phone_state():
    if PHONE["conv"] is None:
        PHONE["conv"] = Conversation()
        PHONE["cond"] = asyncio.Condition()
    return PHONE


async def phone_send(obj):
    st = phone_state()
    async with st["cond"]:
        st["seq"] += 1
        st["events"].append({"seq": st["seq"], **obj})
        del st["events"][:-300]
        st["cond"].notify_all()


async def phone_ask(title, detail, say=None):
    cid = uuid.uuid4().hex
    fut = asyncio.get_running_loop().create_future()
    PHONE["pending"][cid] = fut
    sp = PHONE.get("speaker")
    if say and sp:
        sp.say(say)
    await phone_send({"type": "confirm", "id": cid, "title": say or title, "detail": detail, "voice": bool(say)})
    try:
        return await asyncio.wait_for(fut, 120)
    except asyncio.TimeoutError:
        return False
    finally:
        PHONE["pending"].pop(cid, None)


def phone_stop():
    if PHONE.get("speaker"):
        PHONE["speaker"].cancel()
    for fut in PHONE["pending"].values():
        if not fut.done():
            fut.set_result(False)
    if PHONE["job"] and not PHONE["job"].done():
        PHONE["job"].cancel()


async def phone_job(text):
    st = phone_state()
    speaker = Speaker(phone_send)
    st["speaker"] = speaker
    try:
        await handle(text, st["conv"], phone_send, phone_ask, speaker)
    except asyncio.CancelledError:
        speaker.cancel()
        await phone_send({"type": "stopped"})
    except Exception as e:
        print("Handy-Fehler:", repr(e))
        speaker.cancel()
        await phone_send({"type": "error", "text": friendly_error(e)})
        await phone_send({"type": "done"})


@app.get("/phone/ping")
async def phone_ping():
    return JSONResponse({"ok": True, "name": cfg("ASSISTANT_NAME"), "version": VERSION, "brain": cfg("PROVIDER"),
                         "seq": phone_state()["seq"]})


@app.get("/phone/sync")
async def phone_sync():
    """Einstellungen für die Handy-App, damit sie unterwegs genauso klingt und denkt."""
    share = cfg("PHONE_SHARE_KEY") == "1"
    return JSONResponse({
        "name": cfg("ASSISTANT_NAME"), "anrede": anrede(), "personality": load_personality(), "city": cfg("SEARCH_CITY"),
        "memory": memory_prompt() or "", "fast": cfg("CLAUDE_MODEL_FAST"), "strong": cfg("CLAUDE_MODEL_STRONG"),
        "limit": cfg("CLAUDE_LIMIT_USD"), "price_fast": cfg("CLAUDE_PRICE_FAST"), "price_strong": cfg("CLAUDE_PRICE_STRONG"),
        "key": cfg("ANTHROPIC_API_KEY") if share else "",
        "gemini_key": cfg("GEMINI_API_KEY") if share else "", "provider": cfg("PROVIDER"), "gemini_model": cfg("GEMINI_MODEL"),
        "google": GOOGLE.connected(),
    })


@app.post("/phone/say")
async def phone_say(req: Request):
    data = await req.json()
    text = str(data.get("text", "")).strip()[:4000]
    if not text:
        return JSONResponse({"error": "leer"}, 400)
    st = phone_state()
    phone_stop()                                       # neue Frage ersetzt eine noch laufende
    start = st["seq"]
    st["job"] = asyncio.create_task(phone_job(text))
    return JSONResponse({"ok": True, "after": start})


@app.get("/phone/events")
async def phone_events(after: int = 0, wait: float = 20):
    st = phone_state()
    wait = max(0.0, min(float(wait), 25.0))

    def pick():
        return [e for e in st["events"] if e["seq"] > after]
    async with st["cond"]:
        if not pick() and wait:
            try:
                await asyncio.wait_for(st["cond"].wait_for(lambda: bool(pick())), wait)
            except asyncio.TimeoutError:
                pass
        evs = pick()
    return JSONResponse({"events": addr_obj(evs), "last": st["seq"]})


@app.post("/phone/sync2")
async def phone_sync2(req: Request):
    """Abgleich Gedächtnis/Termine/Protokoll mit der Handy-App (Heimnetz)."""
    d = await req.json()
    n = sync_merge(d.get("data") or {})
    out = sync_export(d.get("since") or 0)
    out["merged"] = n
    return JSONResponse(out)


@app.post("/phone/google")
async def phone_google(req: Request):
    """Handy nutzt Google über den PC (Heimnetz). Bestätigung fragt die App vorher selbst."""
    d = await req.json()
    if not GOOGLE.connected():
        return JSONResponse({"text": "Nova am PC ist nicht mit Google verbunden (⚙ → Google)."})
    try:
        text = await GOOGLE.run(str(d.get("action", "")), d.get("args") or {})
        if d.get("action") in GOOGLE_WRITES:
            sync_log(text, "handy")
    except Exception as e:
        text = f"Google: {e}"
    return JSONResponse({"text": text})


@app.post("/phone/confirm")
async def phone_confirm(req: Request):
    data = await req.json()
    fut = PHONE["pending"].get(data.get("id"))
    if fut and not fut.done():
        fut.set_result(bool(data.get("ok")))
    return JSONResponse({"ok": True})


@app.post("/phone/stop")
async def phone_stop_ep():
    phone_stop()
    return JSONResponse({"ok": True})


@app.post("/phone/reset")
async def phone_reset():
    phone_stop()
    st = phone_state()
    st["conv"] = Conversation()
    return JSONResponse({"ok": True})


@app.get("/phone/app")
async def phone_app_root():
    return RedirectResponse("/phone/app/", 307)


@app.get("/phone/app/{name:path}")
async def phone_app_file(name: str):
    """Die Handy-App direkt vom PC (Ausweichweg, falls der Browser den Zugriff ins Heimnetz blockiert)."""
    name = name or "index.html"
    if name == "personality.txt":                       # Standard-Persönlichkeit liegt eine Ebene höher
        return FileResponse(BASE / "personality_default.txt", media_type="text/plain; charset=utf-8")
    p = (PHONE_APP_DIR / name).resolve()
    if PHONE_APP_DIR.resolve() not in p.parents or not p.is_file():
        return JSONResponse({"error": "nicht gefunden"}, 404)
    return FileResponse(p, headers={"Cache-Control": "no-cache"})


# ---- Tablet-Version (eigenes Nova-Terminal mit Train-Sim-World-Fahrpult) ----
# Eigenes Gespräch und eigene Ereignisse, getrennt von Handy-App und Desktop.
# Per USB-Kabel: Nova lauscht auf 127.0.0.1:TABLET_PORT, und "adb reverse" reicht diesen Port übers Kabel
# ans Tablet durch (dort ebenfalls http://127.0.0.1:TABLET_PORT).
# Per WLAN nur, wenn eingeschaltet (TABLET_WLAN=1): eigener Zugang auf TABLET_WLAN_PORT (0.0.0.0), dort gibt
# es ausschließlich /phone/tablet/… und nur mit Kopplungsschlüssel. Ändert sich die IP des PCs, findet die
# App Nova über eine Suche im WLAN wieder (UDP-Rundruf auf TABLET_WLAN_PORT, Antwort ohne Schlüssel).
import tsw as tsw_mod
TABLET_APP_DIR = BASE / "tablet" / "web"
TABLET = {"conv": None, "events": [], "seq": 0, "cond": None, "job": None, "speaker": None,
          "server": None, "port": None, "task": None, "usb": None,
          "wlan_server": None, "wlan_port": None, "wlan_task": None, "wlan_udp": None, "wlan_error": "", "devices": [], "usb_error": "", "last_seen": 0}
TSW = tsw_mod.TSW(DATA_DIR / "tsw_paths.json")
import ets2 as ets2_mod
TRUCK = ets2_mod.Truck()                                     # Euro Truck Simulator 2 / American Truck Simulator


def live_summary():
    """Live-Daten des gerade laufenden Spiels für Nova (Zug oder Lkw) – leer, wenn nichts läuft."""
    if TABLET["server"] is not None and time.time() - TABLET["last_seen"] < 30:
        TRUCK.poll()
    return TSW.summary() or TRUCK.summary()


def tablet_token_ok(tok):
    want = cfg("TABLET_TOKEN")
    return bool(want) and bool(tok) and secrets.compare_digest(str(tok), want)


def adb_path():
    """adb aus %APPDATA%\\Nova\\platform-tools (legt tablet/nova_tablet.py an) oder aus dem PATH."""
    exe = "adb.exe" if os.name == "nt" else "adb"
    for p in (DATA_DIR / "platform-tools" / exe, BASE / "tablet" / "platform-tools" / exe, shutil.which("adb")):
        if p and Path(p).is_file():
            return str(p)
    return ""


async def _adb(*args):
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}      # kein Konsolenfenster
    proc = await asyncio.create_subprocess_exec(adb_path(), *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT, **kw)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 10)
    except asyncio.TimeoutError:
        proc.kill()
        return 1, "adb antwortet nicht"
    return proc.returncode, out.decode(errors="replace")


async def tablet_usb_loop():
    """Hält die Kabelverbindung: für jedes angesteckte Tablet den Nova-Port per "adb reverse" durchreichen.
    Läuft auch nach Abziehen/Anstecken oder einem Neustart des Tablets einfach weiter."""
    done = {}
    while True:
        try:
            if not adb_path():
                TABLET["usb_error"] = "adb fehlt (python tablet/nova_tablet.py einrichten lädt es)"
                await asyncio.sleep(15)
                continue
            _, out = await _adb("devices")
            devs = [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("\tdevice")]
            TABLET["devices"] = devs
            TABLET["usb_error"] = "" if devs else "kein Tablet per USB angesteckt (USB-Debugging an?)"
            port = TABLET["port"]
            for d in devs:
                code, out = await _adb("-s", d, "reverse", "--list")
                if f"tcp:{port}" not in out:
                    code, out = await _adb("-s", d, "reverse", f"tcp:{port}", f"tcp:{port}")
                    if code:
                        TABLET["usb_error"] = f"adb reverse geht nicht ({out.strip()[:120]}) – braucht Android 5 oder neuer"
                    elif done.get(d) != port:
                        print(f"Tablet {d}: per USB verbunden (Port {port})")
                done[d] = port
            await asyncio.sleep(4)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            TABLET["usb_error"] = f"USB: {e}"
            await asyncio.sleep(8)


async def tablet_usb_start():
    """Eigenen Zugang nur auf 127.0.0.1 öffnen (in derselben Ereignisschleife) und die USB-Wache starten."""
    if TABLET["server"] is None:
        import contextlib
        import uvicorn
        port = int(cfg("TABLET_PORT") or 8771)
        if not port_free(port, "127.0.0.1"):
            return False, f"Port {port} ist belegt."
        ucfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None,
                              http="h11" if FROZEN else "auto", ws="none", lifespan="off")
        srv = uvicorn.Server(ucfg)
        srv.capture_signals = contextlib.nullcontext
        TABLET["server"], TABLET["port"] = srv, port
        TABLET["task"] = asyncio.create_task(srv.serve())
    if TABLET["usb"] is None or TABLET["usb"].done():
        TABLET["usb"] = asyncio.create_task(tablet_usb_loop())
    return True, ""


async def tablet_wlan_start():
    """Zweiten Tablet-Zugang fürs WLAN öffnen (0.0.0.0, nur /phone/tablet/… mit Schlüssel)."""
    if TABLET["wlan_server"] is not None:
        return True, ""
    import contextlib
    import uvicorn
    port = int(cfg("TABLET_WLAN_PORT") or 8772)
    if not port_free(port, "0.0.0.0"):
        TABLET["wlan_error"] = f"Port {port} ist belegt."
        return False, TABLET["wlan_error"]
    ucfg = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", log_config=None,
                          http="h11" if FROZEN else "auto", ws="none", lifespan="off")
    srv = uvicorn.Server(ucfg)
    srv.capture_signals = contextlib.nullcontext
    TABLET["wlan_server"], TABLET["wlan_port"], TABLET["wlan_error"] = srv, port, ""
    TABLET["wlan_task"] = asyncio.create_task(srv.serve())
    try:                                                 # Suche der App im WLAN beantworten
        TABLET["wlan_udp"], _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: _TabletFinder(port), local_addr=("0.0.0.0", port))
    except OSError as e:
        print("Tablet (WLAN-Suche):", e)
    print(f"Tablet: per WLAN erreichbar unter http://{remote.lan_ip()}:{port}")
    return True, ""


class _TabletFinder(asyncio.DatagramProtocol):
    """Antwortet auf "NOVA_TABLET?" mit dem Port – verrät keinen Schlüssel, nur dass hier Nova läuft."""
    def __init__(self, port):
        self.port, self.tr = port, None

    def connection_made(self, tr):
        self.tr = tr

    def datagram_received(self, data, addr):
        if data.strip() == b"NOVA_TABLET?" and self.tr is not None:
            self.tr.sendto(f"NOVA_TABLET {self.port}".encode(), addr)


async def tablet_wlan_stop():
    srv, task = TABLET["wlan_server"], TABLET["wlan_task"]
    TABLET["wlan_server"] = TABLET["wlan_port"] = TABLET["wlan_task"] = None
    udp, TABLET["wlan_udp"] = TABLET.get("wlan_udp"), None
    if udp is not None:
        udp.close()
    if srv is not None:
        srv.should_exit = True
        if task:
            import contextlib
            with contextlib.suppress(Exception):
                await asyncio.wait_for(task, 5)


async def tablet_startup():
    if cfg("TABLET_USB") == "1":
        ok, err = await tablet_usb_start()
        if not ok:
            print("Tablet (USB):", err)
    if cfg("TABLET_WLAN") == "1":
        ok, err = await tablet_wlan_start()
        if not ok:
            print("Tablet (WLAN):", err)


def tablet_info(net=False):
    port = TABLET["port"] or int(cfg("TABLET_PORT") or 8771)
    tok = cfg("TABLET_TOKEN")
    frag = f"#t={tok}" if tok else ""
    urls = [f"http://127.0.0.1:{port}/phone/tablet/app/{frag}"]          # Reihenfolge = Vorrang in der App
    wlan = {"enabled": cfg("TABLET_WLAN") == "1", "running": TABLET["wlan_server"] is not None,
            "port": TABLET["wlan_port"] or int(cfg("TABLET_WLAN_PORT") or 8772), "error": TABLET["wlan_error"],
            "lan_ip": ""}
    if net and wlan["running"]:
        wlan["lan_ip"] = remote.lan_ip()
        if wlan["lan_ip"]:
            urls.append(f"http://{wlan['lan_ip']}:{wlan['port']}/phone/tablet/app/{frag}")
    return {"enabled": cfg("TABLET_USB") == "1", "running": TABLET["server"] is not None, "port": port,
            "url": urls[0], "urls": urls, "wlan": wlan,
            "devices": TABLET["devices"], "usb_error": TABLET["usb_error"], "adb": adb_path(),
            "last_seen": int(TABLET["last_seen"]) if TABLET["last_seen"] else 0, "tsw": TSW.state}


@app.get("/tablet/status")
async def tablet_status(request: Request):
    if request_is_remote(request):
        return JSONResponse({"error": "nur am PC"}, 403)
    return JSONResponse(tablet_info(net=True))


@app.post("/tablet/enable")
async def tablet_enable(request: Request):
    """Vom Einrichtungs-Werkzeug am PC aufgerufen: USB-Zugang einschalten (bleibt nach Neustarts an)."""
    if request_is_remote(request):
        return JSONResponse({"error": "nur am PC"}, 403)
    try:
        data = await request.json()
    except Exception:
        data = {}
    vals = {"TABLET_USB": "1"}
    if "wlan" in data:                                   # WLAN ein/aus nur auf ausdrücklichen Wunsch
        vals["TABLET_WLAN"] = "1" if data.get("wlan") else "0"
    if not cfg("TABLET_TOKEN") or data.get("new_token"):
        vals["TABLET_TOKEN"] = remote.new_token()
    save_settings(vals)
    ok, err = await tablet_usb_start()
    if cfg("TABLET_WLAN") == "1":
        wok, werr = await tablet_wlan_start()
        if not wok:
            print("Tablet (WLAN):", werr)
    else:
        await tablet_wlan_stop()
    info = tablet_info(net=True)
    if not ok:
        info["error"] = err
    return JSONResponse(info)


def tablet_state():
    if TABLET["conv"] is None:
        TABLET["conv"] = Conversation()
        TABLET["cond"] = asyncio.Condition()
    return TABLET


async def tablet_send(obj):
    st = tablet_state()
    async with st["cond"]:
        st["seq"] += 1
        st["events"].append({"seq": st["seq"], **obj})
        del st["events"][:-300]
        st["cond"].notify_all()


async def tablet_ask(title, detail, say=None):
    # Rückfragen (z. B. "Datei löschen?") bestätigt das Tablet nicht – lieber am PC oder Handy.
    await tablet_send({"type": "tool", "text": f"Bitte am PC bestätigen: {title}"})
    return False


def tablet_stop():
    if TABLET.get("speaker"):
        TABLET["speaker"].cancel()
    if TABLET["job"] and not TABLET["job"].done():
        TABLET["job"].cancel()


async def tablet_job(text):
    st = tablet_state()
    speaker = Speaker(tablet_send)
    st["speaker"] = speaker
    try:
        if await tablet_train_command(text, speaker):    # "Fahrschalter auf 50 Prozent" – sofort, ohne KI
            return
        live = live_summary()                            # fährt gerade ein Zug/Lkw? Dann weiß Nova Bescheid
        if live:
            text = f"{text}\n\n[{live}]"
        await handle(text, st["conv"], tablet_send, tablet_ask, speaker)
    except asyncio.CancelledError:
        speaker.cancel()
        await tablet_send({"type": "stopped"})
    except Exception as e:
        print("Tablet-Fehler:", repr(e))
        speaker.cancel()
        await tablet_send({"type": "error", "text": friendly_error(e)})
        await tablet_send({"type": "done"})


@app.get("/phone/tablet/ping")
async def tablet_ping():
    return JSONResponse({"ok": True, "name": cfg("ASSISTANT_NAME"), "version": VERSION, "seq": tablet_state()["seq"]})


@app.post("/phone/tablet/say")
async def tablet_say(req: Request):
    data = await req.json()
    text = str(data.get("text", "")).strip()[:4000]
    if not text:
        return JSONResponse({"error": "leer"}, 400)
    st = tablet_state()
    tablet_stop()
    start = st["seq"]
    st["job"] = asyncio.create_task(tablet_job(text))
    return JSONResponse({"ok": True, "after": start})


@app.get("/phone/tablet/events")
async def tablet_events(after: int = 0, wait: float = 20):
    st = tablet_state()
    wait = max(0.0, min(float(wait), 25.0))

    def pick():
        return [e for e in st["events"] if e["seq"] > after]
    async with st["cond"]:
        if not pick() and wait:
            try:
                await asyncio.wait_for(st["cond"].wait_for(lambda: bool(pick())), wait)
            except asyncio.TimeoutError:
                pass
        evs = pick()
    return JSONResponse({"events": addr_obj(evs), "last": st["seq"]})


@app.post("/phone/tablet/stop")
async def tablet_stop_ep():
    tablet_stop()
    return JSONResponse({"ok": True})


@app.get("/phone/tablet/tsw")
async def tablet_tsw():
    """Live-Fahrdaten für das Fahrpult (das Tablet fragt ca. 4x pro Sekunde)."""
    TSW.touch()
    coach_start()
    return JSONResponse({**TSW.state, "coach": coach_info()})


@app.get("/phone/tablet/tsw/scan")
async def tablet_tsw_scan(path: str = ""):
    """Zum Einrichten: was bietet das Spiel an (Pfadliste) und was kam zuletzt roh zurück."""
    TSW.touch()
    out = {"state": TSW.state, "raw": TSW.raw, "paths": TSW.paths,
           "key_file": str(TSW.key_path or ""), "list": None}
    try:
        if TSW.client and TSW.key:
            out["list"] = await TSW.list(path)
    except Exception as e:
        out["list"] = f"Fehler: {e}"
    return JSONResponse(out)


# ---- Führerstand per Sprache und Touch (nur Tablet) ----
_NUM_WORDS = {"null": 0, "zehn": 10, "zwanzig": 20, "dreißig": 30, "dreissig": 30, "vierzig": 40, "fünfzig": 50,
              "fuenfzig": 50, "sechzig": 60, "siebzig": 70, "achtzig": 80, "neunzig": 90, "hundert": 100,
              "voll": 100, "halb": 50, "ganz": 100, "viertel": 25}


def _percent(t):
    m = re.search(r"(\d{1,3})\s*(?:%|prozent)?", t)
    if m:
        return min(100, int(m.group(1)))
    for w, v in _NUM_WORDS.items():
        if re.search(rf"\b{w}\b", t):
            return v
    return None


def parse_train_command(text):
    """Einfache Führerstandsbefehle erkennen -> (art, wert, Antwort) oder None."""
    t = text.lower().strip().rstrip(".!?")
    if re.search(r"\b(not ?bremse|notbremsung|schnellbremsung|vollbremsung)\b", t):
        return "brake", 1.0, "Schnellbremsung!"
    if re.search(r"\bbremse\b.*\b(lösen|loesen|los|aus|lösen)\b|\bbremse lösen\b", t):
        return "brake", 0.0, "Bremse gelöst."
    if re.search(r"\b(richtung|wender|fahrtrichtung)\b|\b(vorwärts|vorwaerts|rückwärts|rueckwaerts)\b", t):
        if re.search(r"vorw", t):
            return "reverser", 1.0, "Richtung vorwärts."
        if re.search(r"rückw|rueckw|zurück", t):
            return "reverser", -1.0, "Richtung rückwärts."
        if "neutral" in t or "mitte" in t:
            return "reverser", 0.0, "Richtung neutral."
    m = re.search(r"\b(fahrschalter|leistung|gas|zugkraft|regler|fahrhebel|bremse|bremshebel)\b.*\bauf\b(.*)", t)
    if m:
        v = _percent(m.group(2))
        if v is None:
            return None
        if m.group(1).startswith("brems"):
            return "brake", v / 100, f"Bremse auf {v} Prozent."
        return "power", v / 100, f"Fahrschalter auf {v} Prozent."
    if re.search(r"\b(fahrschalter|leistung|gas)\b.*\b(weg|null|aus)\b", t):
        return "power", 0.0, "Fahrschalter auf null."
    return None


async def tablet_train_command(text, speaker):
    cmd = parse_train_command(text)
    if not cmd:
        return False
    kind, value, say = cmd
    try:
        if kind in ("power", "brake") and value > 0:        # nicht gleichzeitig ziehen und bremsen
            try:
                await TSW.set_control("brake" if kind == "power" else "power", 0.0)
            except Exception:
                pass
        await TSW.set_control(kind, value)
    except Exception as e:
        say = f"Das ging nicht: {e}"
    await tablet_send({"type": "reply", "text": say})
    speaker.say(say)
    await speaker.finish()
    return True


# ---- Brücke PC -> Tablet: du sprichst mit Nova am PC, das Tablet macht mit ----
# Ist ein Tablet per USB verbunden, landet das Gespräch vom PC-Mikrofon auch auf dem Tablet, Zugbefehle
# ("Bremse auf 30 Prozent") werden dort umgesetzt und Nova kennt beim Antworten die Live-Fahrdaten.
# Die Stimme bleibt am PC (dort sitzt du); das Tablet zeigt an.
def tablet_connected():
    return TABLET["server"] is not None and time.time() - TABLET["last_seen"] < 30


def tablet_mirror(send):
    """send() des PC-Fensters, das Antworten zusätzlich aufs Tablet spiegelt (ohne Ton)."""
    async def both(obj):
        await send(obj)
        t = obj.get("type") if isinstance(obj, dict) else None
        if t in ("reply", "tool", "error") and obj.get("text"):
            await tablet_send({"type": "pc_" + t, "text": obj["text"]})
    return both


async def tablet_from_pc(text, send, speaker):
    """Vom PC-Fenster vor jeder Anfrage aufgerufen. Gibt (erledigt, Text für die KI, send) zurück."""
    if not tablet_connected():
        return False, text, send
    await tablet_send({"type": "pc_user", "text": text})
    cmd = parse_train_command(text)
    if cmd and TSW.state.get("connected"):
        kind, value, say = cmd
        try:
            if kind in ("power", "brake") and value > 0:
                try:
                    await TSW.set_control("brake" if kind == "power" else "power", 0.0)
                except Exception:
                    pass
            await TSW.set_control(kind, value)
        except Exception as e:
            say = f"Das ging nicht: {e}"
        await send({"type": "reply", "text": say})
        await tablet_send({"type": "pc_reply", "text": say})
        speaker.say(say)
        await speaker.finish()
        return True, text, send
    live = live_summary()
    return False, (f"{text}\n\n[{live}]" if live else text), tablet_mirror(send)


@app.post("/phone/tablet/tsw/set")
async def tablet_tsw_set(req: Request):
    """Touch-Führerstand: {"control": "power"|"brake"|"reverser", "value": Zahl}."""
    d = await req.json()
    kind = str(d.get("control", ""))
    if kind not in ("power", "brake", "reverser"):
        return JSONResponse({"error": "unbekannt"}, 400)
    try:
        value = max(-1.0, min(1.0, float(d.get("value", 0))))
        node = await TSW.set_control(kind, value)
        return JSONResponse({"ok": True, "node": node})
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)})


# ---- Beifahrer: warnt vor Begrenzungen, merkt sich Fehler, bewertet die Fahrt ----
COACH = {"on": cfg("TABLET_COACH") != "0", "truck_on": cfg("TABLET_COACH_TRUCK") != "0", "task": None,
         "last_beep": 0.0, "score": 100.0, "over_s": 0.0, "harsh": 0,
         "announced": None, "last_over_say": 0.0, "last_speed": None, "last_ts": 0.0, "moving": False,
         "stopped_since": 0.0, "dist_km": 0.0}


def coach_info():
    return {"on": COACH["on"], "truck_on": COACH["truck_on"], "score": round(COACH["score"]), "over_s": round(COACH["over_s"]),
            "harsh": COACH["harsh"], "dist_km": round(COACH["dist_km"], 1)}


async def coach_say(text, game="train"):
    """Beifahrer spricht – immer über den PC. Das Tablet blendet den Satz nur ein (kein Ton am Tablet)."""
    await tablet_send({"type": "coach", "text": text, "game": game})
    clean = speech.clean_for_speech(text)
    try:
        data = await tts_bytes(clean)
    except Exception as e:
        print("Beifahrer-Stimme:", repr(e))
        data = None
    await pc_play(data, clean)


async def pc_play(data=None, text="", wav=False):
    """Ton am PC ausgeben: direkt aus Nova (Windows) oder über das offene Nova-Fenster."""
    out = await asyncio.to_thread(voice_out)
    if out and data:
        try:
            await asyncio.to_thread(out.play, data)
            return True
        except Exception as e:
            print("Beifahrer-Ton direkt:", repr(e))
    sent = False
    for send in list(CLIENT_SENDS.values()):
        try:
            if data:
                await send({"type": "audio", "data": base64.b64encode(data).decode()})
            elif text:
                await send({"type": "noaudio", "text": text})
            sent = True
        except Exception:
            pass
    return sent


def _beep_wav(freq=880, dur=0.25):
    import io as _io
    import math
    import struct
    import wave
    rate, n = 22050, int(22050 * dur)
    buf = _io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        fade = int(rate * 0.01)
        w.writeframes(b"".join(struct.pack("<h", int(9000 * min(1, i / fade, (n - i) / fade)
                                                      * math.sin(2 * math.pi * freq * i / rate))) for i in range(n)))
    return buf.getvalue()


async def pc_beep():
    """Warnton am PC (zu schnell), höchstens alle 2,5 Sekunden."""
    now = time.time()
    if now - COACH["last_beep"] < 2.5:
        return
    COACH["last_beep"] = now
    out = await asyncio.to_thread(voice_out)
    if out:
        try:
            await asyncio.to_thread(out.tone)
            return
        except Exception as e:
            print("Warnton:", repr(e))
    await pc_play(_beep_wav())


def coach_reset():
    COACH.update(score=100.0, over_s=0.0, harsh=0, announced=None, dist_km=0.0)


async def coach_loop():
    while True:
        await asyncio.sleep(0.5)
        if time.time() - TABLET["last_seen"] > 20:          # kein Tablet mehr da -> Pause
            COACH["last_speed"] = None
            continue
        try:
            await truck_coach_step()                         # Lkw (ETS2/ATS), falls das Spiel läuft
        except Exception as e:
            print("Lkw-Beifahrer:", repr(e))
        s = TSW.state
        now = time.time()
        if not s.get("driving") or s.get("speed") is None:
            COACH["last_speed"] = None
            continue
        v = s["speed"]
        lim, nxt, dist = s.get("limit"), s.get("next_limit"), s.get("next_limit_dist")
        dt = now - COACH["last_ts"] if COACH["last_speed"] is not None else 0
        if 0 < dt < 3:
            COACH["dist_km"] += v / 3.6 * dt / 1000
            decel = (COACH["last_speed"] - v) / 3.6 / dt
            if decel > 1.6 and v > 5:                        # ruppig gebremst (> 1,6 m/s²)
                COACH["harsh"] += 1
                COACH["score"] = max(0, COACH["score"] - 2)
            if lim and v > lim + 3:
                COACH["over_s"] += dt
                COACH["score"] = max(0, COACH["score"] - 0.5 * dt)
        COACH["last_speed"], COACH["last_ts"] = v, now
        if not COACH["on"]:
            continue
        if lim and v > lim + 2:
            await pc_beep()
        # Halt erkannt: kurze Rückmeldung zur Fahrt seit dem letzten Halt
        if v > 20:
            COACH["moving"] = True
            COACH["stopped_since"] = 0
        elif v < 0.5 and COACH["moving"]:
            COACH["stopped_since"] = COACH["stopped_since"] or now
            if now - COACH["stopped_since"] > 4:
                COACH["moving"] = False
                sc = round(COACH["score"])
                note = "sehr sauber" if sc >= 95 else "gut" if sc >= 80 else "geht so" if sc >= 60 else "da geht noch was"
                await coach_say(f"Halt. Bisher {sc} von 100 Punkten, {note}.")
        # Begrenzung voraus: rechtzeitig ansagen (Bremsweg bei ca. 0,5 m/s² plus Reserve)
        if nxt and dist and nxt < v - 5:
            need = ((v / 3.6) ** 2 - (nxt / 3.6) ** 2) / (2 * 0.5) + 150
            key = (round(nxt), round(lim or 0))
            if dist <= need and COACH["announced"] != key:
                COACH["announced"] = key
                where = f"{dist / 1000:.1f} Kilometern".replace(".", ",") if dist >= 1000 else f"{int(dist // 50 * 50)} Metern"
                await coach_say(f"In {where} {nxt:.0f}. Langsam bremsen.")
        # Zu schnell: höchstens alle 15 Sekunden erinnern
        if lim and v > lim + 3 and now - COACH["last_over_say"] > 15:
            COACH["last_over_say"] = now
            await coach_say(f"Zu schnell, erlaubt sind {lim:.0f}.")


def coach_start():
    if COACH["task"] is None or COACH["task"].done():
        COACH["task"] = asyncio.create_task(coach_loop())


# ---- Lkw (ETS2/ATS): Cockpit, Navi-Karte, Beifahrer ----
TRUCK_COACH = {"over_say": 0.0, "fuel_warned": False, "arrive_warned": "", "last_dst": ""}


def truck_map(ats):
    info = ets2_mod.map_info(DATA_DIR, ats)
    return {"ok": bool(info), **(info or {}), "game": "ats" if ats else "ets2"}


@app.get("/phone/tablet/truck")
async def tablet_truck():
    s = TRUCK.poll()
    coach_start()
    out = {**s, "coach": coach_info()}
    if s.get("connected"):
        out["map"] = truck_map(s.get("ats"))
        if s.get("job") and out["map"]["ok"]:                # Ziel-Markierung (Städteliste aus ts-map)
            dest = ets2_mod.find_city(DATA_DIR, s.get("ats"), s.get("dst_city"), s.get("dst_city_id"))
            if dest:
                out["map"]["dest"] = dest
            else:
                out["map"]["dest_missing"] = bool(s.get("dst_city"))
    return JSONResponse(out)


@app.get("/phone/tablet/map/{game}/{z}/{x}/{y}.png")
async def tablet_map_tile(game: str, z: int, x: int, y: int):
    if game not in ("ets2", "ats") or not (0 <= z <= 12):
        return JSONResponse({"error": "nicht gefunden"}, 404)
    base = Path(ets2_mod.map_dir(DATA_DIR, game == "ats"))
    for sub in ("Tiles", "tiles"):
        p = base / sub / str(z) / str(x) / f"{y}.png"
        if p.is_file():
            return FileResponse(p, media_type="image/png", headers={"Cache-Control": "max-age=86400"})
    return Response(status_code=404)


async def truck_coach_step():
    s = TRUCK.poll()
    if not s.get("connected") or s.get("paused") or not COACH["truck_on"]:
        return
    now = time.time()
    v, lim = s.get("speed") or 0, s.get("limit")
    ats = s.get("ats")
    unit, f = ("Meilen", 1 / 1.609344) if ats else ("", 1)
    if lim and v > lim + 6 and now - TRUCK_COACH["over_say"] > 20:
        TRUCK_COACH["over_say"] = now
        COACH["score"] = max(0, COACH["score"] - 1)
        await coach_say(f"Tempolimit {lim * f:.0f}{' ' + unit if unit else ''}.", "truck")
    if s.get("fuel_cap"):
        pct = 100 * s["fuel"] / s["fuel_cap"]
        if pct < 15 and not TRUCK_COACH["fuel_warned"]:
            TRUCK_COACH["fuel_warned"] = True
            await coach_say(f"Tank fast leer, noch etwa {s.get('fuel_range', 0) * f:.0f} {'Meilen' if ats else 'Kilometer'}.", "truck")
        elif pct > 25:
            TRUCK_COACH["fuel_warned"] = False
    dst = s.get("dst") or ""
    if dst != TRUCK_COACH["last_dst"]:
        TRUCK_COACH["last_dst"], TRUCK_COACH["arrive_warned"] = dst, ""
    rd = s.get("route_dist") or 0
    if s.get("job") and 0 < rd < 1500 and TRUCK_COACH["arrive_warned"] != dst:
        TRUCK_COACH["arrive_warned"] = dst
        await coach_say(f"Gleich am Ziel{': ' + dst if dst else ''}.", "truck")


@app.get("/phone/tablet/coach")
async def tablet_coach_get():
    return JSONResponse(coach_info())


@app.post("/phone/tablet/coach")
async def tablet_coach_set(req: Request):
    d = await req.json()
    if "on" in d:
        if d.get("game") == "truck":                         # eigener Schalter für den Lkw
            COACH["truck_on"] = bool(d["on"])
            save_settings({"TABLET_COACH_TRUCK": "1" if COACH["truck_on"] else "0"})
        else:
            COACH["on"] = bool(d["on"])
            save_settings({"TABLET_COACH": "1" if COACH["on"] else "0"})
    if d.get("reset"):
        coach_reset()
    return JSONResponse(coach_info())


@app.get("/phone/tablet/app")
async def tablet_app_root():
    return RedirectResponse("/phone/tablet/app/", 307)


@app.get("/phone/tablet/app/{name:path}")
async def tablet_app_file(name: str):
    name = name or "index.html"
    p = (TABLET_APP_DIR / name).resolve()
    if TABLET_APP_DIR.resolve() not in p.parents or not p.is_file():
        return JSONResponse({"error": "nicht gefunden"}, 404)
    return FileResponse(p, headers={"Cache-Control": "no-cache"})


async def phone_lan_start():
    """Zweiten Zugang im Heimnetz öffnen (0.0.0.0, nur /phone/…) – in derselben Ereignisschleife wie Nova."""
    if PHONE["server"] is not None:
        return True, ""
    import contextlib
    import uvicorn
    port = int(cfg("PHONE_LAN_PORT") or 8770)
    if not port_free(port, "0.0.0.0"):
        return False, f"Port {port} ist belegt."
    ucfg = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", log_config=None,
                          http="h11" if FROZEN else "auto", ws="none", lifespan="off")
    srv = uvicorn.Server(ucfg)
    srv.capture_signals = contextlib.nullcontext          # Strg+C gehört dem Hauptserver
    PHONE["server"], PHONE["port"] = srv, port
    PHONE["task"] = asyncio.create_task(srv.serve())
    print(f"Handy-App: im Heimnetz erreichbar unter http://{remote.lan_ip()}:{port}")
    return True, ""


# ---- Fernverbindung (Handy in einem anderen Netz) ----
import relay as relay_mod
RELAY = {"r": None, "task": None, "pending": {}}


class NullSpeaker:
    """Für die Fernverbindung: Antworten werden als Text geschickt, die Handy-Stimme liest vor."""
    said_anything = False

    def __init__(self, send):
        self.send = send
        self.spoken = []

    def feed(self, text):
        pass

    def say(self, text):
        pass

    def flush(self):
        pass

    def cancel(self):
        pass

    async def finish(self):
        await self.send({"type": "done"})


async def relay_message(obj):
    r, kind = RELAY["r"], obj.get("t")
    if not r:
        return
    if kind == "ping":
        await r.send({"t": "pong", "rid": obj.get("id"), "name": cfg("ASSISTANT_NAME"), "version": VERSION})
    elif kind == "sync":                         # Einstellungen fürs Handy (klein halten: max. 4 KB pro Nachricht)
        await r.send({"t": "sync", "rid": obj.get("id"), "name": cfg("ASSISTANT_NAME"), "city": cfg("SEARCH_CITY"),
                      "key": cfg("ANTHROPIC_API_KEY") if cfg("PHONE_SHARE_KEY") == "1" else "",
                      "gemini_key": cfg("GEMINI_API_KEY") if cfg("PHONE_SHARE_KEY") == "1" else "",
                      "provider": cfg("PROVIDER"), "gemini_model": cfg("GEMINI_MODEL"), "google": GOOGLE.connected(),
                      "fast": cfg("CLAUDE_MODEL_FAST"), "strong": cfg("CLAUDE_MODEL_STRONG"), "limit": cfg("CLAUDE_LIMIT_USD"),
                      "memory": (memory_prompt() or "")[:1200]})
    elif kind == "tts":                          # Handy unterwegs möchte die PC-Stimme
        text = speech.clean_for_speech(str(obj.get("text", "")))[:2500]
        try:
            data = await tts_bytes(text) if re.search(r"\w", text) else b""
            await r.send_file({"t": "tts_audio", "rid": obj.get("id")}, data)
        except Exception as e:
            print("Fernverbindung – Stimme:", repr(e))
            await r.send({"t": "tts_audio", "rid": obj.get("id"), "error": str(e)[:200]})
    elif kind == "call_test":                    # Testanruf, vom Handy aus angefordert
        delay = max(0, min(60, int(obj.get("delay") or 0)))
        mode = obj.get("mode") if obj.get("mode") in ("auto", "app", "phone") else "auto"

        async def later():
            await asyncio.sleep(delay)
            await call_user("Das ist Ihr Testanruf, Sir. Wenn Sie mich hören, funktioniert alles.", "Test", mode)
        asyncio.create_task(later())
    elif kind == "sync2":                        # Abgleich über die Fernverbindung (Antwort als verschlüsselte Datei)
        sync_merge(obj.get("data") or {})
        if obj.get("last", True):
            blob = json.dumps(sync_export(obj.get("since") or 0), ensure_ascii=False).encode()
            await r.send_file({"t": "sync2_data", "rid": obj.get("rid") or obj.get("id")}, blob)
    elif kind == "google":                       # Handy nutzt Google über den PC (Bestätigung fragt die App selbst)
        action = str(obj.get("action", ""))
        if not GOOGLE.connected():
            text = "Nova am PC ist nicht mit Google verbunden (⚙ → Google)."
        else:
            try:
                text = await GOOGLE.run(action, obj.get("args") or {})
                if action in GOOGLE_WRITES:
                    sync_log(text, "handy")
            except Exception as e:
                text = f"Google: {e}"
        if len(text.encode()) > 2500:
            await r.send_file({"t": "google_result", "rid": obj.get("id"), "file": True}, text.encode())
        else:
            await r.send({"t": "google_result", "rid": obj.get("id"), "text": text})
    elif kind == "phone_result":                 # Ergebnis eines Handy-Befehls
        fut = PHONE_CMDS.get(obj.get("rid"))
        if fut and not fut.done():
            fut.set_result(obj)
    elif kind == "call_answer":                  # Handy: Anruf angenommen / abgelehnt
        fut = CALLS["pending"].get(obj.get("rid"))
        if fut and not fut.done():
            fut.set_result(bool(obj.get("answered")))
    elif kind == "confirm_reply":
        fut = RELAY["pending"].get(obj.get("cid"))
        if fut and not fut.done():
            fut.set_result(bool(obj.get("ok")))
    elif kind == "ask":
        await r.send({"t": "ack", "rid": obj.get("id")})
        await relay_ask(obj)


async def relay_ask(obj):
    r, rid = RELAY["r"], obj.get("id")
    text = str(obj.get("text", "")).strip()[:4000]
    out = {"reply": "", "tools": [], "error": ""}
    PHONE["last_seen"] = time.time()

    async def send(ev):
        k = ev.get("type")
        if k == "reply":
            out["reply"] = ev.get("text", "")
        elif k == "tool" and ev.get("text"):
            out["tools"].append(ev["text"])
        elif k == "error":
            out["error"] = ev.get("text", "")

    async def ask(title, detail, say=None):
        cid = secrets.token_hex(6)
        fut = asyncio.get_running_loop().create_future()
        RELAY["pending"][cid] = fut
        await r.send({"t": "confirm", "rid": rid, "cid": cid, "title": say or title, "detail": str(detail or "")[:500]})
        try:
            return await asyncio.wait_for(fut, 120)
        except asyncio.TimeoutError:
            return False
        finally:
            RELAY["pending"].pop(cid, None)

    if not text:
        return
    print(f"{datetime.now():%H:%M:%S} Handy (Fernverbindung): {text[:80]}")
    try:
        await handle(text, phone_state()["conv"], send, ask, NullSpeaker(send))
    except Exception as e:
        out["error"] = friendly_error(e)
    await r.send({"t": "answer", "rid": rid, "text": out["reply"][:2200], "tools": [t[:120] for t in out["tools"][-3:]],
                  "error": out["error"][:300]})


def relay_start():
    """Fernverbindung starten (muss in Novas Ereignisschleife laufen)."""
    relay_stop()
    if not (cfg("RELAY_ID") and cfg("RELAY_KEY")):
        return False
    try:
        r = relay_mod.Relay(cfg("RELAY_URL"), cfg("RELAY_ID"), cfg("RELAY_KEY"), relay_message)
        r.filter = addr_obj                            # gewählte Anrede auch in Nachrichten ans Handy
    except Exception as e:
        print("Fernverbindung nicht möglich:", repr(e))
        return False
    RELAY["r"] = r
    RELAY["task"] = asyncio.create_task(r.run())
    return True


def relay_stop():
    r, t = RELAY["r"], RELAY["task"]
    RELAY["r"] = RELAY["task"] = None
    if r:
        r.stop()
    if t:
        t.cancel()


def phone_lan_stop():
    srv = PHONE["server"]
    PHONE["server"], PHONE["port"] = None, None
    if srv:
        srv.should_exit = True


def phone_pair_info():
    ip, port = remote.lan_ip(), int(cfg("PHONE_LAN_PORT") or 8770)
    base = f"http://{ip}:{port}" if ip else ""
    pair = {"u": base, "t": cfg("PHONE_TOKEN"), "n": cfg("ASSISTANT_NAME")}
    if cfg("RELAY") == "1" and cfg("RELAY_ID"):
        pair.update(r=cfg("RELAY_ID"), k=cfg("RELAY_KEY"), s=cfg("RELAY_URL"))
    payload = base64.urlsafe_b64encode(json.dumps(pair, separators=(",", ":")).encode()).decode().rstrip("=")
    app_url = phone_app_url()
    return {"enabled": cfg("PHONE_LAN") == "1", "running": PHONE["server"] is not None, "ip": ip, "port": port,
            "lan_url": base, "app_url": app_url, "pair_url": (app_url + "#pair=" + payload) if app_url else "",
            "local_url": (base + "/phone/app/#pair=" + payload) if base else "",
            "apk_url": f"https://github.com/{UPDATE_REPO}/releases/latest/download/Nova.apk" if "/" in (UPDATE_REPO or "") else "",
            "share_key": cfg("PHONE_SHARE_KEY") == "1", "relay": cfg("RELAY") == "1",
            "relay_status": RELAY["r"].status if RELAY["r"] else "aus", "relay_url": cfg("RELAY_URL"),
            "last_seen": int(PHONE["last_seen"]) if PHONE["last_seen"] else 0}


@app.post("/tts/test")
async def tts_test(req: Request):
    """Probehören: kurzer Satz mit der gerade gewählten Stimme (MP3 als base64)."""
    d = await req.json()
    keep = {k: os.environ.get(k) for k in ("TTS_ENGINE", "TTS_VOICE", "GEMINI_TTS_VOICE", "ELEVEN_VOICE")}
    for k, f in (("TTS_ENGINE", "engine"), ("TTS_VOICE", "voice"), ("GEMINI_TTS_VOICE", "gemini_voice"), ("ELEVEN_VOICE", "eleven_voice")):
        if d.get(f):
            os.environ[k] = str(d[f])
    TTS_STATE["pause_until"].clear()
    new_key = str(d.get("gemini_key") or "").strip()
    if new_key:
        keep["GEMINI_API_KEY"] = os.environ.get("GEMINI_API_KEY")
        os.environ["GEMINI_API_KEY"] = new_key
    try:
        data = await tts_bytes(d.get("text") or "Guten Abend, Sir. Ich habe mir erlaubt, Ihren Tee bereits aufzusetzen. "
                                               "Darf es sonst noch etwas sein?")
        err = TTS_STATE["last_error"]
    finally:
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return JSONResponse({"audio": base64.b64encode(data).decode(), "fallback": bool(err), "error": tts_error_text(err),
                         "detail": err})


# ---------- Stimme direkt aus Nova.exe (Windows) ----------
VOICE = {"out": None, "failed": False}


def voice_out():
    if VOICE["failed"] or cfg("VOICE_NATIVE") == "0" or not IS_WIN:
        return None
    if not VOICE["out"]:
        import voice_out as vo
        ico = BASE / "nova.ico"
        VOICE["out"] = vo.VoiceOut(volume=voice_volume() / 100, icon=str(ico) if ico.exists() else None,
                                   name=cfg("ASSISTANT_NAME") or "Nova")
        if not VOICE["out"].start():
            VOICE["failed"], VOICE["out"] = True, None
    return VOICE["out"]


def voice_volume():
    try:
        return max(0, min(100, int(float(cfg("VOICE_VOLUME") or 100))))
    except ValueError:
        return 100


def _local(req):
    return not remote.is_remote(req.headers.get("host"), req.headers, req.client.host if req.client else None)


@app.get("/voice/info")
async def voice_info(req: Request):
    native = _local(req) and await asyncio.to_thread(voice_out) is not None
    return JSONResponse({"native": native, "volume": voice_volume()})


@app.post("/voice/play")
async def voice_play(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur lokal"}, 403)
    out = voice_out()
    if not out:
        return JSONResponse({"error": "nicht verfügbar"}, 503)
    try:
        data = base64.b64decode((await req.json()).get("data", ""))
        return JSONResponse(await asyncio.to_thread(out.play, data))
    except Exception as e:
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, 500)


@app.post("/voice/stop")
async def voice_stop(req: Request):
    if VOICE["out"] and _local(req):
        VOICE["out"].stop()
    return JSONResponse({"ok": True})


@app.post("/voice/volume")
async def voice_set_volume(req: Request):
    v = max(0, min(100, int(float((await req.json()).get("volume", 100)))))
    if VOICE["out"]:
        VOICE["out"].set_volume(v / 100)
    save_settings({"VOICE_VOLUME": str(v)})
    return JSONResponse({"volume": v})


@app.get("/ollama/models")
async def ollama_models():
    """Installierte Ollama-Modelle mit Größe und Fähigkeiten (für die Auswahl in ⚙)."""
    out = []
    try:
        async with httpx.AsyncClient(timeout=4) as h:
            tags = (await h.get(f"{OLLAMA_URL}/api/tags")).json().get("models", [])
        for m in tags:
            n = m.get("name", "")
            if n.startswith("nova-"):
                continue                       # Novas eigene Kontext-Varianten nicht anzeigen
            info = await ollama_info(n)
            out.append({"name": n.removesuffix(":latest"), "gb": round(m.get("size", 0) / 1e9, 1),
                        "caps": sorted(info["caps"]), "ctx": info["ctx"]})
        running = True
    except Exception:
        running = False
    return JSONResponse({"running": running, "models": sorted(out, key=lambda x: x["name"]), "current": cfg("OLLAMA_MODEL"),
                         "pull": OLLAMA_PULL})


@app.post("/ollama/pull")
async def ollama_pull(req: Request):
    """Modell im Hintergrund herunterladen (Fortschritt über /ollama/models)."""
    model = ((await req.json()).get("model") or "").strip()
    if not re.match(r"^[\w.\-/]+(:[\w.\-]+)?$", model):
        return JSONResponse({"error": "Ungültiger Modellname"}, status_code=400)
    if OLLAMA_PULL["state"] == "läuft":
        return JSONResponse({"error": f"Es lädt gerade {OLLAMA_PULL['model']}"}, status_code=409)

    async def run():
        OLLAMA_PULL.update(model=model, pct=0, state="läuft", error="")
        try:
            async with httpx.AsyncClient(timeout=None) as h:
                async with h.stream("POST", f"{OLLAMA_URL}/api/pull", json={"name": model}) as r:
                    async for line in r.aiter_lines():
                        if not line.strip():
                            continue
                        d = json.loads(line)
                        if d.get("error"):
                            raise RuntimeError(d["error"])
                        if d.get("total") and d.get("completed"):
                            OLLAMA_PULL["pct"] = int(d["completed"] * 100 / d["total"])
            OLLAMA_INFO.pop(model, None)
            await ollama_info(model)
            OLLAMA_PULL.update(state="fertig", pct=100)
        except Exception as e:
            msg = str(e)
            if "not exist" in msg or "not found" in msg:
                msg = f"„{model}“ gibt es bei Ollama nicht – bitte den genauen Namen von ollama.com/library übernehmen."
            OLLAMA_PULL.update(state="fehler", error=msg)
    asyncio.create_task(run())
    return JSONResponse({"ok": True})


@app.get("/adb/status")
async def adb_status(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    return JSONResponse(await asyncio.to_thread(adb_ctl.status))


@app.post("/adb/pair")
async def adb_pair(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    b = await req.json()
    try:
        ok, text = await asyncio.to_thread(adb_ctl.pair, b.get("addr", ""), b.get("code", ""))
    except Exception as e:
        ok, text = False, f"{type(e).__name__}: {e}"
    return JSONResponse({"ok": ok, "text": text, "status": await asyncio.to_thread(adb_ctl.status)})


@app.post("/adb/connect")
async def adb_connect(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    b = await req.json()
    try:
        await asyncio.to_thread(adb_ctl.ensure_adb)
        if not await asyncio.to_thread(adb_ctl.connect, b.get("addr") or None) and RELAY["r"]:
            await asyncio.wait_for(phone_command("adb_wlan", {"wert": "an"}), 20)    # App schaltet WLAN-Debugging an
            await asyncio.sleep(3)
    except Exception as e:
        return JSONResponse({"adb": bool(adb_ctl.adb_path()), "error": f"{type(e).__name__}: {e}"})
    return JSONResponse(await asyncio.to_thread(adb_ctl.status))


@app.post("/adb/grant")
async def adb_grant(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    try:
        ok, text = await asyncio.to_thread(adb_ctl.grant_rights)
    except Exception as e:
        ok, text = False, f"{type(e).__name__}: {e}"
    log_action("adb_rechte", {}, text[:200])
    return JSONResponse({"ok": ok, "text": text, "status": await asyncio.to_thread(adb_ctl.status)})


@app.get("/smarthome/status")
async def smarthome_status(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    return JSONResponse({"providers": SMART.status()})


@app.post("/smarthome/save")
async def smarthome_save(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    b = await req.json()
    try:
        text, ok = await asyncio.to_thread(SMART.configure, str(b.get("id", "")), b.get("values") or {}), True
    except Exception as e:
        text, ok = str(e) if isinstance(e, smarthome.SmartError) else f"{type(e).__name__}: {e}", False
    return JSONResponse({"ok": ok, "text": text, "providers": SMART.status()})


@app.post("/smarthome/action")
async def smarthome_action(req: Request):
    """suchen (Bridge/Shelly im Netz finden), koppeln (Hue-Knopf, IKEA-Knopf, Home-Connect-Anmeldung), testen."""
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    b = await req.json()
    try:
        r, ok = await asyncio.to_thread(SMART.action, str(b.get("id", "")), str(b.get("what", ""))), True
    except Exception as e:
        r, ok = {"text": str(e) if isinstance(e, smarthome.SmartError) else f"{type(e).__name__}: {e}"}, False
    if ok and r.get("open"):
        try:
            import webbrowser
            webbrowser.open(r["open"])
        except Exception:
            pass
    log_action("smarthome_" + str(b.get("what", "")), {"id": b.get("id")}, r.get("text", "")[:200])
    return JSONResponse({"ok": ok, **r, "providers": SMART.status()})


@app.post("/smarthome/disconnect")
async def smarthome_disconnect(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    b = await req.json()
    await asyncio.to_thread(SMART.disconnect, str(b.get("id", "")))
    return JSONResponse({"providers": SMART.status()})


@app.get("/smarthome/devices")
async def smarthome_devices(req: Request):
    if not _local(req):
        return JSONResponse({"error": "nur am PC"}, status_code=403)
    devs, errors = await asyncio.to_thread(SMART.devices, True)
    return JSONResponse({"devices": [{k: d[k] for k in ("id", "name", "typ", "raum", "an", "info", "erreichbar", "prov")} for d in devs],
                         "errors": errors})


@app.get("/google/status")
async def google_status():
    return JSONResponse({**GOOGLE.status(), "scriptUrl": cfg("GOOGLE_SCRIPT_URL"), "clientId": cfg("GOOGLE_CLIENT_ID"), "hasSecret": bool(cfg("GOOGLE_CLIENT_SECRET"))})


@app.post("/google/settings")
async def google_settings(req: Request):
    d = await req.json()
    vals = {}
    if d.get("clientId"):
        vals["GOOGLE_CLIENT_ID"] = str(d["clientId"]).strip()[:200]
    if d.get("secret"):
        vals["GOOGLE_CLIENT_SECRET"] = str(d["secret"]).strip()[:200]
    if "scriptUrl" in d:
        u = str(d["scriptUrl"] or "").strip()[:400]
        if u and not u.startswith("https://script.google.com/"):
            return JSONResponse({"error": "Die Adresse muss mit https://script.google.com/ beginnen (Web-App-URL, endet auf /exec)."}, 400)
        vals["GOOGLE_SCRIPT_URL"] = u
    if vals:
        save_settings(vals)
    return await google_status()


@app.post("/google/connect")
async def google_connect():
    """Anmeldung im Browser starten; Google leitet danach auf Nova (http://127.0.0.1:<port>/) zurück."""
    if not GOOGLE.configured():
        return JSONResponse({"error": "Zuerst Client-ID und Client-Secret eintragen."}, 400)
    url = GOOGLE.auth_url(f"http://127.0.0.1:{LIFE['port']}/")
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass
    return JSONResponse({"url": url})


@app.post("/google/disconnect")
async def google_disconnect():
    if cfg("GOOGLE_SCRIPT_URL"):
        save_settings({"GOOGLE_SCRIPT_URL": ""})
    await asyncio.to_thread(GOOGLE.disconnect)
    return await google_status()


def google_script_token():
    tok = cfg("GOOGLE_SCRIPT_TOKEN")
    if not tok:
        tok = secrets.token_urlsafe(24)
        save_settings({"GOOGLE_SCRIPT_TOKEN": tok})
    return tok


@app.get("/google/script")
async def google_script():
    """Das Apps-Script für die Google-Brücke – mit dem geheimen Schlüssel dieses PCs schon eingesetzt."""
    code = (BASE / "google_apps_script.gs").read_text(encoding="utf-8")
    return PlainTextResponse(code.replace("__NOVA_TOKEN__", google_script_token()))


@app.post("/google/test")
async def google_test():
    if not GOOGLE.connected():
        return JSONResponse({"ok": False, "text": "Noch nicht eingerichtet."})
    try:
        return JSONResponse({"ok": True, "text": await GOOGLE.run("kalender_termine", {"zeitraum": "heute"})})
    except Exception as e:
        return JSONResponse({"ok": False, "text": str(e)})


@app.get("/calls/status")
async def calls_status():
    return JSONResponse({"enabled": cfg("CALLS") == "1", "relay": bool(RELAY["r"]), "twilio": twilio_ready(),
                         "sid": cfg("TWILIO_SID"), "from": cfg("TWILIO_FROM"), "number": cfg("CALL_NUMBER"),
                         "hasToken": bool(cfg("TWILIO_TOKEN")), "voice": cfg("TWILIO_VOICE"),
                         "ring": cfg("CALL_RING_SECONDS"), "last": CALLS["last"]})


@app.post("/calls/settings")
async def calls_settings(req: Request):
    d = await req.json()
    vals = {}
    if "enabled" in d:
        vals["CALLS"] = "1" if d["enabled"] else "0"
    for key, field in (("TWILIO_SID", "sid"), ("TWILIO_FROM", "from"), ("CALL_NUMBER", "number"), ("TWILIO_VOICE", "voice")):
        if field in d:
            vals[key] = re.sub(r"[^\w+.:-]", "", str(d[field]))[:80]
    if d.get("token"):
        vals["TWILIO_TOKEN"] = str(d["token"]).strip()[:80]
    if "ring" in d:
        vals["CALL_RING_SECONDS"] = str(max(15, min(90, int(d["ring"] or 45))))
    save_settings(vals)
    return await calls_status()


@app.post("/calls/test")
async def calls_test(req: Request):
    d = await req.json()
    mode = d.get("mode", "auto") if d.get("mode") in ("auto", "app", "phone") else "auto"
    result = await call_user("Das ist ein Testanruf. Wenn Sie mich hören, funktioniert alles.", "Test", mode)
    return JSONResponse({"result": result})


@app.get("/handy/status")
async def handy_status():
    return JSONResponse(phone_pair_info())


@app.post("/handy/enable")
async def handy_enable(req: Request):
    data = {}
    try:
        data = await req.json()
    except Exception:
        pass
    vals = {"PHONE_LAN": "1"}
    if not cfg("PHONE_TOKEN") or data.get("new_token"):
        vals["PHONE_TOKEN"] = remote.new_token()
    if "share_key" in data:
        vals["PHONE_SHARE_KEY"] = "1" if data["share_key"] else "0"
    want_relay = bool(data.get("relay", cfg("RELAY") == "1" or not cfg("PHONE_TOKEN")))
    vals["RELAY"] = "1" if want_relay else "0"
    if want_relay and (not cfg("RELAY_ID") or data.get("new_token")):
        pr = relay_mod.new_pairing()
        vals.update(RELAY_ID=pr["id"], RELAY_KEY=pr["key"])
    save_settings(vals)
    if want_relay:
        if not RELAY["r"] or "RELAY_ID" in vals:
            relay_start()
    else:
        relay_stop()
    ok, err = await phone_lan_start()
    info = phone_pair_info()
    if not ok:
        info["error"] = err
    return JSONResponse(info)


@app.post("/handy/disable")
async def handy_disable():
    save_settings({"PHONE_LAN": "0", "PHONE_TOKEN": remote.new_token(), "RELAY": "0", "RELAY_ID": "", "RELAY_KEY": ""})
    phone_lan_stop()                                                        # alte Schlüssel werden ungültig
    relay_stop()
    return JSONResponse(phone_pair_info())


async def phone_startup():
    if cfg("PHONE_LAN") == "1" and cfg("PHONE_TOKEN"):
        ok, err = await phone_lan_start()
        if not ok:
            print("Handy-App (Heimnetz) nicht verfügbar:", err)
    if cfg("RELAY") == "1":
        relay_start()


@app.get("/")
async def index(request: Request):
    code, state = request.query_params.get("code"), request.query_params.get("state", "")
    if (code or request.query_params.get("error")) and GOOGLE.is_callback(state):     # Rückkehr von der Google-Anmeldung
        try:
            if not code:
                raise RuntimeError(request.query_params.get("error"))
            email = await GOOGLE.finish(code, state)
            msg = f"✓ Nova ist mit Google verbunden ({html_escape(email)}). Sie können dieses Fenster schließen."
        except Exception as e:
            msg = f"✗ Google-Anmeldung fehlgeschlagen: {html_escape(str(e))}"
        return HTMLResponse(LOGIN_PAGE.replace("{BODY}", f"<p>{msg}</p>"))
    return FileResponse(BASE / "static" / "index.html")


def public_config():
    p = cfg("PROVIDER") or "ollama"
    model = {"ollama": cfg("OLLAMA_MODEL"), "gemini": cfg("GEMINI_MODEL"),
             "claude": f"{cfg('CLAUDE_MODEL_FAST')} / {cfg('CLAUDE_MODEL_STRONG')}"}[p]
    return {
        "name": cfg("ASSISTANT_NAME"), "provider": p, "providerLabel": PROVIDERS.get(p, p), "model": model,
        "OLLAMA_MODEL": cfg("OLLAMA_MODEL"), "OLLAMA_VISION": cfg("OLLAMA_VISION") == "1",
        "GEMINI_MODEL": cfg("GEMINI_MODEL"), "CLAUDE_MODEL": cfg("CLAUDE_MODEL"),
        **{k: cfg(k) for k in CLAUDE_SETTING_KEYS}, "GREETING": greeting_setting(),
        "TTS_VOICE": cfg("TTS_VOICE"), "CONFIRM_COMMANDS": cfg("CONFIRM_COMMANDS") == "1",
        "TTS_ENGINE": cfg("TTS_ENGINE"), "GEMINI_TTS_VOICE": cfg("GEMINI_TTS_VOICE"), "ELEVEN_VOICE": cfg("ELEVEN_VOICE"),
        "ANREDE": anrede(), "TTS_STYLE": tts_style_clean(cfg("TTS_STYLE")), "hasElevenKey": bool(cfg("ELEVEN_API_KEY")), "ttsError": TTS_STATE["last_error"],
        "MIC_DEVICE": cfg("MIC_DEVICE"), "CAM_DEVICE": cfg("CAM_DEVICE"),
        "STT_ENGINE": cfg("STT_ENGINE"), "STT_MODEL": cfg("STT_MODEL"), "WINDOW_MODE": cfg("WINDOW_MODE"),
        "appWindow": bool(WINDOW["win"]), "hasSearchKey": bool(os.getenv("SEARCH_API_KEY")),
        "overlayAvailable": bool(OVERLAY["ov"]), "autostart": autostart_enabled(),
        "autostartPossible": bool(FROZEN and IS_WIN), "hotkeys": OVERLAY["ov"].hotkeys_ok if OVERLAY["ov"] else [],
        "personalityPath": str(personality_path()),
        "hasGeminiKey": bool(os.getenv("GEMINI_API_KEY")), "hasClaudeKey": bool(os.getenv("ANTHROPIC_API_KEY")),
        "ollamaInstalled": bool(ollama_installed()), "version": _bundled_text("version.txt", "dev"),
    }


@app.get("/ping")
async def ping():
    """Für einen zweiten Start: Läuft hier Nova, und ist schon ein Fenster offen?"""
    return JSONResponse({"nova": True, "clients": len(CLIENTS), "mode": "app" if WINDOW["win"] else "edge",
                         "opening": time.time() - LIFE["window_opened"] < 30})


@app.get("/memory")
async def memory_list():
    return JSONResponse({"enabled": cfg("MEMORY_ENABLED") == "1", "items": load_memory()})


@app.post("/memory/forget")
async def memory_forget(req: Request):
    fact = (await req.json()).get("fact", "")
    items = [m for m in load_memory() if m["fact"] != fact]
    save_memory(items)
    return JSONResponse({"items": items})


@app.post("/personality/open")
async def personality_open():
    load_personality()                       # legt die Datei an, falls sie fehlt
    try:
        t_open(str(personality_path()))
        return JSONResponse({"ok": True, "path": str(personality_path())})
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/reminders")
async def reminder_list():
    return JSONResponse(sorted(reminders(), key=lambda r: r["due"]))


@app.get("/sync/overview")
async def sync_overview():
    """Gemeinsame Termine + was zuletzt (PC/Handy) erledigt wurde – für die Einstellungen."""
    up = sorted((r for r in reminders() if r.get("due", 0) > time.time()), key=lambda r: r["due"])
    return JSONResponse({"reminders": [{"id": r.get("id"), "text": r["text"], "when": _when(r["due"]), "call": bool(r.get("call")),
                                        "origin": r.get("origin") or "pc"} for r in up],
                         "log": [{"text": e["text"], "origin": e["origin"], "when": datetime.fromtimestamp(e["ts"]).strftime("%d.%m. %H:%M")}
                                 for e in sync_data()["log"][-10:]][::-1]})


@app.post("/reminders/delete")
async def reminder_delete(req: Request):
    rid = (await req.json()).get("id")
    items = reminders()
    items[:] = [r for r in items if r.get("id") != rid]
    save_reminders()
    return await sync_overview()


@app.get("/usage")
async def usage():
    mu, lim = month_usage(), limit_state()
    return JSONResponse({**mu, "limit": lim["limit"], "pct": lim["pct"],
                         "labels": {m: model_label(m) for m in mu["by_model"]}})


@app.get("/config")
async def config():
    return JSONResponse(public_config())


@app.post("/settings")
async def settings(req: Request):
    data = await req.json()
    allowed = {"PROVIDER", "OLLAMA_MODEL", "GEMINI_MODEL", "CLAUDE_MODEL", "TTS_VOICE", "ASSISTANT_NAME", "ANREDE",
               "TTS_ENGINE", "GEMINI_TTS_VOICE", "ELEVEN_VOICE", "ELEVEN_API_KEY", "TTS_STYLE",
               "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "STT_ENGINE", "STT_MODEL", "WINDOW_MODE"} | set(CLAUDE_SETTING_KEYS)
    values = {k: str(v).strip() for k, v in data.items() if k in allowed and str(v).strip()}
    for k in CLEARABLE_KEYS:                         # leer = kein Limit / Standard
        if k in data:
            values[k] = str(data[k] or "").strip()
    for k in ("ALLOW_CONSOLE", "MEMORY_ENABLED", "BARGE_IN", "CONVO_MODE", "OVERLAY_AUTO", "HOTKEYS", "STARTUP_ANIMATION",
              "WAKE_WORD"):
        if k in data:
            values[k] = "1" if data[k] in (True, "1", 1, "true") else "0"
    if "SEARCH_API_KEY" in data and str(data["SEARCH_API_KEY"]).strip():
        values["SEARCH_API_KEY"] = str(data["SEARCH_API_KEY"]).strip()
    if values.get("SEARCH_PROVIDER", "auto") not in ("auto", "brave", "tavily", "duckduckgo") or \
            values.get("CLAUDE_SEARCH", "server") not in ("server", "own"):
        return JSONResponse({"error": "ungültige Sucheinstellung"}, status_code=400)
    if values.get("CLAUDE_ROUTING", "auto") not in ("auto", "fast", "strong"):
        return JSONResponse({"error": "ungültiges Routing"}, status_code=400)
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
    if values.get("NOISE_REDUCTION", "normal") not in ("off", "normal", "strong") or \
            values.get("MIC_GATE", "off") not in ("off", "medium", "strong"):
        return JSONResponse({"error": "ungültige Mikrofon-Einstellung"}, status_code=400)
    if values.get("TTS_ENGINE", "edge") not in TTS_ENGINES:
        return JSONResponse({"error": "unbekannter Stimmen-Dienst"}, status_code=400)
    if "TTS_ENGINE" in values or "GEMINI_TTS_VOICE" in values or "ELEVEN_VOICE" in values:
        TTS_STATE["pause_until"].clear()                 # neue Wahl -> gleich wieder versuchen
    if values.get("GRAPHICS", "normal") not in ("high", "normal", "eco"):
        return JSONResponse({"error": "ungültige Grafik-Einstellung"}, status_code=400)
    if values.get("OVERLAY_CORNER", "top_right") not in ("top_right", "top_left", "bottom_right", "bottom_left"):
        return JSONResponse({"error": "ungültige Ecke"}, status_code=400)
    if "AUTOSTART" in data:
        try:
            set_autostart(data["AUTOSTART"] in (True, "1", 1, "true"))
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=400)
    save_settings(values)
    _gemini_model_cache.clear()
    if OVERLAY["ov"]:
        OVERLAY["ov"].configure(size=cfg("OVERLAY_SIZE"), corner=cfg("OVERLAY_CORNER"))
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
OVERLAY = {"ov": None, "forced": False, "loop": None}


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command():
    return f'"{EXE_PATH}" --autostart'


def autostart_enabled():
    if not (IS_WIN and FROZEN):
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, "Nova")
        return str(EXE_PATH).lower() in str(val).lower()
    except OSError:
        return False


def set_autostart(on):
    """Trägt Nova in den Windows-Autostart ein (nur für den angemeldeten Benutzer, keine Admin-Rechte nötig)."""
    if not (IS_WIN and FROZEN):
        if on:
            raise RuntimeError("Autostart geht nur mit der Nova.exe unter Windows.")
        return
    import winreg
    # CreateKeyEx legt den Run-Schlüssel an, falls es ihn (frisches Windows) noch nicht gibt
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "Nova", 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, "Nova")
            except FileNotFoundError:
                pass
    log_action("autostart", {"an": bool(on)}, "ok")


def overlay_hotkey(action):
    """Läuft im Overlay-Thread, wenn ein globales Tastenkürzel gedrückt wurde."""
    import overlay
    if action == "toggle_window":
        main = overlay.own_main_window(cfg("ASSISTANT_NAME"))
        if not main:
            return
        if overlay.foreground_is_own() and not overlay.is_minimized(main):
            overlay.minimize(main)
        else:
            OVERLAY["forced"] = False
            overlay.bring_to_front(main)
    elif action == "listen" and OVERLAY["loop"]:
        for send in list(CLIENT_SENDS.values()):
            asyncio.run_coroutine_threadsafe(send({"type": "hotkey", "action": "listen"}), OVERLAY["loop"])


def overlay_watcher():
    """Blendet die Kugel ein, sobald Nova nicht mehr im Vordergrund ist (oder das Overlay erzwungen wurde)."""
    import overlay
    ov = OVERLAY["ov"]
    main = None
    while True:
        time.sleep(0.3)
        try:
            if not main or not overlay.own_main_window(cfg("ASSISTANT_NAME")):
                main = overlay.own_main_window(cfg("ASSISTANT_NAME"))
            if not main:
                ov.show(OVERLAY["forced"])
                continue
            if OVERLAY.get("start_as_overlay"):            # zuletzt im Overlay-Modus beendet -> so wieder starten
                OVERLAY["start_as_overlay"] = False
                OVERLAY["forced"], OVERLAY["forced_at"] = True, time.time()
                overlay.minimize(main)
                continue
            in_front = overlay.foreground_is_own() and not overlay.is_minimized(main)
            if OVERLAY["forced"] and in_front and time.time() - OVERLAY.get("forced_at", 0) > 1.5:
                OVERLAY["forced"] = False                     # Nova wieder vorne -> Overlay-Modus vorbei
                save_settings({"LAST_MODE": "window"})
            ov.show(OVERLAY["forced"] or (cfg("OVERLAY_AUTO") == "1" and not in_front))
        except Exception as e:
            print("Overlay-Wächter:", e)
            time.sleep(2)


GREETINGS = {
    "morgen": ["Guten Morgen, Sir. Gut geschlafen?", "Guten Morgen, Sir. Wie geht es Ihnen heute?",
               "Einen wunderschönen guten Morgen, Sir. Bereit für den Tag?", "Guten Morgen, Sir. Der Kaffee wartet sicher schon.",
               "Guten Morgen, Sir. Was steht heute an?"],
    "montag": ["Guten Morgen, Sir. Ein neuer Montag – wie fühlen Sie sich?",
               "Guten Morgen, Sir. Die Woche beginnt. Wie geht es Ihnen?"],
    "tag": ["Willkommen zurück, Sir. Wie läuft Ihr Tag bisher?", "Schön, Sie zu sehen, Sir. Wie geht es Ihnen?",
            "Guten Tag, Sir. Was darf ich für Sie tun?", "Willkommen zurück, Sir. Alles in Ordnung bei Ihnen?"],
    "abend": ["Willkommen zu Hause, Sir. Wie war Ihr Tag?", "Guten Abend, Sir. Wie geht es Ihnen?",
              "Willkommen zu Hause, Sir. Ein langer Tag gewesen?", "Guten Abend, Sir. Schön, dass Sie da sind. Wie war es heute?",
              "Willkommen zu Hause, Sir. Darf ich fragen, wie Ihr Tag war?"],
    "wochenende": ["Willkommen zu Hause, Sir. Genießen Sie das Wochenende?", "Guten Abend, Sir. Wie war Ihr Wochenende bisher?",
                   "Schön, Sie zu sehen, Sir. Etwas Schönes vor am Wochenende?"],
    "nacht": ["Noch so spät auf den Beinen, Sir? Wie geht es Ihnen?", "Guten Abend, Sir. Eine späte Schicht heute?",
              "Willkommen zurück, Sir. Eine lange Nacht vor sich?"],
}
OLD_DEFAULT_GREETING = "Willkommen zu Hause, Sir."


def greeting_setting():
    """Wie cfg(), aber ein bewusst leeres Feld bleibt leer (statt auf "auto" zurückzufallen)."""
    v = os.environ.get("GREETING")
    return DEFAULTS["GREETING"] if v is None else v


def choose_greeting():
    """Begrüßung für den Programmstart: passend zur Tageszeit (auto) oder eine der eigenen Varianten."""
    import random
    raw = greeting_setting().strip()
    if not raw:                                                       # bewusst leer = Nova bleibt still
        return ""
    if raw.lower() == "auto" or raw == OLD_DEFAULT_GREETING:       # alte Standardbegrüßung = auto
        now = datetime.now()
        h, wd = now.hour, now.weekday()
        if 5 <= h < 11:
            pool = GREETINGS["montag"] + GREETINGS["morgen"] if wd == 0 else GREETINGS["morgen"]
        elif 11 <= h < 17:
            pool = GREETINGS["tag"]
        elif 17 <= h < 23:
            pool = GREETINGS["abend"] + (GREETINGS["wochenende"] if wd >= 5 else [])
        else:
            pool = GREETINGS["nacht"]
    else:
        pool = [x.strip() for x in raw.split("|") if x.strip()]
    last_file = DATA_DIR / "greeting_last.txt"
    try:
        last = last_file.read_text(encoding="utf-8").strip()
    except Exception:
        last = ""
    choices = [g for g in pool if g != last] or pool                  # nicht zweimal hintereinander dasselbe
    text = random.choice(choices)
    try:
        last_file.write_text(text, encoding="utf-8")
    except OSError:
        pass
    return text


def play_intro_with_greeting(greeting=True):
    """Startanimation abspielen; beim Programmstart sagt Nova am Ende die Begrüßung ("Willkommen zu Hause, Sir.")."""
    ov = OVERLAY["ov"]
    if not ov or cfg("STARTUP_ANIMATION") != "1":
        return
    ov.greeting = choose_greeting() if greeting else ""
    ov.play_intro()
    if ov.greeting and OVERLAY["loop"]:
        asyncio.run_coroutine_threadsafe(greet(ov.greeting, ov.intro_t0), OVERLAY["loop"])


async def greet(text, t0):
    import overlay
    for _ in range(80):                       # beim Programmstart: warten, bis das Fenster verbunden ist
        if CLIENT_SENDS:
            break
        await asyncio.sleep(0.25)
    if not CLIENT_SENDS:
        return
    send = next(iter(CLIENT_SENDS.values()))
    try:
        data = await tts_bytes(speech.clean_for_speech(text))
    except Exception as e:
        print("Begrüßung ohne Stimme:", e)
        data = None
    wait = t0 + overlay.INTRO_SECONDS - 1.6 - time.time()  # passend zum Schriftzug am Ende der Animation
    if wait > 0:
        await asyncio.sleep(wait)
    # Nova weiß, was sie gefragt hat: Begrüßung kommt in den Gesprächsverlauf, die Antwort passt dann dazu
    conv = next(iter(CLIENT_CONVS.values()), None)
    if conv is not None:
        provider = cfg("PROVIDER") or "ollama"
        msgs = conv.for_provider(provider)
        if not msgs:
            msgs += [{"role": "user", "content": "[Nova wurde gerade gestartet und begrüßt den Nutzer]"},
                     {"role": "assistant", "content": text}]
    try:
        await send({"type": "reply", "text": text})
        if data:
            await send({"type": "audio", "data": base64.b64encode(data).decode()})
        else:
            await send({"type": "noaudio", "text": text})
        await send({"type": "done"})
        if text.rstrip().endswith("?"):
            await send({"type": "greeting_question"})        # Oberfläche hört danach ohne Codewort zu
    except Exception:
        pass
    if OVERLAY["ov"]:
        OVERLAY["ov"].update(caption=addr(text))


def start_overlay():
    """Startet Overlay + Tastenkürzel (nur im eigenen Programmfenster unter Windows)."""
    if not IS_WIN or OVERLAY["ov"]:
        return
    try:
        import overlay
        ov = overlay.Overlay(on_hotkey=overlay_hotkey, size=cfg("OVERLAY_SIZE"), corner=cfg("OVERLAY_CORNER"))
        ov.version = VERSION if VERSION != "dev" else ""
        ov.start(hotkeys=cfg("HOTKEYS") == "1")
        OVERLAY["ov"] = ov
        OVERLAY["start_as_overlay"] = cfg("LAST_MODE") == "overlay"
        play_intro_with_greeting()
        threading.Thread(target=overlay_watcher, daemon=True, name="nova-overlay-watch").start()
    except Exception as e:
        print("Overlay nicht verfügbar:", repr(e))


@app.post("/overlay")
async def overlay_mode(req: Request):
    """Overlay-Knopf: Nova wird zur kleinen Kugel über allen Programmen."""
    on = bool((await req.json()).get("on", True))
    if not OVERLAY["ov"]:
        return JSONResponse({"ok": False, "error": "Das Overlay gibt es nur im eigenen Programmfenster unter Windows."})
    OVERLAY["forced"], OVERLAY["forced_at"] = on, time.time()
    save_settings({"LAST_MODE": "overlay" if on else "window"})
    if on:
        play_intro_with_greeting(greeting=False)      # Begrüßung gibt's nur beim Programmstart
    if on:
        import overlay
        main = overlay.own_main_window(cfg("ASSISTANT_NAME"))
        if main:
            overlay.minimize(main)
    return JSONResponse({"ok": True, "hotkeys": OVERLAY["ov"].hotkeys_ok})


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
    if remote.is_remote(ws.headers.get("host"), ws.headers, ws.client.host if ws.client else None) and (
            cfg("REMOTE_ACCESS") != "1" or not SESSIONS.valid(ws.cookies.get(remote.Sessions.COOKIE))):
        await ws.close(code=4401)
        return
    await ws.accept()
    CLIENTS.add(ws)
    LIFE["seen_client"] = True
    conv, pending = Conversation(), {}
    CLIENT_CONVS[id(ws)] = conv
    queue: asyncio.Queue = asyncio.Queue()
    lock = asyncio.Lock()

    async def send(obj):
        async with lock:
            await ws.send_json(addr_obj(obj))
    CLIENT_SENDS[id(ws)] = send
    current = {"job": None, "speaker": None}

    async def ask(title, detail, say=None):
        """Rückfrage: Nova spricht die Frage, der Nutzer antwortet per Sprache ('ja'/'nein') oder Klick."""
        cid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        pending[cid] = fut
        sp = current.get("speaker")
        if say and sp:
            sp.say(say)
        await send({"type": "confirm", "id": cid, "title": say or title, "detail": detail, "voice": bool(say)})
        try:
            return await asyncio.wait_for(fut, 120)
        except asyncio.TimeoutError:
            return False
        finally:
            pending.pop(cid, None)

    async def worker():
        while True:
            item = await queue.get()
            if item is None:                       # "neues Gespräch" – erst nach laufender Anfrage leeren
                conv.msgs.clear()
                conv.summary, conv.next_role = "", None
                continue
            speaker = Speaker(send)
            current["speaker"] = speaker
            try:                                   # Tablet per USB dran? Dann macht es mit (sonst unverändert)
                done, item, tsend = await tablet_from_pc(item, send, speaker)
            except Exception as e:
                print("Tablet-Brücke:", repr(e))
                done, tsend = False, send
            if done:
                current["speaker"] = None
                continue
            job = asyncio.create_task(handle(item, conv, tsend, ask, speaker))
            current["job"] = job
            try:
                await job
            except asyncio.CancelledError:
                if not job.cancelled():            # der Worker selbst wurde beendet (Fenster zu)
                    raise
                speaker.cancel()
                await send({"type": "stopped"})
            except Exception as e:
                print("Fehler:", repr(e))
                msg = friendly_error(e)
                await tsend({"type": "error", "text": msg})          # (aufs Tablet gespiegelt, falls verbunden)
                speaker.cancel()
                # verständlich ansagen statt abstürzen; technische Details stehen nur im Fenster
                spoken = msg if (claude_error_message(e) or not re.match(r"^\w+(Error|Exception)\b", msg)) else \
                    "Verzeihung, Sir, da ist etwas schiefgegangen. Die Details stehen im Fenster."
                await speak(spoken, send)
            finally:
                current["job"] = None

    def stop_current():
        """Not-Aus ("Nova, stopp"): Sprechen, Rückfragen und laufende Aktion sofort abbrechen."""
        if current.get("speaker"):
            current["speaker"].cancel()
        if time.time() - LAST_POWER["ts"] < 12:   # gerade Herunterfahren/Neustart angestoßen -> abbrechen
            LAST_POWER["ts"] = 0
            asyncio.get_running_loop().run_in_executor(None, pc.power, "cancel")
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
            elif kind == "ui":
                ov = OVERLAY["ov"]
                if ov:
                    ov.update(state=msg.get("state"), level=msg.get("level"), label=msg.get("label"),
                              caption=msg.get("caption"))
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
        CLIENT_SENDS.pop(id(ws), None)
        CLIENT_CONVS.pop(id(ws), None)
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


# ---------------- Update-Übersicht: was in den letzten Versionen neu ist ----------------
# Füllt sich von selbst: jedes Release auf GitHub trägt die Beschreibung der Änderung. Zwischengespeichert
# (15 min im Speicher, dauerhaft in %APPDATA%\Nova\updates.json für den Fall ohne Internet).
NEWS = {"items": [], "ts": 0.0}
NEWS_FILE = DATA_DIR / "updates.json"


def _news_item(rel):
    """GitHub-Release -> {tag, date, title, points, text, internal}. Interne Zeilen (Co-Autor, Sitzung) weg."""
    body = str(rel.get("body") or "").replace("\r", "")
    lines = [l.rstrip() for l in body.split("\n")
             if not re.match(r"\s*(Co-Authored-By|Claude-Session|Signed-off-by|🤖|https://claude\.ai/)", l, re.I)]
    title = next((l.strip() for l in lines if l.strip()), rel.get("name") or rel.get("tag_name") or "")
    title = re.sub(r"\s*\(#\d+\)\s*$", "", title)
    rest = lines[lines.index(next(l for l in lines if l.strip())) + 1:] if any(l.strip() for l in lines) else []
    points, text, cur = [], [], None
    for l in rest:
        m = re.match(r"\s*[-*•]\s+(.*)", l)
        if m:
            cur = m.group(1).strip(); points.append(cur)
        elif l.strip() and cur is not None and l.startswith(" "):
            points[-1] += " " + l.strip()                     # eingerückte Fortsetzung eines Punkts
        elif l.strip().endswith(":") and len(l.strip()) < 40:
            points.append("§" + l.strip().rstrip(":"))        # Zwischenüberschrift (Tablet:, PC: …)
            cur = None
        elif l.strip():
            text.append(l.strip()); cur = None
    return {"tag": rel.get("tag_name", ""), "date": rel.get("published_at") or rel.get("created_at") or "",
            "title": title, "points": points[:20], "text": " ".join(text)[:600],
            "internal": bool(re.match(r"(CI|Build|Intern)\b", title, re.I))}


async def update_news(force=False):
    if not force and NEWS["items"] and time.time() - NEWS["ts"] < 900:
        return NEWS["items"]
    if _valid_repo(UPDATE_REPO):
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=True) as h:
                r = await h.get(f"https://api.github.com/repos/{UPDATE_REPO}/releases?per_page=30",
                                headers={"Accept": "application/vnd.github+json", "User-Agent": "Nova-Updater"})
            r.raise_for_status()
            items = [_news_item(x) for x in r.json() if not x.get("draft")]
            NEWS.update(items=items, ts=time.time())
            try:
                NEWS_FILE.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            return items
        except Exception as e:
            print("Update-Übersicht:", repr(e))
    if not NEWS["items"]:                                        # ohne Internet: zuletzt gespeicherte Liste
        try:
            NEWS["items"] = json.loads(NEWS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return NEWS["items"]


async def news_payload(force=False):
    items = await update_news(force)
    cur = _vtuple(VERSION)
    out = [{**it, "installed": _vtuple(it["tag"]) == cur, "newer": VERSION != "dev" and _vtuple(it["tag"]) > cur}
           for it in items]
    return {"version": VERSION, "items": out, "page": f"https://github.com/{UPDATE_REPO}/releases"
            if _valid_repo(UPDATE_REPO) else ""}


@app.get("/update/news")
async def update_news_route(check: int = 0):
    return JSONResponse(await news_payload(bool(check)))


@app.get("/phone/tablet/updates")
async def tablet_updates():
    return JSONResponse(await news_payload())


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


def port_free(port, host="127.0.0.1"):
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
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


# Nova soll auch minimiert/im Hintergrund voll weiterlaufen (Zuhören, Sprechen, Timer)
NO_THROTTLE = ("--disable-background-timer-throttling --disable-renderer-backgrounding "
               "--disable-backgrounding-occluded-windows")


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
        "--use-fake-ui-for-media-stream " + NO_THROTTLE)
    if not wait_for_server(port):
        show_error("Nova", "Der Nova-Server ist nicht gestartet.\n\nDetails stehen in:\n" + str(DATA_DIR / "nova.log"))
        os._exit(1)
    try:
        win = webview.create_window(cfg("ASSISTANT_NAME"), f"http://127.0.0.1:{port}/?app=1", width=1280, height=800,
                                    min_size=(760, 520), background_color="#02030a")
        WINDOW["win"] = win
        LIFE["app_mode"] = True
        start_overlay()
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

    def check(name, fn, required=True):
        nonlocal ok
        t0 = time.time()
        try:
            info = fn()
            results.append(f"OK    {name} ({time.time() - t0:.1f}s) {info or ''}")
        except Exception as e:
            if required:
                ok = False
            results.append(f"{'FEHLER' if required else 'HINWEIS'} {name}: {type(e).__name__}: {e}")

    def static_files():
        if not (BASE / "google_apps_script.gs").exists():
            raise RuntimeError("google_apps_script.gs fehlt")
        for f in ("index.html", "three.module.min.js"):
            if not (BASE / "static" / f).exists():
                raise FileNotFoundError(f)
        for f in ("index.html", "app.js", "sw.js", "manifest.webmanifest"):
            if not (PHONE_APP_DIR / f).exists():
                raise FileNotFoundError("mobile/" + f)

    def server():
        port = next(p for p in range(PORT + 100, PORT + 150) if port_free(p))
        srv = make_server(port)
        threading.Thread(target=srv.run, daemon=True).start()
        if not wait_for_server(port, 20):
            raise RuntimeError("Server antwortet nicht")
        r = httpx.get(f"http://127.0.0.1:{port}/static/three.module.min.js", timeout=5)
        r.raise_for_status()
        r = httpx.get(f"http://127.0.0.1:{port}/phone/app/app.js", timeout=5)     # Handy-App vom PC
        r.raise_for_status()
        if httpx.get(f"http://127.0.0.1:{port}/phone/ping", timeout=5).status_code != 401:   # ohne Schlüssel gesperrt
            raise RuntimeError("Handy-Schnittstelle nicht geschützt")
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
        # dieselbe Sprache mit kräftigem Lüfterrauschen + Rauschentfernung
        clean = np.frombuffer(bytes(pcm), np.int16).astype(np.float32) / 32768
        noisy = clean + np.random.default_rng(1).normal(0, np.abs(clean).mean() * 1.2, clean.size).astype(np.float32)
        os.environ["NOISE_REDUCTION"] = "strong"
        noisy_text = transcribe((np.clip(noisy, -1, 1) * 32767).astype(np.int16).tobytes())
        os.environ["NOISE_REDUCTION"] = "normal"
        return f"erkannt: {text!r} | mit Rauschen + Rauschentfernung: {noisy_text!r}"

    def voice_direct():
        import sounddevice  # noqa: F401
        import voice_out as vo
        import numpy as np
        t = np.arange(24000) / 24000
        mp3 = pcm_to_mp3((np.sin(2 * np.pi * 200 * t) * 9000).astype("<i2").tobytes(), 24000)
        a = vo.VoiceOut().decode(mp3)
        assert abs(a.size / vo.RATE - 1.15) < 0.1, a.size
        return f"Dekodieren ok ({a.size / vo.RATE:.2f} s), PortAudio {sounddevice.get_portaudio_version()[1]}"

    def gemini_click_check():
        """Gemini-Knackser nach dem letzten Wort (direkt dran, 30 ms, 80 ms) wird entfernt, Wörter bleiben."""
        import numpy as np
        R = 24000
        t = np.arange(int(R * 0.5)) / R
        env = np.minimum(1, np.minimum(t / 0.02, (0.5 - t) / 0.03))
        word = 9000 * env * (np.sin(2 * np.pi * 150 * t) + 0.5 * np.sin(2 * np.pi * 300 * t)) / 1.5
        quiet = lambda s: np.random.default_rng(2).normal(0, 15, int(R * s))
        click = np.zeros(int(R * 0.006)); click[3:6] = (12000, -9600, 4800)
        res = []
        for gap in (0.01, 0.03, 0.08):
            a = np.concatenate([quiet(0.05), word, quiet(gap), click, quiet(0.3)])
            out = np.frombuffer(speech_trim(a.astype("<i2").tobytes(), R), "<i2").astype(np.float32)
            i0 = int(R * (0.55 + gap - 0.003))
            rest = float(np.abs(out[i0:i0 + int(R * 0.02)]).max()) if out.size > i0 else 0.0
            assert rest < 300, (gap, rest)
            assert out.size >= int(R * 0.55), out.size
            res.append(f"{int(gap * 1000)} ms: weg")
        two = np.concatenate([quiet(0.05), word, quiet(0.25), word, quiet(0.3)])
        assert len(speech_trim(two.astype("<i2").tobytes(), R)) // 2 >= int(R * 1.3)
        return ", ".join(res) + ", Pause im Satz bleibt"

    def media_check():
        import media_ctl as mc
        items = [{"name": "", "url": "https://www.youtube.com/watch?v=abcdefghijk", "rect": (10, 100, 300, 260)},
                 {"name": "Katzen Video von Kanal", "url": "https://www.youtube.com/watch?v=abcdefghijk&t=3",
                  "rect": (10, 270, 300, 300)},
                 {"name": "Zweites Video", "url": "https://www.youtube.com/watch?v=zzzzzzzzzzz", "rect": (320, 100, 600, 260)},
                 {"name": "Startseite", "url": "https://www.youtube.com/", "rect": (0, 0, 50, 50)}]
        v = mc.collect(items)
        assert [x["name"] for x in v] == ["Katzen Video von Kanal", "Zweites Video"], v
        assert mc.best_match(v, "katzen")["nr"] == 1
        info = "Erkennung ok"
        if IS_WIN:
            _auto, ia = mc._uia()
            assert ia is not None
            info += ", Bedienungshilfe ok"
            try:
                info += " | " + mc.jetzt_laeuft()[:60].replace("\n", " ")
            except Exception as e:
                info += f" | Wiedergabe-Info: {e}"
        return info

    def media_browser():
        """Echter Test: Edge mit einer Seite voller (Test-)Video-Links öffnen, auflisten und Nummer 2 starten."""
        if not IS_WIN:
            return "nur unter Windows"
        import subprocess
        import tempfile
        import media_ctl as mc
        edge = next((p for p in (Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
                                 Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe")
                     if p.exists()), None)
        if not edge:
            return "Edge nicht gefunden"
        d = Path(tempfile.mkdtemp(prefix="nova_video_"))
        links = "".join(f'<p><a href="https://www.youtube.com/watch?v=dQw4w9WgXc{i}">Testvideo Nummer {n}</a></p>'
                        for i, n in enumerate(("Eins", "Zwei", "Drei")))
        (d / "v.html").write_text(f"<title>Nova Videotest</title><body>{links}</body>", encoding="utf-8")
        proc = subprocess.Popen([str(edge), "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d / 'p'}",
                                 "--new-window", (d / "v.html").as_uri()])
        try:
            time.sleep(6)
            liste = mc.video("liste")
            if "Testvideo Nummer Zwei" not in liste:
                raise RuntimeError(liste[:300])
            res = mc.video("abspielen", nummer=2)
            time.sleep(3)
            return f"{liste.splitlines()[1][:40]} … | {res[:60]}"
        finally:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)

    def adb_check():
        p = adb_ctl.ensure_adb()                     # lädt die platform-tools von Google (wie beim Einrichten)
        rc, out = adb_ctl.run(["version"], serial="")
        if rc:
            raise RuntimeError(out[:200])
        return out.splitlines()[0] + f" | Geräte: {len(adb_ctl.devices())}"

    def smarthome_check():
        """Alle Smart-Home-Anbindungen gegen nachgebaute Geräte-Schnittstellen (ohne echtes Netz)."""
        import smarthome_test
        return smarthome_test.run()

    def media_winrt():
        if not IS_WIN:
            return "nur unter Windows"
        mc_mgr = media_ctl._gsmtc()
        return f"{mc_mgr.__name__} ok"

    def bundled_libs():
        import send2trash  # noqa: F401
        if IS_WIN:
            import comtypes  # noqa: F401
            import pycaw.pycaw  # noqa: F401
        return "send2trash, pycaw"

    def files():
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="nova_selftest_"))
        steps = [pc.create(str(d / "notiz.txt"), content="Hallo Nova"),
                 pc.rename(str(d / "notiz.txt"), "notiz2.txt"),
                 pc.create(str(d / "Ordner"), kind="folder"),
                 pc.copy(str(d / "notiz2.txt"), str(d / "Ordner")),
                 pc.move(str(d / "notiz2.txt"), str(d / "Ordner" / "verschoben.txt"))]
        found = pc.find_files("verschoben", where=str(d))
        text = pc.read_file(str(d / "Ordner" / "notiz2.txt"))
        trash = pc.delete(str(d / "Ordner" / "verschoben.txt"))
        bad = [x for x in steps + [trash] if x.startswith("Fehler")]
        if bad or "verschoben.txt" not in found or "Hallo Nova" not in text or (d / "Ordner" / "verschoben.txt").exists():
            raise RuntimeError(f"{bad} | {found} | {text} | {trash}")
        sysdir = os.environ.get("SystemRoot", "/usr") + os.sep + "nova_test.txt"
        if not pc.create(sysdir).startswith("Fehler") or not pc.delete(os.environ.get("SystemRoot", "/usr")).startswith("Fehler"):
            raise RuntimeError("Systemordner nicht geschützt!")
        shutil.rmtree(d, ignore_errors=True)
        return "anlegen/umbenennen/kopieren/verschieben/suchen/lesen/Papierkorb ok, Systemordner gesperrt"

    def pc_info():
        apps = pc.list_apps()
        return f"{t_system_info().count(chr(10)) + 1} Zeilen Systeminfo, {apps.count(chr(10))} Programme; {pc.gpu_info()}"

    def audio():
        r = pc.volume("get")
        if r.startswith("Fehler") or "nicht auslesen" in r:
            raise RuntimeError(r)
        return r

    def reminders_check():
        before = len(reminders())
        r = t_set_reminder("Selbsttest", minutes=30)
        listed = t_list_reminders()
        t_cancel_reminder("Selbsttest")
        if "Selbsttest" not in listed or len(reminders()) != before:
            raise RuntimeError(f"{r} | {listed}")
        return r

    def speech_check():
        out = speech.clean_for_speech("Morgen **8 °C** und 20 km/h, siehe https://x.de 😀")
        if out != "Morgen 8 Grad und 20 Kilometer pro Stunde, siehe":
            raise RuntimeError(out)
        if "Nova" not in load_personality() and cfg("ASSISTANT_NAME") not in load_personality():
            raise RuntimeError("Persönlichkeit fehlt")
        return out

    def fetch_check():
        title, text, err = web_tools.fetch("https://example.com")
        if err or "Example Domain" not in (title + text):
            raise RuntimeError(err or text[:100])
        return title

    def search_check():
        res, src, err = web_tools.search("Wetter Berlin morgen", "auto", "")
        if err or not res:
            raise RuntimeError(err or "keine Treffer")
        return f"{len(res)} Treffer über {src}, z. B. {res[0]['url'][:60]}"

    def overlay_check():
        if not IS_WIN:
            return "nur unter Windows"
        import ctypes
        import overlay
        ov = overlay.Overlay(size=180, corner="top_right")
        ov.update(state="speaking", level=0.6, label="spricht", caption="Discord ist geöffnet, Sir. Wünschen Sie Musik dazu?")
        ov.version = VERSION
        ov.start(hotkeys=False)
        ov.show(True)
        ov.play_intro()
        time.sleep(1.9)
        try:
            from PIL import ImageGrab
            ImageGrab.grab(all_screens=True).save(DATA_DIR / "overlay_intro_selftest.png")
        except Exception as e:
            print("Intro-Foto:", e)
        time.sleep(2.6)
        if not ov.ok or not ov.hwnd:
            raise RuntimeError(ov.error or "Fenster nicht erstellt")
        from ctypes import wintypes
        u32, _ = overlay.win32()
        u32.GetWindowLongW.restype, u32.GetWindowLongW.argtypes = ctypes.c_long, [wintypes.HWND, ctypes.c_int]
        u32.WindowFromPoint.restype, u32.WindowFromPoint.argtypes = wintypes.HWND, [wintypes.POINT]
        ex = u32.GetWindowLongW(ov.hwnd, -20)
        if not u32.IsWindowVisible(ov.hwnd):
            raise RuntimeError("nicht sichtbar")
        if not (ex & 0x20 and ex & 0x80000 and ex & 0x8):
            raise RuntimeError(f"Stil falsch: {hex(ex & 0xFFFFFFFF)}")
        x, y, w, h = ov._pos
        hit = u32.WindowFromPoint(wintypes.POINT(x + w // 2, y + h // 3))
        if hit == ov.hwnd:
            raise RuntimeError("Klicks gehen nicht durch")
        try:
            from PIL import ImageGrab
            ImageGrab.grab(bbox=(max(0, x - 300), max(0, y - 20), x + w + 20, y + h + 20), all_screens=True).save(
                DATA_DIR / "overlay_selftest.png")
        except Exception as e:
            print("Overlay-Foto:", e)
        ov.show(False)
        return f"sichtbar bei {x},{y} ({w}x{h}), durchklickbar, immer oben"

    check("Statische Dateien", static_files)
    check("Web-Server", server)
    check("Programmfenster-Bibliotheken", window_libs)
    check("Spracherkennung Whisper", whisper)
    check("Zusatzbibliotheken (Papierkorb, Lautstärke)", bundled_libs)
    check("Stimme direkt abspielen (Lautstärkemixer)", voice_direct)
    check("Gemini-Stimme ohne Knacken am Satzende", gemini_click_check)
    check("Videos/Musik steuern (Browser, Spotify)", media_check)
    check("Was läuft gerade (Windows-Medienwiedergabe)", media_winrt, required=False)
    check("Video im Browser nach Nummer starten (Edge)", media_browser, required=False)
    check("Handy per ADB (Android-Werkzeuge laden)", adb_check, required=False)
    check("Smart Home (Hue, Home Connect, Shelly, FRITZ!, IKEA, Govee, Tuya, Home Assistant)", smarthome_check)
    check("Dateien & Sicherheit", files)
    check("Erinnerungen", reminders_check)
    check("Sprachausgabe-Text & Persönlichkeit", speech_check)
    check("Webseite lesen (web_fetch)", fetch_check)
    check("Websuche ohne Key (DuckDuckGo/Lite/Bing)", search_check, required=False)
    check("Systeminfo & Programme", pc_info, required=False)
    check("Lautstärke auslesen", audio, required=False)
    check("Overlay-Fenster (Kugel über allen Programmen)", overlay_check, required=False)

    def autostart_check():
        if not (IS_WIN and FROZEN):
            return "nur mit der Nova.exe unter Windows"
        before = autostart_enabled()
        set_autostart(True)
        on = autostart_enabled()
        set_autostart(before)
        if not on or autostart_enabled() != before:
            raise RuntimeError("Registry-Eintrag ließ sich nicht setzen/entfernen")
        return "Eintrag setzen und entfernen ok"
    check("Windows-Autostart", autostart_check, required=False)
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
    threading.Thread(target=remote_startup, args=(port,), daemon=True).start()
    print(f"{cfg('ASSISTANT_NAME')} startet auf http://127.0.0.1:{port} – Gehirn: {PROVIDERS.get(cfg('PROVIDER'), '?')}")
    # Fenster + Startanimation zuerst, die Spracherkennung (lastet die CPU kurz aus) danach
    threading.Thread(target=stt_preload, args=(4.5 if os.getenv("OPEN_WINDOW", "1") == "1" else 0.0,),
                     daemon=True).start()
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
