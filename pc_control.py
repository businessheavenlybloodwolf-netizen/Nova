"""
PC-Steuerung für Nova: Programme & Fenster, Lautstärke/Medien/Helligkeit, Energie, Systeminfos,
Screenshots, Dateien und Zwischenablage.

Jede Funktion gibt einen kurzen Text für die KI zurück (Fehler ebenfalls als Text, beginnend mit
"Fehler:"). Sicherheitsregeln:
  - Schreib-/Löschaktionen in Systemordnern (Windows, Programme, ProgramData) sind gesperrt.
  - Löschen geht nur in den Papierkorb.
  - needs_confirm() sagt dem Server, welche Aktionen vorher bestätigt werden müssen.
"""
import os
import platform
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

IS_WIN = platform.system() == "Windows"
NO_WINDOW = 0x08000000 if IS_WIN else 0


def _run(args, timeout=20):
    """Startet ein internes Hilfsprogramm (kein freier Nutzerbefehl) und gibt (code, ausgabe) zurück."""
    try:
        p = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout,
                           creationflags=NO_WINDOW)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").strip()
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}"


def _ps(script, timeout=20):
    return _run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script], timeout)


# --------------------------------------------------------------------------
# Pfade & Schutz
# --------------------------------------------------------------------------
KNOWN_FOLDERS = {
    "desktop": "Desktop", "schreibtisch": "Desktop", "dokumente": "Documents", "documents": "Documents",
    "downloads": "Downloads", "download": "Downloads", "bilder": "Pictures", "pictures": "Pictures",
    "musik": "Music", "music": "Music", "videos": "Videos", "video": "Videos",
}


def user_path(p):
    """Wandelt Pfadangaben der KI in echte Pfade um: ~, %VARIABLEN%, 'Downloads/x.txt', relative Pfade."""
    p = os.path.expandvars(os.path.expanduser(str(p or "").strip().strip('"')))
    path = Path(p)
    if not path.is_absolute():
        first = path.parts[0].lower() if path.parts else ""
        if first in KNOWN_FOLDERS:
            path = Path.home() / KNOWN_FOLDERS[first] / Path(*path.parts[1:])
        else:
            path = Path.home() / path
    return path


def protected_roots():
    roots = []
    if IS_WIN:
        for var, default in (("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"),
                             ("ProgramFiles(x86)", r"C:\Program Files (x86)"), ("ProgramW6432", ""),
                             ("ProgramData", r"C:\ProgramData")):
            v = os.environ.get(var) or default
            if v:
                roots.append(Path(v))
    else:
        roots += [Path(x) for x in ("/bin", "/boot", "/etc", "/lib", "/lib64", "/sbin", "/usr", "/var",
                                     "/sys", "/proc", "/opt")]
    return roots


def is_protected(path):
    """True für Systemordner (und Laufwerkswurzeln) – dort wird nichts geschrieben oder gelöscht."""
    try:
        p = Path(path).resolve()
    except Exception:
        p = Path(path).absolute()
    if p == Path(p.anchor):                       # z. B. C:\ selbst
        return True
    for root in protected_roots():
        try:
            r = root.resolve()
        except Exception:
            r = root
        if p == r or r in p.parents:
            return True
    return False


def _guard(*paths):
    for p in paths:
        if is_protected(p):
            return f"Fehler: {p} liegt in einem geschützten Systemordner – da ändere ich nichts."
    return None


# --------------------------------------------------------------------------
# Was muss vorher bestätigt werden?
# --------------------------------------------------------------------------
UNSAVED = re.compile(r"^\*|\*$|•|●|unsaved|ungespeichert|nicht gespeichert|\(geändert\)|modified", re.I)


