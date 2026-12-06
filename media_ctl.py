"""
Rundum-Steuerung für Medien:
- video:   Videos im Browser nach Nummer oder Titel abspielen (YouTube, Twitch, Netflix, Prime, Disney+, Vimeo,
           TikTok, Mediatheken …), suchen, Pause/Vollbild/Spulen/Stumm.
- musik:   Musik suchen und abspielen (Spotify-App, YouTube Music, Deezer, SoundCloud, Amazon/Apple Music im Browser),
           Pause/Weiter/Nächstes/Vorheriges.
- app_lautstaerke: Lautstärke einzelner Programme (Spotify leiser, Browser stumm …) über den Windows-Lautstärkemixer.
- jetzt_laeuft: was gerade spielt (Windows-Medienwiedergabe), gezielt pro Programm pausieren/fortsetzen.
"""
import difflib
import os
import re
import time
import unicodedata
import urllib.parse
import webbrowser

IS_WIN = os.name == "nt"

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
            "arc.exe", "librewolf.exe", "waterfox.exe", "chromium.exe", "yandex.exe", "zen.exe"}

# Links, die zu einem Video führen (Plattform-Name, Muster)
VIDEO_URL = [
    ("YouTube", r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)|youtu\.be/)[\w-]{6,}"),
    ("Twitch", r"twitch\.tv/(?:videos/\d+|\w+/clip/[\w-]+)|clips\.twitch\.tv/[\w-]+"),
    ("Vimeo", r"vimeo\.com/(?:\d{5,}|channels/\w+/\d+)"),
    ("Dailymotion", r"dailymotion\.com/video/\w+|dai\.ly/\w+"),
    ("Netflix", r"netflix\.com/(?:\w{2}(?:-\w{2})?/)?(?:watch|title)/\d+"),
    ("Prime Video", r"primevideo\.com/(?:.*/)?detail/|amazon\.\w+(?:\.\w+)?/(?:.*/)?gp/video/detail/"),
    ("Disney+", r"disneyplus\.com/(?:\w{2}-\w{2}/)?(?:video|movies|series|play|browse/entity)[/-]"),
    ("TikTok", r"tiktok\.com/@[\w.-]+/video/\d+"),
    ("ARD Mediathek", r"ardmediathek\.de/(?:video|sendung)/"),
    ("ZDF", r"zdf\.de/.+/[\w-]+-\d{3,}\.html|zdf\.de/(?:video|play)/"),
    ("Joyn", r"joyn\.de/(?:filme|serien|play)/"),
    ("ARTE", r"arte\.tv/\w{2}/videos/"),
    ("RTL+", r"plus\.rtl\.de/video-tv/"),
    ("Rumble", r"rumble\.com/v\w+"),
    ("Kick", r"kick\.com/(?:video/|[\w-]+/videos/)"),
    ("Bilibili", r"bilibili\.com/video/"),
    ("Facebook", r"facebook\.com/(?:watch/?\?v=|reel/|[\w.]+/videos/)"),
    ("Instagram", r"instagram\.com/(?:reel|reels|p)/[\w-]+"),
    ("X", r"(?:x|twitter)\.com/\w+/status/\d+/video"),
    ("Crunchyroll", r"crunchyroll\.com/(?:\w{2}/)?(?:watch|series)/"),
    ("YouTube Music", r"music\.youtube\.com/watch\?"),
    ("Plex", r"app\.plex\.tv/.+/details"),
    ("Jellyfin", r"/web/(?:index\.html)?#!?/details\?id="),
]
_VIDEO_RE = [(n, re.compile(p, re.I)) for n, p in VIDEO_URL]

