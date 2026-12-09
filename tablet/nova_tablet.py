"""Nova-Tablet: ein (altes) Android-Tablet per USB prüfen, abspecken und zum Nova-Terminal machen.

Läuft am PC (Windows/Linux/macOS), braucht nur Python 3. Fehlt adb, wird es von Google geladen.
Auf dem Tablet vorher: Einstellungen -> Über das Tablet -> 7x auf "Build-Nummer" tippen,
dann Entwickleroptionen -> "USB-Debugging" an, Tablet per USB anstecken, Abfrage am Tablet erlauben.

  python nova_tablet.py pruefen        nur lesen: Modell, Android-Version, Speicher, Apps -> Bericht
  python nova_tablet.py abspecken      zeigt, was abgeschaltet würde (ändert nichts)
  python nova_tablet.py abspecken --ja schaltet es wirklich ab (Liste wird gesichert)
  python nova_tablet.py zurueck        schaltet alles Abgeschaltete wieder ein
  python nova_tablet.py installieren   App "Nova Tablet" (NovaTablet.apk, neueste von GitHub oder --apk DATEI) installieren
  python nova_tablet.py ets2           Lkw-Telemetrie-Plugin in Euro Truck Simulator 2 / ATS kopieren
  python nova_tablet.py karte ORDNER   mit ts-map erzeugte Straßenkarte (Tiles + TileMapInfo.json) übernehmen
  python nova_tablet.py einrichten     App "Nova Tablet" installieren (falls nötig), per USB-Kabel mit Nova
                                       koppeln und starten (--wlan: zusätzlich per WLAN, --nur-usb: nur Kabel)
  python nova_tablet.py tsw-scan       im Führerstand von Train Sim World: alle Datenpunkte des Spiels in eine
                                       Textdatei schreiben (für den Fahrplan-Bildschirm)
  python nova_tablet.py tsw-scan --strecke   nur Streckendaten, 90 s lang alle 5 s (beim Zufahren auf einen Halt)
  python nova_tablet.py tsw-scan --fahrgast  Fahrgast-Infos des Zugs suchen (Fahrziel, nächster Halt, Zugnummer),
                                       am besten während einer Fahrt mit Halten (z. B. im ICE), 3 Minuten
  python nova_tablet.py uhr --koppeln IP:PORT CODE   Uhr einmalig koppeln (Wear OS: Debugging über WLAN -> "Mit Code koppeln")
  python nova_tablet.py uhr --ip IP:PORT     Nova-App auf der Uhr installieren/aktualisieren (neueste NovaWatch.apk);
                                       danach reicht "python nova_tablet.py uhr" (letzte Adresse wird gemerkt)

Abschalten heißt "pm disable-user": nichts wird gelöscht, alles lässt sich mit "zurueck" oder einem
Zurücksetzen auf Werkseinstellungen wiederherstellen. Root oder Bootloader werden nicht angefasst.
"""
import argparse, io, json, os, platform, shutil, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# adb in den Nova-Datenordner legen, damit Nova am PC die USB-Verbindung selbst halten kann
NOVA_DATA = Path(os.environ.get("APPDATA", Path.home())) / "Nova"
TOOLS = (NOVA_DATA if NOVA_DATA.is_dir() else HERE) / "platform-tools"
BACKUP = HERE / "abgeschaltet.json"
REPO = "businessheavenlybloodwolf-netizen/Nova"

# Diese Pakete NIE abschalten: System, Tastatur, WebView (Nova läuft darin), Spracherkennung/-ausgabe.
SCHUTZ = (
    "android", "com.android.systemui", "com.android.settings", "com.android.phone",
    "com.android.providers.", "com.android.packageinstaller", "com.google.android.packageinstaller",
    "com.android.inputmethod", "com.google.android.inputmethod", "com.samsung.android.honeyboard",
    "com.sec.android.inputmethod", "com.android.webview", "com.google.android.webview",
    "com.android.chrome",                       # Android 7-9: Chrome IST die WebView
    "com.google.android.googlequicksearchbox",  # Google-Spracherkennung (Mikrofon in Nova)
    "com.google.android.tts", "com.svox.pico",  # Sprachausgabe
    "com.google.android.gms", "com.google.android.gsf", "com.android.vending",
    "com.android.shell", "com.android.keychain", "com.android.certinstaller",
    "com.android.externalstorage", "com.android.documentsui", "com.android.bluetooth",
    "com.android.wifi", "com.android.server.", "com.android.location", "com.android.launcher",
    "com.android.nfc", "com.android.defcontainer", "de.nova.assistent", "de.nova.tablet",
    # Android Go: Google Go und Assistant Go können die Spracherkennung liefern
    "com.google.android.apps.searchlite", "com.google.android.apps.assistant",
)

