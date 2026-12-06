"""
Handy per ADB (Android Debug Bridge) vom PC steuern – Rechte wie ein Entwickler-Kabel:
WLAN, mobile Daten, Bluetooth, Flugmodus, Screenshot vom Handy, Apps beenden/installieren, Dateien übertragen …

Einrichtung (einmalig): am Handy Entwickleroptionen → "Debugging über WLAN" → "Gerät mit Kopplungscode koppeln",
in Nova ⚙ → "Handy per ADB" IP:Port + Code eintragen → Koppeln → "Rechte aufs Handy übertragen".
Die Android-Werkzeuge (platform-tools, von Google) lädt Nova beim ersten Mal selbst herunter.
"""
import base64
import io
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

IS_WIN = os.name == "nt"
PKG = "de.nova.assistent"
TOOLS_URL = {"nt": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
             "darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
             "linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip"}

DATA = {"dir": Path.home() / ".nova", "serial": "", "log": print}
_lock = threading.Lock()


def setup(data_dir, log=print):
    DATA["dir"] = Path(data_dir)
    DATA["log"] = log


def adb_path():
    exe = "adb.exe" if IS_WIN else "adb"
    own = DATA["dir"] / "platform-tools" / exe
    if own.exists():
        return str(own)
    return shutil.which("adb")


def ensure_adb():
    """adb finden oder die offiziellen platform-tools von Google herunterladen (ca. 7 MB)."""
    p = adb_path()
    if p:
        return p
    import platform
    import httpx
    key = "nt" if IS_WIN else ("darwin" if platform.system() == "Darwin" else "linux")
    DATA["log"]("ADB: lade platform-tools herunter …")
    r = httpx.get(TOOLS_URL[key], follow_redirects=True, timeout=120)
    r.raise_for_status()
    DATA["dir"].mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        z.extractall(DATA["dir"])
    p = adb_path()
    if not p:
        raise RuntimeError("adb nach dem Herunterladen nicht gefunden")
    if not IS_WIN:
        os.chmod(p, 0o755)
    return p


def run(args, timeout=25, serial=None, binary=False, check=False):
    """adb-Befehl ausführen -> (Rückgabecode, Ausgabe)."""
    cmd = [ensure_adb()]
    s = serial if serial is not None else DATA["serial"]
    if s:
        cmd += ["-s", s]
    cmd += list(args)
    kw = {"creationflags": 0x08000000} if IS_WIN else {}          # kein Konsolenfenster
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return 124, b"" if binary else "Zeitüberschreitung"
    out = p.stdout if binary else (p.stdout + p.stderr).decode("utf-8", "replace").strip()
    if check and p.returncode:
        raise RuntimeError(out if not binary else p.stderr.decode("utf-8", "replace"))
    return p.returncode, out


def shell(cmd, timeout=25):
    return run(["shell", cmd], timeout=timeout)


def devices():
    """[{serial, state, model}] – nur bereite Geräte haben state 'device'."""
    code, out = run(["devices", "-l"], serial="")
    res = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and not line.startswith("*"):
            m = re.search(r"model:(\S+)", line)
            res.append({"serial": parts[0], "state": parts[1], "model": (m.group(1).replace("_", " ") if m else "")})
    return res


def mdns():
    """Per WLAN-Debugging gefundene Handys: [(name, typ, ip:port)]."""
    code, out = run(["mdns", "services"], serial="", timeout=8)
    res = []
    for line in out.splitlines():
        m = re.match(r"(\S+)\s+(_adb-tls-(?:connect|pairing)\._tcp)\.?\s+([\d.]+:\d+)", line.strip())
        if m:
            res.append(m.groups())
    return res


def pair(addr, code):
    addr, code = (addr or "").strip(), re.sub(r"\D", "", code or "")
    if not re.match(r"^[\w.-]+:\d+$", addr) or len(code) != 6:
        return False, "Bitte IP:Port aus „Gerät mit Kopplungscode koppeln“ und den 6-stelligen Code eingeben."
    rc, out = run(["pair", addr, code], serial="", timeout=30)
    ok = rc == 0 and "Successfully paired" in out
    if ok:
        time.sleep(1.5)
        connect()
    return ok, ("Gekoppelt." if ok else f"Koppeln fehlgeschlagen: {out[-200:]}")