# Suchseiten je Plattform ({q} = Suchbegriff)
VIDEO_SEARCH = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "twitch": "https://www.twitch.tv/search?term={q}&type=videos",
    "vimeo": "https://vimeo.com/search?q={q}",
    "dailymotion": "https://www.dailymotion.com/search/{p}/videos",
    "netflix": "https://www.netflix.com/search?q={q}",
    "prime": "https://www.amazon.de/s?k={q}&i=instant-video",
    "disney": "https://www.disneyplus.com/search?q={q}",
    "tiktok": "https://www.tiktok.com/search/video?q={q}",
    "ard": "https://www.ardmediathek.de/suche/{p}",
    "zdf": "https://www.zdf.de/suche?q={q}",
    "joyn": "https://www.joyn.de/suche?q={q}",
    "arte": "https://www.arte.tv/de/search/?q={q}",
    "crunchyroll": "https://www.crunchyroll.com/de/search?q={q}",
    "rumble": "https://rumble.com/search/video?q={q}",
    "bilibili": "https://search.bilibili.com/all?keyword={q}",
}
_PLATFORM_ALIAS = {
    "yt": "youtube", "you tube": "youtube", "amazon": "prime", "prime video": "prime", "amazon prime": "prime",
    "disney": "disney", "disneyplus": "disney", "disney plus": "disney", "ard mediathek": "ard", "zdf mediathek": "zdf",
    "tik tok": "tiktok", "arte.tv": "arte",
}

MUSIC_SEARCH = {
    "youtube_music": "https://music.youtube.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "deezer": "https://www.deezer.com/search/{p}",
    "soundcloud": "https://soundcloud.com/search/sounds?q={q}",
    "amazon_music": "https://music.amazon.de/search/{p}",
    "apple_music": "https://music.apple.com/de/search?term={q}",
    "spotify_web": "https://open.spotify.com/search/{p}",
}
_MUSIC_ALIAS = {"youtube music": "youtube_music", "yt music": "youtube_music", "ytmusic": "youtube_music",
                "amazon music": "amazon_music", "amazon": "amazon_music", "apple music": "apple_music",
                "apple": "apple_music", "sound cloud": "soundcloud", "spotify web": "spotify_web"}
MUSIC_LINK = re.compile(r"music\.youtube\.com/watch\?|youtube\.com/watch\?|soundcloud\.com/[\w-]+/(?!sets/)[\w-]+$|"
                        r"deezer\.com/(?:\w{2}/)?track/|music\.apple\.com/.+[?&]i=\d+|open\.spotify\.com/track/", re.I)

# Programmnamen für die Lautstärke einzelner Programme
APP_ALIAS = {
    "browser": BROWSERS, "youtube": BROWSERS, "netflix": BROWSERS, "twitch": BROWSERS, "internet": BROWSERS,
    "chrome": {"chrome.exe"}, "google chrome": {"chrome.exe"}, "edge": {"msedge.exe"}, "firefox": {"firefox.exe"},
    "spotify": {"spotify.exe"}, "discord": {"discord.exe"}, "teams": {"ms-teams.exe", "teams.exe"},
    "vlc": {"vlc.exe"}, "steam": {"steam.exe", "steamwebhelper.exe"}, "zoom": {"zoom.exe"},
    "musik": {"spotify.exe", "itunes.exe", "applemusic.exe", "deezer.exe", "amazon music.exe", "tidal.exe",
              "foobar2000.exe", "musicbee.exe", "aimp.exe", "winamp.exe", "groove music.exe"},
}


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c)).replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _url(tpl, q):
    return tpl.format(q=urllib.parse.quote_plus(q), p=urllib.parse.quote(q))


def video_platform(url):
    for name, rx in _VIDEO_RE:
        if rx.search(url or ""):
            return name
    return None


def canonical(url):
    """Gleiche Videos (Vorschaubild-Link + Titel-Link, Zeitstempel …) zusammenfassen."""
    u = url or ""
    m = re.search(r"(?:[?&]v=|youtu\.be/|shorts/|live/)([\w-]{6,})", u)
    if m and "youtu" in u:
        return ("music:" if "music.youtube" in u else "yt:") + m.group(1)
    u = re.sub(r"#.*$", "", u)
    u = re.sub(r"[?&](?:t|si|pp|feature|ref|ref_|trackId|tctx|start)=[^&]*", "", u)
    return u.rstrip("/?&").lower()