# Bekannter Ballast (Google-Apps, Herstellerbeigaben, Werbe-Apps). Nur was installiert ist, wird angezeigt.
BALLAST = (
    "com.google.android.youtube", "com.google.android.apps.youtube.music", "com.google.android.music",
    "com.google.android.videos", "com.google.android.apps.photos", "com.google.android.apps.docs",
    "com.google.android.apps.docs.editors.docs", "com.google.android.apps.docs.editors.sheets",
    "com.google.android.apps.docs.editors.slides", "com.google.android.apps.maps", "com.google.android.gm",
    "com.google.android.talk", "com.google.android.apps.plus", "com.google.android.play.games",
    "com.google.android.apps.books", "com.google.android.apps.magazines", "com.google.android.apps.tachyon",
    "com.google.android.apps.meetings", "com.google.android.keep", "com.google.android.calendar",
    "com.google.android.apps.fitness", "com.google.android.apps.walletnfcrel", "com.google.android.feedback",
    "com.google.android.apps.subscriptions.red", "com.google.android.apps.podcasts",
    "com.android.email", "com.android.browser", "com.android.calendar", "com.android.gallery3d",
    "com.android.music", "com.android.musicfx", "com.android.dreams.basic", "com.android.dreams.phototable",
    "com.android.galaxy4", "com.android.noisefield", "com.android.phasebeam", "com.android.wallpaper.livepicker",
    "com.android.magicsmoke", "com.android.musicvis", "com.android.printspooler", "com.android.bips",
    "com.facebook.katana", "com.facebook.system", "com.facebook.appmanager", "com.facebook.services",
    "flipboard.app", "flipboard.boxer.app", "com.microsoft.skydrive", "com.microsoft.office.officehubrow",
    "com.skype.raider", "com.netflix.mediaclient", "com.netflix.partner.activation", "com.spotify.music",
    "com.amazon.mShop.android.shopping", "com.amazon.kindle", "com.dropbox.android", "com.evernote",
    "com.sec.android.app.sbrowser", "com.samsung.android.app.memo", "com.samsung.android.email.provider",
    "com.sec.android.app.music", "com.sec.android.app.videoplayer", "com.samsung.android.video",
    "com.samsung.android.app.galaxyfinder", "com.samsung.android.bixby.agent", "com.samsung.android.app.spage",
    "com.samsung.android.game.gamehome", "com.samsung.android.game.gametools", "com.sec.android.app.samsungapps",
    "com.samsung.android.themestore", "com.samsung.android.app.watchmanager", "com.sec.android.widgetapp.samsungapps",
    "com.samsung.android.scloud", "com.sec.android.app.kidshome", "com.samsung.android.kidsinstaller",
    "com.sec.android.easyMover", "com.samsung.android.voc", "com.samsung.android.app.tips",
    "com.lenovo.leos.appstore", "com.lenovo.ue.device", "com.lenovo.lsf.user", "com.lenovo.calendar",
    "com.huawei.appmarket", "com.huawei.himovie", "com.huawei.music", "com.huawei.hifolder",
    "com.huawei.gameassistant", "com.huawei.browser", "com.huawei.health",
    "com.amazon.venezia", "com.amazon.avod.thirdpartyclient", "com.amazon.mp3", "com.audible.application",
    # Android Go: die "Go"-Fassungen der Google-Apps
    "com.google.android.apps.youtube.mango", "com.google.android.apps.mapslite", "com.google.android.apps.navlite",
    "com.google.android.gm.lite", "com.google.android.apps.photosgo", "com.google.android.apps.youtube.kids",
    "com.google.android.apps.kids.home", "com.google.android.apps.wellbeing",
)


def dienst_pakete():
    """Pakete, die gerade Spracherkennung, Sprachausgabe oder WebView liefern – die werden nie abgeschaltet."""
    pk = set()
    for action in ("android.speech.RecognitionService", "android.intent.action.TTS_SERVICE"):
        out = sh(f"cmd package query-services --brief -a {action} 2>/dev/null")
        for line in out.splitlines():
            line = line.strip()
            if "/" in line and " " not in line:
                pk.add(line.split("/")[0])
    m = sh("dumpsys webviewupdate 2>/dev/null | grep -i 'current webview package'")
    for w in m.replace("(", " ").replace(",", " ").split():
        if w.count(".") >= 2 and not w.endswith("."):
            pk.add(w)
    return pk


def ist_go():
    return prop("ro.config.low_ram") == "true"


def adb_pfad():
    exe = "adb.exe" if os.name == "nt" else "adb"
    for p in (TOOLS / exe, shutil.which("adb")):
        if p and Path(p).exists():
            return str(p)
    sysname = {"Windows": "windows", "Darwin": "darwin"}.get(platform.system(), "linux")
    url = f"https://dl.google.com/android/repository/platform-tools-latest-{sysname}.zip"
    print("adb fehlt – lade Android platform-tools von Google ...")
    data = urllib.request.urlopen(url, timeout=120).read()
    zipfile.ZipFile(io.BytesIO(data)).extractall(TOOLS.parent)
    p = TOOLS / exe
    if os.name != "nt":
        p.chmod(0o755)
    return str(p)


ADB = None


def adb(*args, check=False):
    r = subprocess.run([ADB, *args], capture_output=True, text=True, errors="replace")
    if check and r.returncode:
        sys.exit(f"adb {' '.join(args)} fehlgeschlagen:\n{r.stdout}{r.stderr}")
    return (r.stdout + r.stderr).strip()


def sh(cmd):
    return adb("shell", cmd)


def verbinden():
    global ADB
    ADB = adb_pfad()
    adb("start-server")
    for _ in range(30):
        geraete = [l.split() for l in adb("devices").splitlines()[1:] if l.strip()]
        if any(len(g) > 1 and g[1] == "device" for g in geraete):
            return
        if any(len(g) > 1 and g[1] == "unauthorized" for g in geraete):
            print("Am Tablet die Frage 'USB-Debugging zulassen?' mit OK bestätigen ...")
        elif not geraete:
            print("Kein Tablet gefunden – USB-Kabel stecken und USB-Debugging einschalten ...")
        time.sleep(2)
    sys.exit("Kein Tablet verbunden.")


def prop(name):
    return sh(f"getprop {name}")


def sdk():
    try:
        return int(prop("ro.build.version.sdk"))
    except ValueError:
        return 0


def pakete(flag=""):
    return sorted(l[8:] for l in sh(f"pm list packages {flag}").splitlines() if l.startswith("package:"))


DIENSTE = set()                                   # wird beim Abspecken vom Tablet gelesen


def geschuetzt(p):
    return p in DIENSTE or any(p == s or (s.endswith(".") and p.startswith(s)) for s in SCHUTZ)