def needs_confirm(tool, args):
    """Gibt (frage, details) zurück, wenn die Aktion bestätigt werden muss, sonst None."""
    a = args or {}
    if tool == "power" and a.get("action") in ("restart", "shutdown", "logoff"):
        word = {"restart": "neu starten", "shutdown": "herunterfahren", "logoff": "abmelden"}[a["action"]]
        return f"Soll ich den PC wirklich {word}?", f"PC {word}"
    if tool == "delete":
        p = user_path(a.get("path"))
        kind = "den Ordner" if p.is_dir() else "die Datei"
        return f"Soll ich {kind} {p.name} wirklich in den Papierkorb verschieben?", str(p)
    if tool in ("create", "move", "copy"):
        target = user_path(a.get("path") if tool == "create" else a.get("destination"))
        if tool != "create" and target.is_dir():
            target = target / user_path(a.get("source")).name
        if target.exists() and (tool != "create" or a.get("kind", "file") == "file"):
            return f"{target.name} gibt es schon. Soll ich es überschreiben?", str(target)
    if tool == "close_app":
        if a.get("force"):
            return f"Soll ich {a.get('name')} wirklich hart beenden? Ungespeichertes geht dann verloren.", a.get("name", "")
        titles = [w["title"] for w in find_windows(a.get("name", ""))]
        dirty = [t for t in titles if UNSAVED.search(t)]
        if dirty:
            return (f"In {a.get('name')} ist wohl noch was ungespeichert. Trotzdem schließen?", " | ".join(dirty[:3]))
    return None


# --------------------------------------------------------------------------
# Fenster & Programme
# --------------------------------------------------------------------------
def list_windows():
    """Sichtbare Fenster: [{hwnd, title, pid, exe}]."""
    if not IS_WIN:
        return []
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.append({"hwnd": hwnd, "title": buf.value, "pid": pid.value})
        return True
    user32.EnumWindows(cb, 0)
    try:
        import psutil
        for w in out:
            try:
                w["exe"] = psutil.Process(w["pid"]).name()
            except Exception:
                w["exe"] = ""
    except ImportError:
        pass
    skip = {"Program Manager", "Windows Input Experience", "Microsoft Text Input Application", "Settings"}
    return [w for w in out if w["title"] not in skip]


def _norm(s):
    s = (s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "", s)


def find_windows(name):
    n = _norm(name)
    if not n:
        return []
    hits = [w for w in list_windows() if n in _norm(w["title"]) or n in _norm(w.get("exe", "").removesuffix(".exe"))]
    return hits


def list_apps():
    wins = list_windows()
    if not wins:
        return "Keine offenen Fenster gefunden." if IS_WIN else "Fensterliste gibt es nur unter Windows."
    by_exe = {}
    for w in wins:
        by_exe.setdefault(w.get("exe") or "?", []).append(w["title"])
    lines = [f"{exe.removesuffix('.exe')}: {' | '.join(t[:60] for t in titles[:3])}" for exe, titles in sorted(by_exe.items())]
    return "Offene Programme:\n" + "\n".join(lines)


def window(action, name):
    hits = find_windows(name)
    if not hits:
        return f"Fehler: Kein offenes Fenster für '{name}' gefunden."
    import ctypes
    user32 = ctypes.windll.user32
    w = hits[0]
    h = w["hwnd"]
    cmd = {"minimize": 6, "maximize": 3, "restore": 9}.get(action)
    if action in ("focus", "activate", "front"):
        if user32.IsIconic(h):
            user32.ShowWindow(h, 9)
        # Windows erlaubt Vordergrund nur nach Eingabe – ALT kurz drücken umgeht die Sperre
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        ok = user32.SetForegroundWindow(h)
        return f"{w['title'][:60]} ist jetzt vorne." if ok else f"{w['title'][:60]} konnte ich nicht nach vorne holen."
    if cmd is None:
        return f"Fehler: Unbekannte Fensteraktion '{action}'."
    user32.ShowWindow(h, cmd)
    word = {"minimize": "minimiert", "maximize": "maximiert", "restore": "wiederhergestellt"}[action]
    return f"{w['title'][:60]} {word}."


PROTECTED_PROCS = {"csrss", "winlogon", "lsass", "services", "smss", "svchost", "dwm", "wininit", "system",
                   "explorer", "nova", "msedgewebview2", "fontdrvhost", "registry"}