def connect(addr=None):
    """Verbindung herstellen: angegebene Adresse, sonst per WLAN gefundene oder per USB angeschlossene Handys."""
    with _lock:
        if addr:
            run(["connect", addr.strip()], serial="", timeout=12)
        ready = [d for d in devices() if d["state"] == "device"]
        if not ready:
            for _name, typ, hp in mdns():
                if typ.startswith("_adb-tls-connect"):
                    run(["connect", hp], serial="", timeout=12)
            ready = [d for d in devices() if d["state"] == "device"]
        if not ready:
            DATA["serial"] = ""
            return None
        if DATA["serial"] not in [d["serial"] for d in ready]:
            DATA["serial"] = ready[0]["serial"]
        return next(d for d in ready if d["serial"] == DATA["serial"])


def status():
    try:
        have = bool(adb_path())
        dev = connect() if have else None
    except Exception as e:
        return {"adb": False, "error": str(e)}
    st = {"adb": have, "connected": bool(dev), "device": dev or {}, "error": ""}
    if dev:
        st["app"] = PKG in shell(f"pm list packages {PKG}")[1]
        st["rights"] = st["app"] and "WRITE_SECURE_SETTINGS: granted=true" in shell(f"dumpsys package {PKG}")[1]
        st["android"] = shell("getprop ro.build.version.release")[1]
    return st


def grant_rights():
    """Einmalig alle Rechte vergeben, die sonst nur per Hand (oder gar nicht) gehen. Bleiben nach Neustarts erhalten."""
    dev = connect()
    if not dev:
        return False, "Kein Handy per ADB verbunden."
    if PKG not in shell(f"pm list packages {PKG}")[1]:
        return False, "Die Nova-App ist auf diesem Handy nicht installiert."
    acc = f"{PKG}/{PKG}.NovaAccessService"
    lst = f"{PKG}/{PKG}.NovaNotifyService"
    steps = [
        ("ADB-Rechte (Einstellungen schreiben)", f"pm grant {PKG} android.permission.WRITE_SECURE_SETTINGS"),
        ("Eingeschränkte Einstellungen", f"appops set {PKG} ACCESS_RESTRICTED_SETTINGS allow"),
        ("Kontakte", f"pm grant {PKG} android.permission.READ_CONTACTS"),
        ("Anrufen", f"pm grant {PKG} android.permission.CALL_PHONE"),
        ("Benachrichtigungen zeigen", f"pm grant {PKG} android.permission.POST_NOTIFICATIONS"),
        ("Benachrichtigungen lesen", f"cmd notification allow_listener {lst}"),
        ("Lautlos-Zugriff", f"cmd notification allow_dnd {PKG}"),
        ("Akku nicht einschränken", f"dumpsys deviceidle whitelist +{PKG}"),
        ("Hintergrund erlaubt", f"cmd appops set {PKG} RUN_ANY_IN_BACKGROUND allow"),
        ("Vollbild-Anrufe", f"appops set {PKG} USE_FULL_SCREEN_INTENT allow"),
        ("Über anderen Apps", f"appops set {PKG} SYSTEM_ALERT_WINDOW allow"),
    ]
    report = []
    for label, cmd in steps:
        rc, out = shell(cmd)
        ok = rc == 0 and not re.search(r"Exception|Error|Unknown|not a changeable|usage:", out, re.I)
        report.append(("✓ " if ok else "– ") + label)
    # Bedienhilfe einschalten (ohne die anderen Bedienhilfen zu verlieren)
    cur = shell("settings get secure enabled_accessibility_services")[1].strip()
    cur = "" if cur in ("null", "") else cur
    if acc not in cur.split(":"):
        shell(f"settings put secure enabled_accessibility_services {(cur + ':' if cur else '') + acc}")
    shell("settings put secure accessibility_enabled 1")
    now = shell("settings get secure enabled_accessibility_services")[1]
    report.append(("✓ " if acc in now else "– ") + "Bedienhilfe „Nova“")
    return True, "Rechte übertragen:\n" + "\n".join(report)


# ---------------------------------------------------------------- Werkzeug für die KI
def _onoff(wert):
    w = (wert or "").strip().lower()
    if w in ("aus", "off", "0", "false", "nein", "deaktivieren"):
        return False
    if w in ("an", "ein", "on", "1", "true", "ja", "aktivieren"):
        return True
    return None