def pruefen(_):
    verbinden()
    DIENSTE.update(dienst_pakete())
    s = sdk()
    mem = sh("cat /proc/meminfo").splitlines()[:2]
    info = {
        "Hersteller": prop("ro.product.manufacturer"), "Modell": prop("ro.product.model"),
        "Gerätename": prop("ro.product.device"), "Android": prop("ro.build.version.release"), "SDK": s,
        "Prozessor": prop("ro.product.cpu.abi"), "Kerne": sh("nproc 2>/dev/null || ls -d /sys/devices/system/cpu/cpu[0-9]* | wc -l"),
        "RAM (gesamt / frei)": " / ".join(m.split(":", 1)[1].strip() for m in mem if ":" in m),
        "Speicher /data": sh("df /data | tail -1"), "Bildschirm": sh("wm size 2>/dev/null"),
        "WebView": sh("dumpsys webviewupdate 2>/dev/null | grep -i 'current webview package' ") or "unbekannt",
        "Bootloader entsperrbar (OEM)": prop("sys.oem_unlock_allowed") or prop("ro.oem_unlock_supported") or "unbekannt",
        "Root": "ja" if "uid=0" in sh("su -c id 2>/dev/null") else "nein",
        "Android Go (wenig RAM)": "ja" if ist_go() else "nein",
        "Spracherkennung/-ausgabe von": ", ".join(sorted(dienst_pakete())) or "nichts gefunden",
    }
    alle, dritt = pakete(), set(pakete("-3"))
    ballast = [p for p in alle if p in BALLAST]
    print("\n=== Tablet ===")
    for k, v in info.items():
        print(f"{k:30} {v}")
    print("\n=== Was geht damit ===")
    if s >= 24:
        print("Android 7+: App 'Nova Tablet' per USB läuft. Abspecken reicht.")
    elif s >= 21:
        print("Android 5/6: App 'Nova Tablet' per USB läuft. Abspecken macht es flüssiger.")
    else:
        print("Android 4.x oder älter: keine USB-Verbindung möglich (adb reverse erst ab Android 5)"
              " -> hier hilft ein neueres System (Custom-ROM, je nach Modell).")
    if ist_go():
        print("Android Go: läuft. Wenig Arbeitsspeicher -> 'abspecken --ja' lohnt sich hier besonders,"
              " und Nova am besten als Startbildschirm wählen (dann läuft kaum etwas anderes).")
        if not any("speech" in x or "searchlite" in x or "quicksearch" in x or "assistant" in x
                   for x in dienst_pakete()):
            print("  Keine Spracherkennung auf dem Tablet gefunden: Das Mikrofon am Tablet fehlt dann."
                  " Sprechen geht trotzdem über das PC-Mikrofon, das Tablet macht mit.")
    print(f"\n{len(alle)} Apps, davon {len(dritt)} selbst installiert, {len(ballast)} bekannter Ballast.")
    bericht = HERE / f"bericht_{info['Modell'].replace(' ', '_') or 'tablet'}.json"
    bericht.write_text(json.dumps({"info": info, "apps": alle, "selbst_installiert": sorted(dritt),
                                   "ballast": ballast}, indent=1, ensure_ascii=False), encoding="utf-8")
    print("Bericht:", bericht)


def abspecken(a):
    verbinden()
    DIENSTE.update(dienst_pakete())
    if DIENSTE:
        print("Geschützt (Sprache/WebView):", ", ".join(sorted(DIENSTE)))
    an = set(pakete("-e"))
    weg = [p for p in BALLAST if p in an and not geschuetzt(p)]
    weg += [p for p in (a.extra or []) if p in an and not geschuetzt(p) and p not in weg]
    print(f"{len(weg)} Apps würden abgeschaltet:")
    for p in weg:
        print("  -", p)
    tempo = {"window_animation_scale": "0.5", "transition_animation_scale": "0.5", "animator_duration_scale": "0.5"}
    print("Außerdem: Animationen auf halbe Zeit, Bildschirm bleibt beim Laden an.")
    if not a.ja:
        print("\nNichts geändert. Mit --ja wirklich abschalten.")
        return
    alt = json.loads(BACKUP.read_text()) if BACKUP.exists() else []
    disable = "pm disable-user --user 0" if sdk() >= 17 else "pm disable"
    for p in weg:
        out = sh(f"{disable} {p}")
        ok = "disabled" in out.lower()
        print(("  ok   " if ok else "  FEHLER ") + p + ("" if ok else f"  ({out})"))
        if ok and p not in alt:
            alt.append(p)
    BACKUP.write_text(json.dumps(alt, indent=1))
    for k, v in tempo.items():
        sh(f"settings put global {k} {v}")
    sh("settings put global stay_on_while_plugged_in 3")
    print(f"\nFertig. Gesichert in {BACKUP.name} – 'zurueck' schaltet alles wieder ein. Tablet neu starten empfohlen.")


def zurueck(_):
    verbinden()
    if not BACKUP.exists():
        sys.exit("Keine Sicherung gefunden – nichts zu tun.")
    for p in json.loads(BACKUP.read_text()):
        print(p, sh(f"pm enable {p}"))
    for k in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
        sh(f"settings put global {k} 1")
    BACKUP.rename(BACKUP.with_suffix(".zurueckgesetzt.json"))
    print("Alles wieder eingeschaltet.")


APP = "de.nova.tablet"


def release_download(name):
    """Datei aus dem neuesten Nova-Release laden -> Pfad (liegt dann neben diesem Skript)."""
    rel = json.load(urllib.request.urlopen(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=30))
    url = next((x["browser_download_url"] for x in rel["assets"] if x["name"] == name), None)
    if not url:
        sys.exit(f"Im neuesten Release ({rel.get('tag_name')}) ist keine {name}.")
    dst = HERE / name
    print("Lade", name, rel["tag_name"], "...")
    dst.write_bytes(urllib.request.urlopen(url, timeout=300).read())
    return dst


def app_installiert():
    return f"package:{APP}" in sh(f"pm list packages {APP}")


def app_installieren(apk=None):
    apk = Path(apk) if apk else release_download("NovaTablet.apk")
    out = adb("install", "-r", str(apk))
    print(out)
    if "Success" not in out:
        sys.exit("Installation fehlgeschlagen. Am Tablet evtl. 'Unbekannte Quellen' bzw. 'Über USB installieren' erlauben.")


def installieren(a):
    verbinden()
    app_installieren(a.apk)
    print(sh(f"monkey -p {APP} -c android.intent.category.LAUNCHER 1"))
    print("Installiert. Jetzt mit Nova koppeln: python nova_tablet.py einrichten")


UHR_DATEI = HERE / "uhr_adresse.txt"