def close_app(name, force=False):
    import psutil
    n = _norm(name)
    if not n:
        return "Fehler: Welches Programm soll ich schließen?"
    procs = []
    for p in psutil.process_iter(["pid", "name"]):
        pn = _norm((p.info["name"] or "").removesuffix(".exe"))
        if pn and (n == pn or n in pn):
            procs.append(p)
    wins = find_windows(name)
    pids = {w["pid"] for w in wins} | {p.pid for p in procs}
    if not pids:
        return f"Fehler: '{name}' läuft gerade nicht."
    names = set()
    for pid in pids:
        try:
            names.add(_norm(psutil.Process(pid).name().removesuffix(".exe")))
        except Exception:
            pass
    if names & PROTECTED_PROCS or os.getpid() in pids:
        return f"Fehler: {name} ist ein Systemprogramm oder Nova selbst – das schließe ich nicht."
    if force:
        for pid in pids:
            try:
                psutil.Process(pid).kill()
            except Exception:
                pass
        return f"{name} ist beendet."
    if IS_WIN and wins:
        import ctypes
        for w in wins:
            ctypes.windll.user32.PostMessageW(w["hwnd"], 0x0010, 0, 0)     # WM_CLOSE – Programm darf nachfragen
        time.sleep(1.5)
        left = [w for w in find_windows(name)]
        if left:
            return f"Ich hab {name} zum Schließen aufgefordert – es fragt aber wohl noch etwas (z. B. Speichern)."
        return f"{name} ist zu."
    for p in procs:
        try:
            p.terminate()
        except Exception:
            pass
    return f"{name} ist zu."


APP_ALIASES = {
    "rechner": "calc", "taschenrechner": "calc", "editor": "notepad", "notepad": "notepad", "paint": "mspaint",
    "explorer": "explorer", "dateiexplorer": "explorer", "taskmanager": "taskmgr", "task manager": "taskmgr",
    "einstellungen": "ms-settings:", "systemsteuerung": "control", "eingabeaufforderung": "cmd",
    "terminal": "wt", "snipping tool": "snippingtool", "kamera": "microsoft.windows.camera:",
}


def start_app_fallback(name):
    """Sucht installierte Apps (auch aus dem Microsoft Store) über Get-StartApps und startet die beste."""
    if not IS_WIN:
        return None
    safe = re.sub(r"[^\w .+-]", "", name)[:60]
    code, out = _ps(f"Get-StartApps | Where-Object {{ $_.Name -like '*{safe}*' }} | "
                    "Select-Object -First 1 -ExpandProperty AppID", 15)
    app_id = out.strip().splitlines()[0] if code == 0 and out.strip() else ""
    if not app_id:
        return None
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=NO_WINDOW)
    return f"{name} wird gestartet."


# --------------------------------------------------------------------------
# Lautstärke, Medien, Helligkeit, Energie
# --------------------------------------------------------------------------
def _endpoint_volume():
    import comtypes
    try:
        comtypes.CoInitialize()
    except Exception:
        pass
    from pycaw.pycaw import AudioUtilities
    dev = AudioUtilities.GetSpeakers()
    if hasattr(dev, "EndpointVolume"):
        return dev.EndpointVolume
    from ctypes import POINTER, cast

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume
    return cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))


def volume(action, level=None, step=10):
    """action: set | up | down | mute | unmute | get"""
    try:
        ev = _endpoint_volume()
        cur = round(ev.GetMasterVolumeLevelScalar() * 100)
        if action == "get":
            return f"Lautstärke: {cur} %" + (" (stumm)" if ev.GetMute() else "")
        if action in ("mute", "unmute"):
            ev.SetMute(1 if action == "mute" else 0, None)
            return "Stumm geschaltet." if action == "mute" else "Ton ist wieder an."
        if action == "set":
            new = level
        else:
            new = cur + (step or 10) * (1 if action == "up" else -1)
        new = max(0, min(100, int(new if new is not None else cur)))
        ev.SetMute(0, None)
        ev.SetMasterVolumeLevelScalar(new / 100, None)
        return f"Lautstärke jetzt {new} %."
    except Exception as e:
        return _volume_keys(action, level, step, e)