def find_package(name):
    """App-Name ('WhatsApp', 'Spotify') -> Paketname."""
    if re.match(r"^[a-z][\w]*(\.[\w]+)+$", name or ""):
        return name
    n = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    known = {"whatsapp": "com.whatsapp", "spotify": "com.spotify.music", "youtube": "com.google.android.youtube",
             "chrome": "com.android.chrome", "instagram": "com.instagram.android", "telegram": "org.telegram.messenger",
             "netflix": "com.netflix.mediaclient", "tiktok": "com.zhiliaoapp.musically", "maps": "com.google.android.apps.maps",
             "googlemaps": "com.google.android.apps.maps", "gmail": "com.google.android.gm", "kamera": "",
             "nova": PKG, "discord": "com.discord", "snapchat": "com.snapchat.android", "facebook": "com.facebook.katana"}
    if known.get(n):
        return known[n]
    pk = [l.removeprefix("package:").strip() for l in shell("pm list packages")[1].splitlines()]
    hits = [p for p in pk if n and n in p.replace(".", "").replace("_", "")]
    hits.sort(key=len)
    return hits[0] if hits else None


ACTIONS = ("status", "verbinden", "wlan", "mobile_daten", "bluetooth", "flugmodus", "standort", "nfc", "hotspot",
           "helligkeit", "auto_helligkeit", "drehen", "energiesparen", "nicht_stoeren", "bildschirm_an", "sperren",
           "screenshot", "ziehen", "app_starten", "app_beenden", "app_deinstallieren", "apk_installieren", "datei_senden",
           "datei_holen", "tippen", "wischen", "text", "taste", "akku", "shell")
RISKY = {"app_deinstallieren", "apk_installieren", "shell"}