def uhr(a):
    """Nova-App auf der Wear-OS-Uhr installieren oder aktualisieren – per ADB über WLAN."""
    global ADB
    ADB = adb_pfad()
    adb("start-server")
    if a.koppeln:
        ziel, code = a.koppeln
        print(f"Kopple mit {ziel} ...")
        out = adb("pair", ziel, code)
        print(out)
        if "Successfully" not in out:
            sys.exit("Koppeln fehlgeschlagen. Auf der Uhr: Entwickleroptionen -> Debugging über WLAN -> "
                     "\"Neues Gerät koppeln\" – dort stehen IP:Port und der Code (der Port ist ein anderer als beim Verbinden).")
    ip = a.ip or (UHR_DATEI.read_text().strip() if UHR_DATEI.exists() else "")
    if ip:
        out = adb("connect", ip)
        print(out)
        if "connected" in out and "cannot" not in out and "failed" not in out:
            UHR_DATEI.write_text(ip)
    uhren = []
    for l in adb("devices").splitlines()[1:]:
        g = l.split()
        if len(g) > 1 and g[1] == "device" and "watch" in adb("-s", g[0], "shell", "getprop ro.build.characteristics"):
            uhren.append(g[0])
    if not uhren:
        sys.exit("Keine Uhr verbunden. Auf der Uhr: Entwickleroptionen -> \"ADB-Debugging\" und \"Debugging über WLAN\" an, "
                 "dort steht IP:Port. Dann: python nova_tablet.py uhr --ip IP:PORT\n"
                 "Beim ersten Mal vorher koppeln: python nova_tablet.py uhr --koppeln IP:PORT CODE")
    apk = Path(a.apk) if a.apk else release_download("NovaWatch.apk")
    for u in uhren:
        vorher = adb("-s", u, "shell", "dumpsys package de.nova.assistent | grep versionName").replace("versionName=", "").strip()
        print(f"Installiere auf {u} (bisher: {vorher or 'nicht installiert'}) ...")
        out = adb("-s", u, "install", "-r", str(apk))
        print(out)
        if "Success" not in out:
            if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in out:
                sys.exit("Die Uhr-App auf der Uhr hat eine andere Signatur. Einmal auf der Uhr deinstallieren "
                         "(Einstellungen -> Apps -> Nova), dann nochmal.")
            sys.exit("Installation fehlgeschlagen.")
        jetzt = adb("-s", u, "shell", "dumpsys package de.nova.assistent | grep versionName").replace("versionName=", "").strip()
        print(f"Fertig: Nova auf der Uhr ist jetzt Version {jetzt}.")


def einrichten(a):
    """USB-Zugang in Nova einschalten, Port übers Kabel durchreichen, App 'Nova Tablet' koppeln und starten."""
    verbinden()                                   # lädt adb bei Bedarf in den Nova-Datenordner
    if 0 < sdk() < 21:
        print("ACHTUNG: Android", prop("ro.build.version.release"), "kann keine Verbindung per 'adb reverse' "
              "(erst ab Android 5). Hier hilft nur ein neueres System auf dem Tablet.")
    nova = a.nova.rstrip("/")
    try:
        body = {} if a.wlan is None else {"wlan": a.wlan}
        r = urllib.request.Request(nova + "/tablet/enable", data=json.dumps(body).encode(), method="POST",
                                   headers={"Content-Type": "application/json"})
        info = json.load(urllib.request.urlopen(r, timeout=20))
    except Exception as e:
        sys.exit(f"Nova am PC nicht erreichbar ({e}). Nova starten und nochmal versuchen.")
    if info.get("error"):
        sys.exit("Nova konnte den USB-Zugang nicht öffnen: " + info["error"])
    port = info["port"]
    out = adb("reverse", f"tcp:{port}", f"tcp:{port}")          # Nova macht das danach selbst weiter
    if "error" in out.lower():
        sys.exit("adb reverse fehlgeschlagen: " + out)
    sh("settings put global stay_on_while_plugged_in 3")        # Bildschirm bleibt am Kabel an
    if a.browser:
        print(sh(f"am start -a android.intent.action.VIEW -d '{info['url']}'"))
    else:
        if a.apk or not app_installiert():
            app_installieren(a.apk)
        if sdk() >= 23:                                         # Mikrofon gleich erlauben (Spracheingabe)
            sh(f"pm grant {APP} android.permission.RECORD_AUDIO")
        extra = "|".join(info.get("urls", [])[1:])
        extra = f" --es urls '{extra}'" if extra else ""
        print(sh(f"am start -n {APP}/.MainActivity -a {APP}.PAIR --es url '{info['url']}'{extra}"))
    w = info.get("wlan") or {}
    print(f"Fertig: Das Tablet redet per USB mit Nova (Port {port}).")
    if w.get("running"):
        print(f"WLAN ist an (Port {w.get('port')}):")
        if w.get("lan_ip"):
            print(f"  PC im WLAN: {w['lan_ip']} (bekommt der PC eine neue IP, sucht die App ihn selbst)")
        print("  Tablet und PC müssen im selben WLAN/Netz sein. Ohne Kabel nimmt die App automatisch das WLAN.")
        print("  Windows fragt evtl. einmal nach der Firewall: für Nova 'Zugriff zulassen' (private Netzwerke).")
    elif w.get("enabled") and w.get("error"):
        print("WLAN konnte nicht starten:", w["error"])
    else:
        print("Nur per USB. WLAN dazuschalten: python nova_tablet.py einrichten --wlan")
    if not a.browser:
        print("Tipp: Drückt man am Tablet die Home-Taste, kann man 'Nova Tablet' als Startbildschirm wählen ('Immer').")
        print("      Dann startet Nova nach jedem Einschalten von selbst.")


# ---- Euro Truck Simulator 2 / American Truck Simulator ----
GAMES = {"ets2": "Euro Truck Simulator 2", "ats": "American Truck Simulator"}


def steam_libraries():
    """Alle Steam-Bibliotheken (Windows: Registry + libraryfolders.vdf)."""
    roots = []
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
        except OSError:
            pass
        roots += [Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"]
    else:
        roots += [Path.home() / ".steam/steam", Path.home() / ".local/share/Steam"]
    libs = []
    for r in roots:
        vdf = r / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            import re as _re
            libs += [Path(m.replace("\\\\", "\\")) for m in _re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(errors="replace"))]
        libs.append(r)
    out = []
    for l in libs:
        if l not in out and (l / "steamapps").is_dir():
            out.append(l)
    return out


def find_games(extra=None):
    """{"ets2": Ordner, "ats": Ordner} – automatisch über Steam oder aus --pfad."""
    if extra:
        c = Path(extra)
        if not (c / "bin" / "win_x64").is_dir():
            sys.exit(f"{c} sieht nicht wie ein Truck-Simulator-Ordner aus (bin\\win_x64 fehlt).")
        return {"ats" if "american" in str(c).lower() else "ets2": c}
    found = {}
    for key, name in GAMES.items():
        for lib in steam_libraries():
            c = lib / "steamapps" / "common" / name
            if (c / "bin" / "win_x64").is_dir():
                found[key] = c
                break
    return found