def _volume_keys(action, level, step, err):
    """Fallback ohne Audio-Schnittstelle: Medientasten (je Druck ca. 2 %)."""
    try:
        import pyautogui
    except Exception:
        return f"Fehler: Lautstärke lässt sich nicht ändern ({err})."
    if action in ("mute", "unmute"):
        pyautogui.press("volumemute")
        return "Stummschaltung umgeschaltet."
    if action == "get":
        return "Die aktuelle Lautstärke kann ich gerade nicht auslesen."
    if action == "set":
        pyautogui.press("volumedown", presses=50, interval=0.005)
        pyautogui.press("volumeup", presses=max(0, int(level or 0)) // 2, interval=0.005)
        return f"Lautstärke ungefähr {level} %."
    pyautogui.press("volumeup" if action == "up" else "volumedown", presses=max(1, int(step or 10) // 2), interval=0.01)
    return "Hab's lauter gemacht." if action == "up" else "Hab's leiser gemacht."


def media(action):
    import pyautogui
    key = {"play_pause": "playpause", "play": "playpause", "pause": "playpause", "next": "nexttrack",
           "previous": "prevtrack", "prev": "prevtrack", "stop": "stop"}.get(action)
    if not key:
        return f"Fehler: Unbekannte Medienaktion '{action}'."
    pyautogui.press(key)
    return {"playpause": "Erledigt.", "nexttrack": "Nächstes Lied.", "prevtrack": "Vorheriges Lied.",
            "stop": "Gestoppt."}[key]


def brightness(action, level=None, step=10):
    if not IS_WIN:
        return "Fehler: Helligkeit geht nur unter Windows."
    code, out = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop)"
                    ".CurrentBrightness | Select-Object -First 1", 15)
    if code != 0 or not out.strip().isdigit():
        return "Fehler: Die Helligkeit kann ich nur bei Laptop-Bildschirmen ändern, nicht bei externen Monitoren."
    cur = int(out.strip())
    if action == "get":
        return f"Helligkeit: {cur} %"
    new = level if action == "set" else cur + (step or 10) * (1 if action == "up" else -1)
    new = max(0, min(100, int(new)))
    code, out = _ps("$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods; "
                    f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={new}}}", 15)
    return f"Helligkeit jetzt {new} %." if code == 0 else f"Fehler: Helligkeit ließ sich nicht setzen ({out[:150]})."


def power(action):
    if not IS_WIN:
        return "Fehler: Energieaktionen gehen nur unter Windows."
    if action == "lock":
        subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"], creationflags=NO_WINDOW)
        return "PC ist gesperrt."
    if action == "sleep":
        _ps("Add-Type -AssemblyName System.Windows.Forms; "
            "[System.Windows.Forms.Application]::SetSuspendState('Suspend', $false, $false)", 10)
        return "Gute Nacht, PC."
    if action == "restart":
        _run(["shutdown", "/r", "/t", "10"])
        return "Der PC startet in 10 Sekunden neu."
    if action == "shutdown":
        _run(["shutdown", "/s", "/t", "10"])
        return "Der PC fährt in 10 Sekunden herunter."
    if action == "logoff":
        _run(["shutdown", "/l"])
        return "Du wirst abgemeldet."
    if action == "cancel":
        code, _ = _run(["shutdown", "/a"])
        return "Herunterfahren abgebrochen." if code == 0 else "Es war nichts zum Abbrechen geplant."
    return f"Fehler: Unbekannte Aktion '{action}'."