def tool(aktion, wert=None, ziel=None, x=None, y=None, x2=None, y2=None, befehl=None, erklaerung=None):
    if aktion == "verbinden":
        dev = connect(ziel)
        return f"Verbunden mit {dev['model'] or dev['serial']}." if dev else not_connected()
    try:
        dev = connect()
    except Exception as e:
        return f"Fehler: ADB nicht verfügbar ({e})."
    if not dev:
        return not_connected()
    if aktion == "status":
        st = status()
        return (f"Per ADB verbunden: {dev['model'] or dev['serial']} (Android {st.get('android')}). "
                f"Nova-App {'mit' if st.get('rights') else 'ohne'} ADB-Rechte.")
    on = _onoff(wert)
    sw = lambda a, b: a if on else b                       # noqa: E731
    if aktion in ("wlan", "mobile_daten", "bluetooth", "flugmodus", "nfc") and on is None:
        return "Fehler: wert = an oder aus."
    cmds = {
        "wlan": lambda: [f"svc wifi {sw('enable', 'disable')}", f"cmd wifi set-wifi-enabled {sw('enabled', 'disabled')}"],
        "mobile_daten": lambda: [f"svc data {sw('enable', 'disable')}"],
        "bluetooth": lambda: [f"svc bluetooth {sw('enable', 'disable')}", f"cmd bluetooth_manager {sw('enable', 'disable')}"],
        "flugmodus": lambda: [f"cmd connectivity airplane-mode {sw('enable', 'disable')}",
                             f"settings put global airplane_mode_on {sw('1', '0')}"],
        "nfc": lambda: [f"svc nfc {sw('enable', 'disable')}"],
        "standort": lambda: [f"cmd location set-location-enabled {sw('true', 'false')}",
                            f"settings put secure location_mode {sw('3', '0')}"],
        "hotspot": lambda: [f"cmd wifi {'start-softap NovaHotspot wpa2 ' + (ziel or 'nova12345') if on else 'stop-softap'}"],
        "energiesparen": lambda: [f"cmd power set-mode {sw('1', '0')}", f"settings put global low_power {sw('1', '0')}"],
        "nicht_stoeren": lambda: [f"cmd notification set_dnd {sw('priority', 'off')}"],
        "auto_helligkeit": lambda: [f"settings put system screen_brightness_mode {sw('1', '0')}"],
        "drehen": lambda: [f"settings put system accelerometer_rotation {sw('1', '0')}"],
        "bildschirm_an": lambda: ["input keyevent KEYCODE_WAKEUP"],
        "sperren": lambda: ["input keyevent KEYCODE_SLEEP"],
    }
    labels = {"wlan": "WLAN", "mobile_daten": "Mobile Daten", "bluetooth": "Bluetooth", "flugmodus": "Flugmodus",
              "nfc": "NFC", "standort": "Standort", "hotspot": "Hotspot", "energiesparen": "Energiesparmodus",
              "nicht_stoeren": "Nicht stören", "auto_helligkeit": "Automatische Helligkeit", "drehen": "Automatisch drehen"}
    if aktion in cmds:
        if aktion in labels and on is None:
            return "Fehler: wert = an oder aus."
        last = ""
        for c in cmds[aktion]():
            rc, last = shell(c)
            if rc == 0 and not re.search(r"Exception|Unknown|usage|not found|Error", last, re.I):
                break
        else:
            return f"Das hat nicht geklappt: {last[-200:]}"
        if aktion in labels:
            return f"{labels[aktion]} {'an' if on else 'aus'}."
        return {"bildschirm_an": "Bildschirm ist an.", "sperren": "Handy gesperrt."}[aktion]
    if aktion == "helligkeit":
        try:
            v = max(0, min(100, int(float(wert))))
        except (TypeError, ValueError):
            return "Fehler: wert = 0 bis 100."
        shell("settings put system screen_brightness_mode 0")
        shell(f"settings put system screen_brightness {round(v * 2.55)}")
        return f"Helligkeit {v} %."
    if aktion == "akku":
        out = shell("dumpsys battery")[1]
        lvl = re.search(r"level: (\d+)", out)
        ac = re.search(r"(AC|USB|Wireless) powered: true", out)
        tmp = re.search(r"temperature: (\d+)", out)
        return (f"Akku {lvl.group(1) if lvl else '?'} %" + (", lädt" if ac else "")
                + (f", {int(tmp.group(1)) / 10:.0f} °C" if tmp else "") + ".")
    if aktion == "screenshot":
        rc, png = run(["exec-out", "screencap", "-p"], binary=True, timeout=20)
        if rc or not png.startswith(b"\x89PNG"):
            return "Fehler: Screenshot vom Handy hat nicht geklappt."
        from PIL import Image
        img = Image.open(io.BytesIO(png)).convert("RGB")
        w, h = img.size
        scale = max(1.0, h / 1400)
        if scale > 1:
            img = img.resize((round(w / scale), round(h / scale)))
        DATA["shot_scale"] = scale
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        return [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(buf.getvalue()).decode()}},
                {"type": "text", "text": f"Handy-Screenshot {img.size[0]}x{img.size[1]} (Handy {w}x{h}). "
                                         "Zum Tippen: handy_adb tippen mit x/y aus diesem Bild."}]
    if aktion == "ziehen":                               # gedrückt halten und ziehen (Android 11+: draganddrop)
        k = DATA.get("shot_scale", 1.0)
        try:
            X, Y, X2, Y2 = (round(float(v) * k) for v in (x, y, x2, y2))
        except (TypeError, ValueError):
            return "Fehler: x, y (Start) und x2, y2 (Ziel) aus dem Handy-Screenshot angeben."
        rc, out = shell(f"input draganddrop {X} {Y} {X2} {Y2} 1500")
        if rc or re.search(r"Unknown|usage|Error", out, re.I):
            shell(f"input swipe {X} {Y} {X} {Y} 1000")       # ältere Android-Versionen: lange drücken …
            shell(f"input swipe {X} {Y} {X2} {Y2} 1200")     # … dann ziehen
        return f"Gezogen von {X},{Y} nach {X2},{Y2}."
    if aktion in ("tippen", "wischen"):
        k = DATA.get("shot_scale", 1.0)
        try:
            X, Y = round(float(x) * k), round(float(y) * k)
            if aktion == "tippen":
                shell(f"input tap {X} {Y}")
                return f"Getippt bei {X},{Y}."
            shell(f"input swipe {X} {Y} {round(float(x2) * k)} {round(float(y2) * k)} 300")
            return "Gewischt."
        except (TypeError, ValueError):
            return "Fehler: x und y (bei wischen auch x2, y2) angeben."
    if aktion == "text":
        t = (wert or ziel or "")
        if not t:
            return "Fehler: wert = Text."
        esc = re.sub(r"([\\\"'`$&|;<>()*?!#~ ])", lambda m: "%s" if m.group(1) == " " else "\\" + m.group(1), t)
        shell(f"input text {esc}")
        return "Text eingegeben."
    if aktion == "taste":
        keys = {"zurueck": "BACK", "zurück": "BACK", "home": "HOME", "apps": "APP_SWITCH", "letzte apps": "APP_SWITCH",
                "enter": "ENTER", "lauter": "VOLUME_UP", "leiser": "VOLUME_DOWN", "stumm": "VOLUME_MUTE",
                "play": "MEDIA_PLAY_PAUSE", "pause": "MEDIA_PLAY_PAUSE", "weiter": "MEDIA_NEXT", "naechstes": "MEDIA_NEXT",
                "vorheriges": "MEDIA_PREVIOUS", "power": "POWER", "kamera": "CAMERA", "suche": "SEARCH"}
        k = keys.get((wert or "").lower())
        if not k:
            return f"Fehler: Unbekannte Taste. Möglich: {', '.join(sorted(set(keys)))}."
        shell(f"input keyevent KEYCODE_{k}")
        return "Gedrückt."
    if aktion in ("app_starten", "app_beenden", "app_deinstallieren"):
        pkg = find_package(ziel or wert)
        if not pkg:
            return f"Fehler: App „{ziel or wert}“ nicht gefunden."
        if aktion == "app_starten":
            rc, out = shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1")
            return f"{pkg} gestartet." if rc == 0 and "No activities" not in out else f"Fehler: {pkg} ließ sich nicht starten."
        if aktion == "app_beenden":
            shell(f"am force-stop {pkg}")
            return f"{pkg} beendet."
        if pkg == PKG:
            return "Nova deinstalliert sich nicht selbst."
        rc, out = run(["uninstall", pkg], timeout=60)
        return f"{pkg} deinstalliert." if "Success" in out else f"Fehler: {out[-200:]}"
    if aktion == "apk_installieren":
        p = Path(os.path.expanduser(ziel or wert or ""))
        if not p.is_file() or p.suffix.lower() != ".apk":
            return "Fehler: ziel = Pfad zu einer .apk-Datei auf dem PC."
        rc, out = run(["install", "-r", str(p)], timeout=240)
        return "Installiert." if "Success" in out else f"Fehler: {out[-300:]}"
    if aktion == "datei_senden":
        p = Path(os.path.expanduser(ziel or ""))
        if not p.exists():
            return "Fehler: ziel = Datei auf dem PC."
        dest = wert or "/sdcard/Download/"
        rc, out = run(["push", str(p), dest], timeout=600)
        if rc == 0:
            shell(f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{dest.rstrip('/')}/{p.name}")
        return f"{p.name} liegt auf dem Handy in {dest}." if rc == 0 else f"Fehler: {out[-200:]}"
    if aktion == "datei_holen":
        src = ziel or ""
        if not src:
            return "Fehler: ziel = Pfad auf dem Handy (z. B. /sdcard/DCIM/Camera/ – leer lassen zeigt Ordner nicht)."
        if not src.startswith("/"):
            src = "/sdcard/" + src
        dest = Path.home() / "Downloads" / "Vom Handy"
        dest.mkdir(parents=True, exist_ok=True)
        rc, out = run(["pull", src, str(dest)], timeout=900)
        return f"Gespeichert in {dest}." if rc == 0 else f"Fehler: {out[-200:]}"
    if aktion == "shell":
        if not befehl:
            return "Fehler: befehl fehlt."
        rc, out = shell(befehl, timeout=60)
        return (out or "(keine Ausgabe)")[-3000:]
    return f"Fehler: Unbekannte Aktion '{aktion}'. Möglich: {', '.join(ACTIONS)}."


def not_connected():
    return ("Das Handy ist gerade nicht per ADB verbunden. Am Handy: Entwickleroptionen → „Debugging über WLAN“ "
            "einschalten (selbes WLAN wie der PC) oder per USB-Kabel anschließen. Einrichten: Nova ⚙ → „Handy per ADB“.")