def release_asset(name):
    rel = json.load(urllib.request.urlopen(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=30))
    url = next((x["browser_download_url"] for x in rel["assets"] if x["name"] == name), None)
    if not url:
        sys.exit(f"Im neuesten Nova-Release ({rel['tag_name']}) ist keine {name}.")
    return urllib.request.urlopen(url, timeout=120).read(), rel["tag_name"]


def ets2(a):
    """Telemetrie-Plugin (scs-telemetry.dll, MIT) nach <Spiel>/bin/win_x64/plugins kopieren."""
    games = find_games(a.pfad)
    if not games:
        sys.exit("Euro Truck Simulator 2 / American Truck Simulator nicht gefunden. Mit --pfad den Spielordner angeben.")
    dll = Path(a.dll).read_bytes() if a.dll else None
    tag = "eigene Datei"
    if dll is None:
        dll, tag = release_asset("scs-telemetry.dll")
    for key, root in games.items():
        plugins = root / "bin" / "win_x64" / "plugins"
        plugins.mkdir(parents=True, exist_ok=True)
        try:
            (plugins / "scs-telemetry.dll").write_bytes(dll)
        except PermissionError:
            print(f"{GAMES[key]}: Spiel läuft gerade – bitte beenden und nochmal versuchen.")
            continue
        print(f"{GAMES[key]}: Plugin ({tag}) kopiert nach {plugins}")
    print("Beim nächsten Spielstart fragt das Spiel 'SDK aktiviert' – mit OK bestätigen.")
    print("Entfernen: einfach die Datei scs-telemetry.dll im plugins-Ordner löschen.")


def karte(a):
    """ts-map-Export übernehmen: ORDNER mit Tiles/{z}/{x}/{y}.png und TileMapInfo.json."""
    src = Path(a.ordner)
    info = next((p for p in (src / "TileMapInfo.json", src / "Tiles" / "TileMapInfo.json", src / "tiles" / "TileMapInfo.json") if p.is_file()), None)
    tiles = next((p for p in (src / "Tiles", src / "tiles") if p.is_dir()), None)
    if not info or not tiles:
        sys.exit("Im Ordner fehlen Tiles/ und/oder TileMapInfo.json (in ts-map: 'Export as Web Tile Map',"
                 " dort 'Generate Tiles' und 'Generate TileMap Info' anhaken).")
    j = json.loads(info.read_text(encoding="utf-8-sig"))
    if not all(k in j for k in ("x1", "x2", "y1", "y2")):
        sys.exit("TileMapInfo.json hat nicht das erwartete Format (x1, x2, y1, y2).")
    dst = NOVA_DATA / "ets2map" / ("ats" if a.ats else "ets2")
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(tiles, dst / "Tiles")
    shutil.copy2(info, dst / "TileMapInfo.json")
    city = next((p for p in (src / "Cities.json", tiles / "Cities.json", info.parent / "Cities.json") if p.is_file()), None)
    if city:
        shutil.copy2(city, dst / "Cities.json")
    n = sum(1 for _ in (dst / "Tiles").rglob("*.png"))
    print(f"Karte übernommen: {n} Kacheln, Zoom bis {j.get('maxZoom', '?')} -> {dst}")
    if city:
        print("Städteliste übernommen: Das Ziel deines Auftrags wird auf der Karte markiert.")
    else:
        print("Ohne Städteliste: keine Ziel-Markierung. In ts-map beim Export 'Generate City List'"
              " (und 'Localized Names') anhaken und nochmal exportieren.")
    try:
        if int(j.get("maxZoom", 0)) < 8:
            print(f"Tipp: Zoom bis {j.get('maxZoom')} wirkt beim Reinzoomen pixelig. Schärfer wird es mit"
                  " 'End' = 8 oder 9 beim Export (dauert länger und braucht mehr Platz).")
    except (TypeError, ValueError):
        pass
    print("Auf dem Tablet unter NAVI sichtbar (Nova muss nicht neu starten).")


# ---- Train Sim World: alle Datenpunkte der Spiel-Schnittstelle auflisten (für den Fahrplan-Bildschirm) ----
TSW_URL = os.environ.get("TSW_URL", "http://127.0.0.1:31270")
SCAN_WICHTIG = ("stop", "station", "halt", "platform", "bahnsteig", "marker", "milepost", "kilomet", "chainage",
                "timetable", "fahrplan", "service", "schedule", "arrival", "departure", "destination", "distance",
                "track", "route", "objective", "task", "location", "position")
SCAN_GEHEIM = ("playerprofilename", "profilename", "username", "steamid", "accountid")


def tsw_schluessel():
    """[(Ordnername, Schlüssel)] aller installierten Train-Sim-World-Teile, zuletzt benutzter zuerst."""
    homes = [Path(os.environ.get("USERPROFILE", Path.home())) / "Documents", Path.home() / "Documents"]
    if os.environ.get("OneDrive"):
        homes.insert(0, Path(os.environ["OneDrive"]) / "Documents")
    out, seen = [], set()
    for h in homes:
        for d in (h / "My Games").glob("TrainSimWorld*"):
            f = d / "Saved" / "Config" / "CommAPIKey.txt"
            if f.is_file() and f.resolve() not in seen:
                seen.add(f.resolve())
                out.append((d.name, f.read_text(encoding="utf-8-sig").strip(), f.stat().st_mtime))
    out.sort(key=lambda x: -x[2])
    return [(n, k) for n, k, _ in out if k]


def tsw_anfrage(pfad, key, timeout=4.0, versuche=2):
    """Eine Anfrage an die Schnittstelle des Spiels. TSW bricht Verbindungen unter Last gern ab
    (WinError 10053) – deshalb kurz verschnaufen und einmal neu versuchen."""
    r = urllib.request.Request(TSW_URL + "/" + urllib.parse.quote(pfad, safe="/.()_-:"),
                               headers={"DTGCommKey": key})
    for i in range(versuche):
        time.sleep(0.02)                         # nicht hämmern: das Spiel bedient Anfragen nacheinander
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8", "replace") or "null")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode("utf-8", "replace") or "null")
            except ValueError:
                return e.code, None
        except (OSError, ValueError):
            if i == versuche - 1:
                raise
            time.sleep(0.5)


def tsw_wert(pfad, key):
    try:
        st, j = tsw_anfrage("get/" + pfad, key)
        return j.get("Values", j) if isinstance(j, dict) and st == 200 else f"(Fehler {st})"
    except OSError as e:
        return f"(Fehler: {e})"