# --------------------------------------------------------------------------
# Systeminfos & Screenshot
# --------------------------------------------------------------------------
def gpu_info():
    exe = shutil.which("nvidia-smi")
    if exe:
        code, out = _run([exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                          "--format=csv,noheader,nounits"], 8)
        if code == 0 and out:
            parts = [x.strip() for x in out.splitlines()[0].split(",")]
            if len(parts) >= 5:
                return (f"GPU {parts[0]}: {parts[1]} % Last, {int(parts[2]) / 1024:.1f} von "
                        f"{int(parts[3]) / 1024:.1f} GB Grafikspeicher, {parts[4]} °C")
    if IS_WIN:
        code, out = _ps("$s=(Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' -ErrorAction Stop)"
                        ".CounterSamples | Measure-Object -Property CookedValue -Sum; [math]::Round($s.Sum)", 12)
        if code == 0 and out.strip().replace(".", "").isdigit():
            return f"GPU: {out.strip()} % Last (3D)"
    return "GPU-Auslastung nicht verfügbar"


def save_screenshot():
    import pyautogui
    folder = Path.home() / "Pictures" / "Nova Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Screenshot {datetime.now():%Y-%m-%d %H-%M-%S}.png"
    pyautogui.screenshot().save(path)
    return f"Screenshot gespeichert: {path}"


# --------------------------------------------------------------------------
# Dateien
# --------------------------------------------------------------------------
SKIP_DIRS = {"appdata", ".git", "node_modules", "__pycache__", "$recycle.bin", ".cache", "library", ".venv",
             "venv", "site-packages", ".gradle", ".nuget", "windows", "program files", "program files (x86)",
             "programdata", ".vscode", "temp", "tmp"}


def search_roots(where=None):
    if where:
        return [user_path(where)]
    home = Path.home()
    roots = [home / d for d in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")]
    roots += [p for p in home.glob("OneDrive*") if p.is_dir()]
    roots.append(home)
    seen, out = set(), []
    for r in roots:
        if r.exists() and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def find_files(name, where=None, kind="any", limit=15, budget=8.0):
    words = [_norm(w) for w in re.split(r"[\s_.-]+", name or "") if _norm(w)]
    if not words:
        return "Fehler: Wonach soll ich suchen?"
    t0 = time.time()
    hits, seen_dirs = [], set()
    for root in search_roots(where):
        for dirpath, dirnames, filenames in os.walk(root):
            if time.time() - t0 > budget:
                break
            if dirpath in seen_dirs:
                dirnames[:] = []
                continue
            seen_dirs.add(dirpath)
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
            names = []
            if kind in ("any", "folder"):
                names += [(d, True) for d in dirnames]
            if kind in ("any", "file"):
                names += [(f, False) for f in filenames]
            for nm, is_dir in names:
                nn = _norm(nm)
                if all(w in nn for w in words):
                    p = os.path.join(dirpath, nm)
                    try:
                        mtime = os.path.getmtime(p)
                    except OSError:
                        mtime = 0
                    exact = _norm(Path(nm).stem) == "".join(words)
                    hits.append((not exact, -mtime, p, is_dir))
    hits.sort()
    unique, seen = [], set()
    for _, mt, p, is_dir in hits:
        if p not in seen:
            seen.add(p)
            unique.append((p, is_dir, -mt))
    if not unique:
        extra = " (Suche nach Zeitlimit abgebrochen)" if time.time() - t0 > budget else ""
        return f"Nichts gefunden für '{name}'{extra}."
    lines = [f"{'[Ordner] ' if d else ''}{p}  (geändert {datetime.fromtimestamp(m):%d.%m.%Y})" for p, d, m in unique[:limit]]
    more = f"\n… und {len(unique) - limit} weitere" if len(unique) > limit else ""
    return f"{len(unique)} Treffer:\n" + "\n".join(lines) + more


def show_in_explorer(path):
    p = user_path(path)
    if not p.exists():
        return f"Fehler: {p} gibt es nicht."
    if IS_WIN:
        subprocess.Popen(["explorer", f"/select,{p}"])
    else:
        subprocess.Popen(["xdg-open", str(p.parent)])
    return f"Im Explorer gezeigt: {p.name}"


def open_path(path):
    p = user_path(path)
    if not p.exists():
        return f"Fehler: {p} gibt es nicht."
    if IS_WIN:
        os.startfile(str(p))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return f"{p.name} ist offen."


def create(path, kind="file", content=""):
    p = user_path(path)
    err = _guard(p)
    if err:
        return err
    if kind == "folder":
        p.mkdir(parents=True, exist_ok=True)
        return f"Ordner {p.name} ist angelegt ({p})."
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content or "", encoding="utf-8")
    return f"Datei {p.name} ist angelegt ({p})."