def collect(items, link_re=None):
    """items: [{name, url, rect:(l,t,r,b), off}] -> sortierte, nummerierte Videos ohne Doppelte.
    Reihenfolge wie man liest: sichtbar zuerst, dann von oben nach unten, links nach rechts."""
    by = {}
    for it in items:
        url = it.get("url") or ""
        ok = link_re.search(url) if link_re else video_platform(url)
        if not ok:
            continue
        key = canonical(url)
        name = re.sub(r"\s+", " ", it.get("name") or "").strip()
        l, t, r, b = it.get("rect") or (0, 0, 0, 0)
        cur = by.get(key)
        if not cur:
            by[key] = {"url": url, "name": name, "x": l, "y": t, "off": bool(it.get("off")) or r <= l,
                       "el": it.get("el"), "rect": (l, t, r, b)}
            continue
        if len(name) > len(cur["name"]):
            cur["name"] = name
        vis = not (it.get("off") or r <= l)
        if vis and (cur["off"] or (t, l) < (cur["y"], cur["x"])):    # Vorschaubild oben links bevorzugen
            cur.update(x=l, y=t, off=False, el=it.get("el") or cur["el"], rect=(l, t, r, b))
    vids = [v for v in by.values() if v["name"] or not v["off"]]
    vids.sort(key=lambda v: (v["off"], round(v["y"] / 60), v["x"]))
    for i, v in enumerate(vids, 1):
        v["nr"] = i
        v["platform"] = video_platform(v["url"]) or ""
    return vids


def best_match(vids, title):
    q = _norm(title)
    if not q:
        return None
    qw = set(q.split())
    best, score = None, 0.0
    for v in vids:
        n = _norm(v["name"])
        if not n:
            continue
        nw = set(n.split())
        s = len(qw & nw) / len(qw) + 0.5 * difflib.SequenceMatcher(None, q, n[:len(q) + 30]).ratio()
        if q in n:
            s += 1
        if s > score:
            best, score = v, s
    return best if score >= 0.75 else None


def short_name(name, n=80):
    name = re.sub(r"\s+", " ", name or "").strip()
    # YouTube hängt "von Kanal 1,2 Mio. Aufrufe vor 2 Tagen 10 Minuten" an – Titel zuerst, Rest kürzen
    return name if len(name) <= n else name[:n - 1].rstrip() + "…"


# ---------------------------------------------------------------- Windows: Browser & Bedienungshilfe-Baum
def _windows():
    try:
        import pc_control as pc
        return pc.list_windows()
    except Exception:
        return []


def browser_window(prefer_title=None):
    """Vorderstes Browserfenster (die Fensterliste ist in Z-Reihenfolge)."""
    wins = [w for w in _windows() if (w.get("exe") or "").lower() in BROWSERS]
    if prefer_title:
        p = _norm(prefer_title)
        hit = [w for w in wins if p in _norm(w["title"])]
        if hit:
            return hit[0]
    try:
        import ctypes
        fg = ctypes.windll.user32.GetForegroundWindow()
        for w in wins:
            if w["hwnd"] == fg:
                return w
    except Exception:
        pass
    return wins[0] if wins else None


def focus(hwnd):
    import ctypes
    u = ctypes.windll.user32
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)
    u.keybd_event(0x12, 0, 0, 0)
    u.keybd_event(0x12, 0, 2, 0)
    u.SetForegroundWindow(hwnd)
    time.sleep(0.15)


def _uia():
    try:
        import comtypes
        comtypes.CoInitialize()          # Nova ruft Werkzeuge aus Hintergrund-Threads auf
    except Exception:
        pass
    import uiautomation as auto
    from uiautomation import uiautomation as core      # _AutomationClient wird vom Paket nicht exportiert
    return auto, core._AutomationClient.instance().IUIAutomation


def links(hwnd, control="link"):
    """Alle Links (oder Schaltflächen) im Fenster mit Name, Adresse, Position – in einem Rutsch (Cache)."""
    auto, ia = _uia()
    root = ia.ElementFromHandle(hwnd)
    ctype = {"link": auto.ControlType.HyperlinkControl, "button": auto.ControlType.ButtonControl}[control]
    cond = ia.CreatePropertyCondition(auto.PropertyId.ControlTypeProperty, ctype)
    cr = ia.CreateCacheRequest()
    for p in (auto.PropertyId.NameProperty, auto.PropertyId.ValueValueProperty,
              auto.PropertyId.BoundingRectangleProperty, auto.PropertyId.IsOffscreenProperty):
        cr.AddProperty(p)
    arr = root.FindAllBuildCache(4, cond, cr)          # 4 = TreeScope_Descendants
    out = []
    for i in range(arr.Length if arr else 0):
        e = arr.GetElement(i)
        try:
            r = e.CachedBoundingRectangle
            url = e.GetCachedPropertyValue(auto.PropertyId.ValueValueProperty) if control == "link" else ""
            out.append({"name": e.CachedName or "", "url": url or "", "rect": (r.left, r.top, r.right, r.bottom),
                        "off": bool(e.CachedIsOffscreen), "el": e})
        except Exception:
            continue
    return out