def tsw_verbinden():
    keys = tsw_schluessel()
    if not keys:
        sys.exit("Kein Train Sim World mit Datenschlüssel gefunden. Spiel einmal mit der Startoption -HTTPAPI "
                 "starten (Steam/Epic → Eigenschaften → Startoptionen), dann nochmal.")
    for name, k in keys:
        try:
            st, j = tsw_anfrage("info", k, 3)
        except OSError:
            sys.exit("Train Sim World antwortet nicht auf " + TSW_URL + ". Läuft das Spiel mit -HTTPAPI und "
                     "sitzt du im Führerstand?")
        if st == 200:
            return k, name
    sys.exit("Train Sim World lehnt alle gefundenen Schlüssel ab. Spiel einmal ganz beenden und neu starten.")


def _tsw_unterknoten(j):
    """Aus einer /list-Antwort: (Namen der Unterknoten, Namen der lesbaren Werte)."""
    nodes, eps = [], []
    if isinstance(j, dict):
        for n in j.get("Nodes") or []:
            if isinstance(n, dict) and (n.get("NodeName") or n.get("Name")):
                nodes.append(n.get("NodeName") or n.get("Name"))
            elif isinstance(n, str):
                nodes.append(n)
        for e in j.get("Endpoints") or []:
            name = e.get("Name") if isinstance(e, dict) else e
            if isinstance(name, str):
                eps.append(name)
    return nodes, eps


def _tsw_lesbar(ep):
    """Nur Werte und Get-Funktionen lesen – nichts aufrufen, was im Spiel etwas verändern könnte."""
    if not ep.startswith("Function."):
        return True
    f = ep[len("Function."):].lower()
    return f.startswith(("get", "hud_get", "is", "has", "can")) or "_get" in f


def _tsw_kurz(v, n=600):
    def weg(o):
        if isinstance(o, dict):
            return {k: ("***" if k.lower() in SCAN_GEHEIM else weg(x)) for k, x in o.items()}
        if isinstance(o, list):
            return [weg(x) for x in o]
        return o
    t = json.dumps(weg(v), ensure_ascii=False)
    return t if len(t) <= n else t[:n] + f" … (+{len(t) - n} Zeichen)"


# zuerst lesen (Zeitlimit trifft dann nur Unwichtiges); Hebel-Knoten an diesen Wörtern erkennen
SCAN_ZUERST = ("DriverAid", "TimeOfDay", "DriverInput", "CurrentDrivableActor")
SCAN_HEBEL = ("throttle", "brake", "reverser", "master", "power", "controller", "handle", "lever", "regler")
SCAN_STRECKE = ("DriverAid.Data", "DriverAid.TrackData", "DriverAid.PlayerInfo", "TimeOfDay.Data",
                "CurrentDrivableActor.Function.HUD_GetSpeed")


def _tsw_rang(p):
    """Reihenfolge beim Werte-Lesen: Strecke, dann Hebel, dann der Rest."""
    if p.startswith(("DriverAid", "TimeOfDay")):
        return 0
    name = p.split(".")[0].rsplit("/", 1)[-1].lower()
    if p.startswith(("CurrentDrivableActor/", "DriverInput/")) and any(w in name for w in SCAN_HEBEL):
        return 1
    if p.startswith(("CurrentDrivableActor", "DriverInput")):
        return 2
    return 3


def tsw_strecke(a, key, spiel):
    """Nur die Streckendaten, vollständig und alle paar Sekunden – zeigt, was sich vor einem Halt ändert."""
    print(f"Verbunden mit {spiel}. Lese {a.dauer} s lang alle {a.takt} s die Streckendaten – am besten jetzt "
          "auf einen Bahnhof zufahren und dort halten …")
    proben, t0 = [], time.time()
    while time.time() - t0 < a.dauer:
        t = time.time()
        proben.append((time.strftime("%H:%M:%S"), {p: tsw_wert(p, key) for p in SCAN_STRECKE}))
        print(f"  Probe {len(proben)} ({time.time() - t0:.0f} s)")
        time.sleep(max(0.0, a.takt - (time.time() - t)))
    ziel = Path(a.datei) if a.datei else HERE / time.strftime("tsw_strecke_%Y%m%d_%H%M.txt")
    with open(ziel, "w", encoding="utf-8") as f:
        f.write(f"Nova TSW-Streckendaten {time.strftime('%Y-%m-%d %H:%M')} · {spiel} · {len(proben)} Proben "
                f"alle {a.takt} s\n(Der Datenschlüssel und dein Profilname stehen hier nicht drin.)\n")
        for zeit, werte in proben:
            f.write(f"\n===== {zeit} =====\n")
            for p, v in werte.items():
                f.write(f"{p} = {_tsw_kurz(v, 10 ** 6)}\n")
    print(f"\nFertig: {ziel}\nDiese Datei bitte an Claude schicken.")


# Fahrgast-Informationen: Knoten mit diesen Wörtern komplett lesen (Anzeigen, Ansagen, Fahrziel, Fahrplan)
SCAN_FAHRGAST = ("pis", "passenger", "fahrgast", "destination", "ziel", "timetable", "fahrplan", "service", "stop",
                 "halt", "announce", "ansage", "display", "anzeige", "zza", "ibis", "journey", "route", "trainnumber",
                 "zugnummer", "ebula", "schedule", "dd_", "station", "next", "terminus", "line", "linie")


def _fg_treffer(name):
    n = name.lower()
    return any(w in n for w in SCAN_FAHRGAST)