def rename(path, new_name):
    p = user_path(path)
    err = _guard(p)
    if err:
        return err
    if not p.exists():
        return f"Fehler: {p} gibt es nicht."
    if any(c in new_name for c in '\\/:*?"<>|'):
        return "Fehler: Der neue Name enthält ungültige Zeichen."
    target = p.with_name(new_name)
    err = _guard(p, target)
    if err:
        return err
    if target.exists():
        return f"Fehler: {new_name} gibt es dort schon."
    p.rename(target)
    return f"Umbenannt in {new_name}."


def _target(src, dst):
    s, d = user_path(src), user_path(dst)
    if d.is_dir():
        d = d / s.name
    return s, d


def move(source, destination):
    s, d = _target(source, destination)
    err = _guard(s, d)
    if err:
        return err
    if not s.exists():
        return f"Fehler: {s} gibt es nicht."
    d.parent.mkdir(parents=True, exist_ok=True)
    if d.exists():
        _trash(d)
    shutil.move(str(s), str(d))
    return f"{s.name} ist jetzt in {d.parent}."


def copy(source, destination):
    s, d = _target(source, destination)
    if not s.exists():
        return f"Fehler: {s} gibt es nicht."
    err = _guard(d)
    if err:
        return err
    d.parent.mkdir(parents=True, exist_ok=True)
    if d.exists():
        _trash(d)
    if s.is_dir():
        shutil.copytree(s, d)
    else:
        shutil.copy2(s, d)
    return f"{s.name} ist nach {d.parent} kopiert."


def _trash(p):
    from send2trash import send2trash
    send2trash(str(p))


def delete(path):
    p = user_path(path)
    err = _guard(p)
    if err:
        return err
    if not p.exists():
        return f"Fehler: {p} gibt es nicht."
    if p == Path.home() or p in [r for r in search_roots()]:
        return "Fehler: Ganze Benutzerordner lösche ich nicht."
    _trash(p)
    return f"{p.name} liegt jetzt im Papierkorb."


TEXT_EXT = {".txt", ".md", ".csv", ".log", ".json", ".py", ".js", ".ts", ".html", ".css", ".xml", ".ini", ".cfg",
            ".yaml", ".yml", ".bat", ".ps1", ".cs", ".java", ".c", ".cpp", ".h", ".lua", ".srt", ".tex", ".rtf", ""}


def read_file(path, max_chars=8000):
    p = user_path(path)
    if not p.is_file():
        return f"Fehler: {p} ist keine Datei oder existiert nicht."
    if p.suffix.lower() not in TEXT_EXT:
        return f"Fehler: {p.suffix}-Dateien kann ich nicht als Text lesen."
    data = p.read_bytes()[:max_chars * 4]
    if b"\x00" in data[:2000]:
        return "Fehler: Das sieht nach einer Binärdatei aus."
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    more = "\n…[gekürzt]" if len(text) > max_chars or p.stat().st_size > len(data) else ""
    return f"Inhalt von {p.name}:\n{text[:max_chars]}{more}"


# --------------------------------------------------------------------------
# Zwischenablage
# --------------------------------------------------------------------------
def clipboard(action, text=""):
    import pyperclip
    if action == "set":
        pyperclip.copy(text or "")
        return "Liegt in der Zwischenablage."
    content = pyperclip.paste() or ""
    return f"Zwischenablage: {content[:4000]}" if content else "Die Zwischenablage ist leer."