def activate(hwnd, item):
    """Link/Schaltfläche auslösen: per Bedienungshilfe (Invoke), sonst Mausklick auf die Mitte."""
    auto, _ = _uia()
    el = item.get("el")
    focus(hwnd)
    if el is not None:
        try:
            ctl = auto.Control.CreateControlFromElement(el)
            if item.get("off"):
                try:
                    ctl.GetScrollItemPattern().ScrollIntoView()
                    time.sleep(0.3)
                except Exception:
                    pass
            ctl.GetInvokePattern().Invoke()
            return True
        except Exception:
            try:
                ctl.GetLegacyIAccessiblePattern().DoDefaultAction()
                return True
            except Exception:
                pass
    l, t, r, b = item.get("rect") or (0, 0, 0, 0)
    if r > l and b > t and not item.get("off"):
        import pyautogui
        pyautogui.click((l + r) // 2, (t + b) // 2)
        return True
    return False


def _scan(hwnd, link_re=None, tries=3):
    vids = []
    for i in range(tries):          # Chrome baut den Bedienungshilfe-Baum erst beim ersten Zugriff auf
        vids = collect(links(hwnd), link_re)
        if vids:
            break
        time.sleep(0.6 + 0.4 * i)
    return vids


def _snapshot(link_re=None):
    """Videos, die vor dem Öffnen der Suche schon zu sehen waren (die alte Seite soll nicht als Treffer gelten)."""
    w = browser_window()
    if not w:
        return set()
    try:
        return {canonical(v["url"]) for v in collect(links(w["hwnd"]), link_re)}
    except Exception:
        return set()


def _wait_for(link_re=None, secs=12.0, before=frozenset()):
    """Warten, bis die neue Seite Treffer zeigt und die ersten drei zweimal hintereinander gleich sind."""
    t0, last, w = time.time(), None, None
    while time.time() - t0 < secs:
        time.sleep(0.8)
        w = browser_window()
        if not w:
            continue
        try:
            vids = collect(links(w["hwnd"]), link_re)
        except Exception:
            continue
        keys = [canonical(v["url"]) for v in vids]
        if not vids or set(keys) <= set(before):
            continue
        top = keys[:3]
        if top == last:
            return w, vids
        last = top
    return w, []


LAST = {"vids": [], "hwnd": None, "t": 0}       # zuletzt vorgelesene Liste (für "spiel Nummer 2")


def _list_text(vids, n=10):
    return "\n".join(f"{v['nr']}. {short_name(v['name']) or '(ohne Titel)'}" + (f" [{v['platform']}]" if v['platform'] else "")
                     for v in vids[:n])


def _platform_key(p):
    n = _norm(p) if p else ""
    p2 = _PLATFORM_ALIAS.get(n, n.replace(" ", ""))
    for k in VIDEO_SEARCH:
        if p2 == k or (p2 and p2.startswith(k)):
            return k
    return None


def _platform_from_title(title):
    t = _norm(title)
    for k in ("youtube", "twitch", "netflix", "vimeo", "dailymotion", "tiktok", "joyn", "arte", "crunchyroll", "zdf"):
        if k in t:
            return k
    if "prime video" in t or "amazon" in t:
        return "prime"
    if "disney" in t:
        return "disney"
    if "ard" in t.split():
        return "ard"
    return None


def _keys(*keys, hwnd=None):
    import pyautogui
    if hwnd:
        focus(hwnd)
    if len(keys) > 1:
        pyautogui.hotkey(*keys)
    else:
        pyautogui.press(keys[0])


VIDEO_ACTIONS = ("liste", "abspielen", "suchen", "pause", "weiter", "vollbild", "vorspulen", "zurueckspulen",
                 "stumm", "naechstes", "vorheriges")


def video(aktion="abspielen", nummer=None, titel=None, suche=None, plattform=None, sekunden=None):
    if not IS_WIN:
        return "Fehler: Videosteuerung im Browser gibt es nur unter Windows."
    aktion = (aktion or "abspielen").lower().replace("ü", "ue").replace("ä", "ae")
    w = browser_window()

    # ---- Bedienung des laufenden Videos
    if aktion in ("pause", "weiter"):
        if not media_session("pause" if aktion == "pause" else "play"):
            _keys("playpause")
        return "Pausiert." if aktion == "pause" else "Läuft weiter."
    if aktion in ("naechstes", "vorheriges"):
        _keys("nexttrack" if aktion == "naechstes" else "prevtrack")
        return "Nächstes Video." if aktion == "naechstes" else "Vorheriges Video."
    if aktion in ("vollbild", "vorspulen", "zurueckspulen", "stumm"):
        if not w:
            return "Fehler: Kein Browserfenster offen."
        if aktion == "vollbild":
            _keys("f", hwnd=w["hwnd"])
            return "Vollbild umgeschaltet."
        if aktion == "stumm":
            _keys("m", hwnd=w["hwnd"])
            return "Ton des Videos umgeschaltet."
        n = max(1, round((sekunden or 10) / (5 if "youtube" in _norm(w["title"]) else 10)))
        import pyautogui
        focus(w["hwnd"])
        pyautogui.press("right" if aktion == "vorspulen" else "left", presses=min(n, 60), interval=0.05)
        return "Vorgespult." if aktion == "vorspulen" else "Zurückgespult."

    # ---- Suchen (Plattform-Suche öffnen, Treffer nummeriert zurückgeben oder gleich abspielen)
    if aktion == "suchen" or (aktion == "abspielen" and suche):
        q = suche or titel
        if not q:
            return "Fehler: Wonach soll ich suchen?"
        key = _platform_key(plattform) or (_platform_from_title(w["title"]) if w else None) or "youtube"
        before = _snapshot()
        webbrowser.open(_url(VIDEO_SEARCH[key], q))
        w2, vids = _wait_for(before=before)
        if not vids:
            return (f"Die Suche nach „{q}“ ist offen, aber ich finde dort keine Videos zum Anklicken. "
                    "Nimm screenshot und mouse, um einen Treffer anzuklicken.")
        LAST.update(vids=vids, hwnd=w2["hwnd"], t=time.time())
        if aktion == "suchen":
            return f"Suchergebnisse für „{q}“ (nummeriert):\n{_list_text(vids)}"
        pick = (best_match(vids, titel) if titel and suche and titel != suche else None) or vids[0]
        activate(w2["hwnd"], pick)
        return f"Spiele „{short_name(pick['name'], 90)}“ ab."

    if not w:
        if titel:
            return video("abspielen", suche=titel, plattform=plattform)
        return "Fehler: Kein Browserfenster offen. Sag mir den Titel, dann suche ich das Video."

    # ---- Liste der sichtbaren Videos
    try:
        vids = _scan(w["hwnd"])
    except Exception as e:
        return (f"Fehler: Die Videos auf der Seite kann ich gerade nicht auslesen ({type(e).__name__}: {e}). "
                "Nimm screenshot und mouse, um das Video anzuklicken.")
    if aktion == "liste":
        if not vids:
            return "Auf der Seite finde ich keine Videos. (Tipp: screenshot zeigt, was zu sehen ist.)"
        LAST.update(vids=vids, hwnd=w["hwnd"], t=time.time())
        return f"Videos auf der Seite ({w['title'][:50]}), nummeriert wie sichtbar:\n{_list_text(vids)}"

    # ---- Abspielen nach Nummer oder Titel
    if aktion != "abspielen":
        return f"Fehler: Unbekannte Aktion '{aktion}'. Möglich: {', '.join(VIDEO_ACTIONS)}."
    if nummer is not None:
        # Wurde gerade eine Liste vorgelesen und die Seite ist dieselbe, gilt deren Nummerierung
        src = LAST["vids"] if LAST["hwnd"] == w["hwnd"] and time.time() - LAST["t"] < 600 and LAST["vids"] else vids
        try:
            n = int(nummer)
        except (TypeError, ValueError):
            return "Fehler: nummer muss eine Zahl sein."
        if not src:
            return "Auf der Seite finde ich keine Videos. Nimm screenshot und mouse."
        if not 1 <= n <= len(src):
            return f"Es gibt nur {len(src)} Videos auf der Seite."
        pick = src[n - 1]
        if pick is not None and src is LAST["vids"]:      # Liste ist alt -> frisches Element mit gleicher Adresse holen
            fresh = {canonical(v["url"]): v for v in vids}
            pick = fresh.get(canonical(pick["url"]), pick)
        activate(w["hwnd"], pick)
        return f"Spiele Video {n}: „{short_name(pick['name'], 90)}“."
    if titel:
        pick = best_match(vids, titel)
        if pick:
            activate(w["hwnd"], pick)
            return f"Spiele „{short_name(pick['name'], 90)}“ ab."
        return video("abspielen", suche=titel, plattform=plattform or _platform_from_title(w["title"]))
    if vids:
        activate(w["hwnd"], vids[0])
        return f"Spiele „{short_name(vids[0]['name'], 90)}“ ab."
    _keys("playpause")
    return "Wiedergabe umgeschaltet."


# ---------------------------------------------------------------- Musik
def spotify_installed():
    if not IS_WIN:
        return False
    if os.path.exists(os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")):
        return True
    try:
        import winreg
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "spotify").Close()
        return True
    except Exception:
        return False


def _spotify_window():
    for w in _windows():
        if (w.get("exe") or "").lower() == "spotify.exe":
            return w
    return None


_PLAY_BTN = re.compile(r"^(?:play|abspielen|wiedergeben)\b|\b(?:abspielen|wiedergeben)$", re.I)


def _spotify_play(q):
    """Spotify-App: Suche öffnen und den obersten Treffer abspielen."""
    os.startfile("spotify:search:" + urllib.parse.quote(q))
    t0 = time.time()
    while time.time() - t0 < 10:
        time.sleep(1.0)
        w = _spotify_window()
        if not w:
            continue
        try:
            btns = [b for b in links(w["hwnd"], "button") if _PLAY_BTN.search(b["name"].strip())
                    and b["rect"][2] > b["rect"][0]]
        except Exception:
            btns = []
        # die große Abspielen-Taste unten in der Leiste ist kein Suchtreffer: die unterste Taste weglassen
        if len(btns) > 1:
            bottom = max(b["rect"][1] for b in btns)
            btns = [b for b in btns if b["rect"][1] < bottom - 20] or btns
        named = [b for b in btns if len(b["name"]) > 12]          # "Song von Künstler abspielen"
        btn = (named or btns or [None])[0]
        if btn:
            activate(w["hwnd"], btn)
            return f"Spotify spielt: {btn['name'][:90]}"
    return ("Spotify zeigt die Suchergebnisse, aber den Abspielknopf finde ich nicht. Nimm screenshot und mouse, "
            "um den obersten Treffer anzuklicken.")


MUSIC_ACTIONS = ("abspielen", "pause", "weiter", "stopp", "naechstes", "vorheriges")


def musik(aktion="abspielen", suche=None, plattform=None):
    aktion = (aktion or "abspielen").lower().replace("ä", "ae").replace("ü", "ue")
    keys = {"pause": "playpause", "weiter": "playpause", "stopp": "stop", "stop": "stop",
            "naechstes": "nexttrack", "vorheriges": "prevtrack"}
    if aktion in keys:
        if aktion == "pause" and media_session("pause"):
            return "Pausiert."
        if aktion == "weiter" and media_session("play"):
            return "Läuft weiter."
        _keys(keys[aktion])
        return {"pause": "Pausiert.", "weiter": "Läuft weiter.", "stopp": "Gestoppt.", "stop": "Gestoppt.",
                "naechstes": "Nächstes Lied.", "vorheriges": "Vorheriges Lied."}[aktion]
    if aktion != "abspielen":
        return f"Fehler: Unbekannte Aktion '{aktion}'. Möglich: {', '.join(MUSIC_ACTIONS)}."
    if not IS_WIN:
        return "Fehler: Musik abspielen gibt es nur unter Windows."
    if not suche:
        if media_session("play"):
            return "Musik läuft."
        _keys("playpause")
        return "Wiedergabe umgeschaltet."
    p = _norm(plattform or "")
    p = _MUSIC_ALIAS.get(p, p.replace(" ", "_"))
    if p in ("", "spotify", "auto") and spotify_installed():
        return _spotify_play(suche)
    key = p if p in MUSIC_SEARCH else "youtube_music"
    before = _snapshot(MUSIC_LINK)
    webbrowser.open(_url(MUSIC_SEARCH[key], suche))
    w, vids = _wait_for(MUSIC_LINK, before=before)
    if not vids:
        return (f"Die Suche nach „{suche}“ ist offen, aber ich finde keinen Titel zum Anklicken. "
                "Nimm screenshot und mouse für den obersten Treffer.")
    pick = best_match(vids, suche) or vids[0]
    activate(w["hwnd"], pick)
    return f"Spiele „{short_name(pick['name'], 90)}“ ab."


# ---------------------------------------------------------------- Lautstärke einzelner Programme
def _sessions():
    import comtypes
    from pycaw.pycaw import AudioUtilities
    try:
        comtypes.CoInitialize()
    except Exception:
        pass
    out = []
    for s in AudioUtilities.GetAllSessions():
        try:
            if s.Process:
                out.append((s.Process.name().lower(), s))
        except Exception:
            continue
    return out


def _match_sessions(app, sessions):
    a = _norm(app)
    exes = APP_ALIAS.get(a)
    if exes:
        hit = [x for x in sessions if x[0] in exes]
        if hit:
            return hit
    return [x for x in sessions if a and (a.replace(" ", "") in _norm(x[0].removesuffix(".exe")).replace(" ", ""))]


def app_lautstaerke(app=None, aktion="liste", wert=None, schritt=None):
    if not IS_WIN:
        return "Fehler: Programm-Lautstärke gibt es nur unter Windows."
    try:
        sessions = _sessions()
    except Exception as e:
        return f"Fehler: Lautstärkemixer nicht erreichbar ({e})."
    aktion = (aktion or "liste").lower()
    if aktion == "liste" or not app:
        seen, lines = set(), []
        for exe, s in sessions:
            if exe in seen:
                continue
            seen.add(exe)
            v = s.SimpleAudioVolume
            lines.append(f"- {exe.removesuffix('.exe')}: {round(v.GetMasterVolume() * 100)} %"
                         + (" (stumm)" if v.GetMute() else "") + (" – spielt gerade" if s.State == 1 else ""))
        return "Programme im Lautstärkemixer:\n" + "\n".join(lines) if lines else "Gerade gibt kein Programm Ton aus."
    hits = _match_sessions(app, sessions)
    if not hits:
        names = sorted({e.removesuffix('.exe') for e, _ in sessions})
        return f"Fehler: '{app}' gibt gerade keinen Ton aus. Im Mixer sind: {', '.join(names) or 'keine'}."
    step = (schritt or 20) / 100
    new = None
    for _, s in hits:
        v = s.SimpleAudioVolume
        if aktion == "stumm":
            v.SetMute(1, None)
            continue
        if aktion in ("laut", "an", "unmute"):
            v.SetMute(0, None)
            continue
        cur = v.GetMasterVolume()
        if aktion in ("setzen", "set"):
            new = max(0.0, min(1.0, float(wert if wert is not None else 100) / 100))
        elif aktion in ("lauter", "up"):
            new = min(1.0, cur + step)
        elif aktion in ("leiser", "down"):
            new = max(0.0, cur - step)
        elif aktion == "abfragen":
            return f"{app}: {round(cur * 100)} %" + (" (stumm)" if v.GetMute() else "")
        else:
            return f"Fehler: Unbekannte Aktion '{aktion}'. Möglich: liste, setzen, lauter, leiser, stumm, laut, abfragen."
        v.SetMute(0, None)
        v.SetMasterVolume(new, None)
    label = hits[0][0].removesuffix(".exe")
    if aktion == "stumm":
        return f"{label} ist stumm."
    if aktion in ("laut", "an", "unmute"):
        return f"{label} hat wieder Ton."
    return f"{label}: Lautstärke jetzt {round(new * 100)} %."


# ---------------------------------------------------------------- Was läuft gerade (Windows-Medienwiedergabe)
def _gsmtc():
    from winrt.windows.media.control import \
        GlobalSystemMediaTransportControlsSessionManager as Manager
    return Manager


def _run(coro):
    import asyncio
    try:
        return asyncio.run(coro)
    except RuntimeError:                              # schon eine Schleife im Thread
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()


async def _media_sessions():
    mgr = await _gsmtc().request_async()
    out = []
    for s in mgr.get_sessions():
        info = {"app": s.source_app_user_model_id or "", "s": s, "title": "", "artist": "", "playing": False}
        try:
            p = await s.try_get_media_properties_async()
            info["title"], info["artist"] = p.title or "", p.artist or ""
        except Exception:
            pass
        try:
            info["playing"] = int(s.get_playback_info().playback_status) == 4
        except Exception:
            pass
        out.append(info)
    return out


def _app_label(aumid):
    a = (aumid or "").lower()
    for k, n in (("spotify", "Spotify"), ("chrome", "Chrome"), ("msedge", "Edge"), ("firefox", "Firefox"),
                 ("308046b0af4a39cb", "Firefox"), ("zunemusic", "Windows Media Player"), ("vlc", "VLC"),
                 ("brave", "Brave"), ("opera", "Opera"), ("deezer", "Deezer"), ("amazon", "Amazon Music"),
                 ("applemusic", "Apple Music"), ("tidal", "TIDAL"), ("discord", "Discord")):
        if k in a:
            return n
    return re.sub(r"\.exe$|!.*$", "", aumid.split("\\")[-1]) or "Unbekannt"


def media_session(action, app=None):
    """play/pause/toggle/next/previous/stop für die laufende (oder eine bestimmte) Wiedergabe. False = nicht möglich."""
    if not IS_WIN:
        return False
    try:
        async def go():
            sessions = await _media_sessions()
            if app:
                a = _norm(app)
                sessions = [x for x in sessions if a in _norm(_app_label(x["app"])) or a in _norm(x["app"])
                            or a in _norm(x["title"])]
            if not sessions:
                return False
            if action == "play":
                sel = [x for x in sessions if not x["playing"]][:1] if not app else sessions[:1]
            elif action == "pause":
                sel = [x for x in sessions if x["playing"]]
            else:
                sel = ([x for x in sessions if x["playing"]] or sessions)[:1]
            if not sel:
                return action == "pause"                 # nichts läuft -> Pause ist schon erfüllt
            for x in sel:
                s = x["s"]
                fn = {"play": s.try_play_async, "pause": s.try_pause_async, "toggle": s.try_toggle_play_pause_async,
                      "next": s.try_skip_next_async, "previous": s.try_skip_previous_async,
                      "stop": s.try_stop_async}[action]
                await fn()
            return True
        return bool(_run(go()))
    except Exception:
        return False


def jetzt_laeuft(app=None, aktion="info"):
    """Was spielt gerade? Optional gezielt ein Programm steuern (aktion: pause/weiter/naechstes/vorheriges/stopp)."""
    if not IS_WIN:
        return "Fehler: Nur unter Windows."
    aktion = (aktion or "info").lower().replace("ä", "ae")
    if aktion != "info":
        act = {"pause": "pause", "weiter": "play", "abspielen": "play", "naechstes": "next",
               "vorheriges": "previous", "stopp": "stop", "umschalten": "toggle"}.get(aktion)
        if not act:
            return f"Fehler: Unbekannte Aktion '{aktion}'."
        if media_session(act, app):
            return {"pause": "Pausiert.", "play": "Läuft.", "next": "Nächster Titel.", "previous": "Vorheriger Titel.",
                    "stop": "Gestoppt.", "toggle": "Umgeschaltet."}[act]
        if app:
            return f"Fehler: Bei '{app}' läuft gerade keine steuerbare Wiedergabe."
        _keys({"pause": "playpause", "play": "playpause", "next": "nexttrack", "previous": "prevtrack",
               "stop": "stop", "toggle": "playpause"}[act])
        return "Erledigt."
    try:
        sessions = _run(_media_sessions())
    except Exception as e:
        return f"Das kann ich gerade nicht auslesen ({type(e).__name__})."
    if not sessions:
        return "Gerade läuft keine Musik und kein Video."
    lines = [f"- {_app_label(x['app'])}: {x['title'] or '(ohne Titel)'}" + (f" – {x['artist']}" if x["artist"] else "")
             + (" (läuft)" if x["playing"] else " (pausiert)") for x in sessions]
    return "Wiedergabe:\n" + "\n".join(lines)