def tsw_fahrgast(a, key, spiel):
    """Fahrgast-Informationen suchen: Zug und Wagen nach passenden Knoten durchsuchen, diese komplett lesen
    und während der Fahrt mehrmals erneut lesen (zeigt, was sich bei einem Halt ändert)."""
    print(f"Verbunden mit {spiel}. Suche Fahrgast-Informationen (Fahrziel, nächster Halt, Zugnummer) …")
    t0, anfragen, knoten, werte = time.time(), 0, [], {}
    offen = [("CurrentDrivableActor", 0, True)] + [(f"CurrentFormation/{i}", 0, False) for i in range(3)]
    try:                                     # auch passende Knoten direkt an der Wurzel (z. B. Fahrplan-Manager)
        st, j = tsw_anfrage("list", key)
        anfragen += 1
        offen += [(n, 0, True) for n in _tsw_unterknoten(j)[0]
                  if _fg_treffer(n) and n not in ("CurrentDrivableActor", "CurrentFormation")]
    except OSError:
        pass
    while offen and anfragen < a.max and time.time() - t0 < a.zeit:
        pfad, tiefe, ganz = offen.pop(0)
        try:
            st, j = tsw_anfrage("list/" + pfad, key)
        except OSError:
            continue
        anfragen += 1
        nodes, eps = _tsw_unterknoten(j)
        treffer_hier = ganz or _fg_treffer(pfad.rsplit("/", 1)[-1])
        gute = [e for e in eps if _tsw_lesbar(e) and (treffer_hier or _fg_treffer(e))]
        if gute or treffer_hier:
            knoten.append((pfad, len(nodes), eps))
        for e in gute:
            werte[f"{pfad}.{e}"] = None
        if tiefe < 4:
            for n in nodes:
                passt = _fg_treffer(n)
                # unter einem Treffer alles, sonst nur passende Knoten (und beim Zug selbst die erste Ebene)
                if (treffer_hier and pfad != "CurrentDrivableActor") or passt or (pfad == "CurrentDrivableActor" and tiefe == 0):
                    offen.append((f"{pfad}/{n}", tiefe + 1, passt or (treffer_hier and pfad != "CurrentDrivableActor")))
        if anfragen % 50 == 0:
            print(f"  {anfragen} Knoten gelesen …")
    if not werte:
        print("Keine Fahrgast-Informationen gefunden. Dieser Zug liefert vermutlich keine – die Datei listet, "
              "was durchsucht wurde.")
    print(f"  {len(knoten)} passende Knoten, {len(werte)} Werte. Lese {a.dauer} s lang mehrmals – "
          "am besten jetzt weiterfahren und an einem Bahnhof halten …")
    takt = max(15, a.takt)
    proben, t1 = [], time.time()
    while True:
        proben.append((time.strftime("%H:%M:%S"), {p: tsw_wert(p, key) for p in werte}))
        print(f"  Probe {len(proben)} ({time.time() - t1:.0f} s)")
        if time.time() - t1 + takt > a.dauer:
            break
        time.sleep(takt)
    ziel = Path(a.datei) if a.datei else HERE / time.strftime("tsw_fahrgast_%Y%m%d_%H%M.txt")
    with open(ziel, "w", encoding="utf-8") as f:
        f.write(f"Nova TSW-Fahrgast-Scan {time.strftime('%Y-%m-%d %H:%M')} · {spiel} · {len(proben)} Proben\n"
                "(Der Datenschlüssel und dein Profilname stehen hier nicht drin.)\n")
        zug = tsw_wert("CurrentDrivableActor.ObjectClass", key)
        f.write(f"Zug: {_tsw_kurz(zug, 200)}\n")
        f.write("\n== Werte, die sich während der Fahrt geändert haben ==\n")
        for p in werte:
            vs = [_tsw_kurz(w.get(p), 400) for _, w in proben]
            if len(set(vs)) > 1:
                f.write(f"{p}\n" + "".join(f"   {z}: {v}\n" for (z, _), v in zip(proben, vs)))
        f.write("\n== Alle gefundenen Werte (erste Probe) ==\n")
        for p in werte:
            f.write(f"{p} = {_tsw_kurz(proben[0][1].get(p), 2000)}\n")
        f.write("\n== Durchsuchte Knoten ==\n")
        for p, n, eps in knoten:
            f.write(f"{p}  [{n} Unterknoten]  {', '.join(eps)}\n")
    print(f"\nFertig: {ziel}\nDiese Datei bitte an Claude schicken.")


def tsw_scan(a):
    key, spiel = tsw_verbinden()
    if a.strecke:
        return tsw_strecke(a, key, spiel)
    if a.fahrgast:
        if a.dauer == 90:
            a.dauer = 180
        return tsw_fahrgast(a, key, spiel)
    print(f"Verbunden mit {spiel}. Lese alle Datenpunkte (dauert 2–5 Minuten, bitte im Führerstand bleiben) …")
    t0, anfragen = time.time(), 0
    knoten, werte, fehler = [], {}, []
    # Breitensuche über den Baum: Zug und Strecke zuerst; bei vielen gleichartigen Unterknoten
    # (KI-Züge, Wagen des eigenen Zugs) nur ein paar
    offen = [("", 0)]
    while offen and anfragen < a.max and time.time() - t0 < a.zeit:
        pfad, tiefe = offen.pop(0)
        try:
            st, j = tsw_anfrage("list/" + pfad if pfad else "list", key)
        except OSError as e:
            fehler.append(f"list/{pfad}: {e}")
            continue
        anfragen += 1
        nodes, eps = _tsw_unterknoten(j)
        knoten.append((pfad or "(Wurzel)", len(nodes), eps))
        for ep in eps:
            if _tsw_lesbar(ep) and pfad:
                werte[f"{pfad}.{ep}"] = None
        if tiefe < a.tiefe:
            if tiefe == 0:
                nodes.sort(key=lambda n: SCAN_ZUERST.index(n) if n in SCAN_ZUERST else len(SCAN_ZUERST))
            # Wurzel und alle Bedienelemente des Zugs komplett, sonst nur ein paar gleichartige
            ganz = tiefe == 0 or pfad in ("CurrentDrivableActor", "DriverInput")
            grenze = len(nodes) if ganz else (3 if pfad.startswith(("CurrentFormation", "Player")) else a.breite)
            for n in nodes[:grenze]:
                offen.append((f"{pfad}/{n}" if pfad else n, tiefe + 1))
            if len(nodes) > grenze:
                knoten.append((f"{pfad}/… ({len(nodes) - grenze} weitere gleichartige ausgelassen)", 0, []))
        if anfragen % 50 == 0:
            print(f"  {anfragen} Knoten gelesen …")
    print(f"  {len(knoten)} Knoten, {len(werte)} Werte – lese Werte …")
    for i, p in enumerate(sorted(werte, key=_tsw_rang)):
        if time.time() - t0 > a.zeit * 3:
            werte[p] = "(ausgelassen: Zeitlimit)"
            continue
        werte[p] = tsw_wert(p, key)
        anfragen += 1
        if i % 200 == 199:
            print(f"  {i + 1} von {len(werte)} Werten …")
    wichtig, je_knoten = [], {}
    for p in werte:
        if not (any(w in p.lower() for w in SCAN_WICHTIG) or p.startswith(("DriverAid", "TimeOfDay"))):
            continue
        teile = p.split(".")[0].split("/")
        if len(teile) > 1:                     # von vielen gleichartigen (z.B. KI-Zügen) nur die ersten 3
            gesehen = je_knoten.setdefault(teile[0], [])
            if teile[1] not in gesehen:
                if len(gesehen) >= 3:
                    continue
                gesehen.append(teile[1])
        wichtig.append(p)
    print(f"Warte {a.pause} s und lese die Strecken-Werte nochmal (zeigt, was sich beim Fahren ändert) …")
    time.sleep(a.pause)
    nachher = {p: tsw_wert(p, key) for p in wichtig}
    ziel = Path(a.datei) if a.datei else HERE / time.strftime("tsw_scan_%Y%m%d_%H%M.txt")
    with open(ziel, "w", encoding="utf-8") as f:
        f.write(f"Nova TSW-Scan {time.strftime('%Y-%m-%d %H:%M')} · {spiel} · {anfragen} Anfragen in "
                f"{time.time() - t0:.0f} s\n(Der Datenschlüssel und dein Profilname stehen hier nicht drin.)\n\n")
        f.write("== Streckendaten vollständig ==\n")
        for p in SCAN_STRECKE:
            if p in werte:
                f.write(f"{p} = {_tsw_kurz(werte[p], 10 ** 6)}\n")
        f.write("\n== Mögliche Fahrplan-/Streckendaten (vorher → nach %d s) ==\n" % a.pause)
        for p in wichtig:
            v1, v2 = _tsw_kurz(werte[p], 300), _tsw_kurz(nachher.get(p), 300)
            f.write(f"{p}\n   {v1}\n" + (f" → {v2}\n" if v2 != v1 else "   (unverändert)\n"))
        f.write("\n== Alle Knoten ==\n")
        for p, n, eps in knoten:
            f.write(f"{p}  [{n} Unterknoten]  {', '.join(eps)}\n")
        f.write("\n== Alle Werte ==\n")
        for p, v in werte.items():
            f.write(f"{p} = {_tsw_kurz(v)}\n")
        if fehler:
            f.write("\n== Fehler ==\n" + "\n".join(fehler) + "\n")
    print(f"\nFertig: {ziel}\nDiese Datei bitte an Claude schicken – daraus wird der Fahrplan-Bildschirm gebaut.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pruefen").set_defaults(f=pruefen)
    p = sub.add_parser("abspecken")
    p.add_argument("--ja", action="store_true", help="wirklich abschalten")
    p.add_argument("--extra", nargs="*", help="weitere Paketnamen abschalten")
    p.set_defaults(f=abspecken)
    sub.add_parser("zurueck").set_defaults(f=zurueck)
    p = sub.add_parser("installieren")
    p.add_argument("--apk", help="eigene NovaTablet.apk statt der neuesten von GitHub")
    p.set_defaults(f=installieren)
    p = sub.add_parser("ets2")
    p.add_argument("--pfad", help="Spielordner, falls nicht automatisch gefunden")
    p.add_argument("--dll", help="eigene scs-telemetry.dll statt der aus dem Nova-Release")
    p.set_defaults(f=ets2)
    p = sub.add_parser("karte")
    p.add_argument("ordner", help="Export-Ordner von ts-map")
    p.add_argument("--ats", action="store_true", help="Karte gehört zu American Truck Simulator")
    p.set_defaults(f=karte)
    p = sub.add_parser("einrichten")
    p.add_argument("--nova", default="http://127.0.0.1:8765", help="Adresse von Nova am PC")
    p.add_argument("--apk", help="eigene NovaTablet.apk statt der neuesten von GitHub")
    p.add_argument("--browser", action="store_true", help="statt der App im Browser öffnen (Notlösung)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--wlan", dest="wlan", action="store_true", default=None,
                   help="zusätzlich per WLAN erreichbar machen (Tablet und PC im selben Netz)")
    g.add_argument("--nur-usb", dest="wlan", action="store_false", help="WLAN wieder ausschalten, nur USB")
    p.set_defaults(f=einrichten)
    p = sub.add_parser("uhr")
    p.add_argument("--ip", help="IP:Port der Uhr (Debugging über WLAN), wird gemerkt")
    p.add_argument("--koppeln", nargs=2, metavar=("IP:PORT", "CODE"), help="Uhr einmalig koppeln (Code von der Uhr)")
    p.add_argument("--apk", help="eigene NovaWatch.apk statt der neuesten von GitHub")
    p.set_defaults(f=uhr)
    p = sub.add_parser("tsw-scan")
    p.add_argument("--datei", help="Ausgabedatei (Standard: tsw_scan_DATUM.txt neben diesem Skript)")
    p.add_argument("--tiefe", type=int, default=4, help="so tief in den Datenbaum schauen")
    p.add_argument("--breite", type=int, default=25, help="höchstens so viele Unterknoten je Knoten")
    p.add_argument("--max", type=int, default=1500, help="höchstens so viele Knoten lesen")
    p.add_argument("--zeit", type=int, default=120, help="Zeitlimit in Sekunden für die Knotensuche")
    p.add_argument("--pause", type=int, default=15, help="Sekunden bis zum zweiten Lesen der Streckenwerte")
    p.add_argument("--strecke", action="store_true",
                   help="nur die Streckendaten vollständig, mehrmals hintereinander (beim Zufahren auf einen Halt)")
    p.add_argument("--fahrgast", action="store_true",
                   help="Fahrgast-Infos des Zugs suchen (Fahrziel, nächster Halt, Zugnummer) und 3 Minuten beobachten")
    p.add_argument("--dauer", type=int, default=90, help="mit --strecke/--fahrgast: so viele Sekunden lang aufzeichnen")
    p.add_argument("--takt", type=int, default=5, help="mit --strecke: alle so viele Sekunden eine Probe")
    p.set_defaults(f=tsw_scan)
    a = ap.parse_args()
    try:
        a.f(a)
    except urllib.error.URLError as e:          # kein Internet / Firewall: verständlich statt Python-Fehler
        sys.exit(f"Download fehlgeschlagen ({getattr(e, 'reason', e)}). Internetverbindung prüfen und nochmal versuchen.")
    except KeyboardInterrupt:
        sys.exit("Abgebrochen.")


if __name__ == "__main__":
    main()
