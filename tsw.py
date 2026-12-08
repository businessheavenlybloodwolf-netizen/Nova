"""Train Sim World: Live-Daten aus der offiziellen Schnittstelle des Spiels (nur für die Tablet-Version).

Funktioniert mit jedem Teil, der die Schnittstelle hat (Steam und Epic): Nova sucht die Schlüssel aller
installierten Teile (TrainSimWorld, TrainSimWorld2 … TrainSimWorld7, auch …EGS) und nimmt den, den das
gerade laufende Spiel annimmt. Teile ganz ohne Schnittstelle liefern keine Daten – das wird angezeigt.

Das Spiel muss mit dem Startparameter -HTTPAPI laufen (Steam -> Train Sim World -> Eigenschaften ->
Startoptionen). Es lauscht dann auf http://127.0.0.1:31270 und verlangt den Schlüssel aus
Dokumente\\My Games\\TrainSimWorld<N>\\Saved\\Config\\CommAPIKey.txt im Header "DTGCommKey".

Welche Datenpfade das Spiel genau anbietet, ist je nach Version/Zug verschieden. Deshalb stehen
die Pfade in PATHS (änderbar per tsw_paths.json im Nova-Datenordner) und die Antworten werden
großzügig ausgewertet: aus "Values" wird die erste passende Zahl genommen.
"""
import asyncio
import json
import os
import re
import time
from pathlib import Path

import httpx

URL = os.getenv("TSW_URL", "http://127.0.0.1:31270")
POLL = 0.25                  # Sekunden zwischen zwei Durchläufen, solange ein Tablet zuschaut
IDLE_AFTER = 15              # so lange nach der letzten Tablet-Abfrage weiterlesen, dann Pause
STALE = 3.0                  # so lange gilt ein Wert noch, wenn eine Abfrage mal ausfällt (kein Flackern)
CONNECT_FAILS = 3            # erst nach so vielen Fehlversuchen hintereinander gilt das Spiel als weg
PLATFORM_TOL = 20            # so viele Meter vor dem Bahnsteig zählt die Zugspitze schon als "am Bahnsteig"
RETRY_UNKNOWN = 10.0         # Werte, die dieser Zug gar nicht hat, erst nach so vielen Sekunden neu suchen
TRANSIENT = (httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.WriteError,
             httpx.PoolTimeout, httpx.WriteTimeout)

# Wie oft ein Wert gelesen wird (jeder n-te Durchlauf). Die Schnittstelle des Spiels ist langsam und
# verträgt keine Anfrageschwälle – deshalb nacheinander und nur so oft wie nötig.
EVERY = {"speed": 1, "power": 1, "brake": 1, "reverser": 1, "aid": 4, "signal": 4, "time": 20, "player": 0}

# Name -> Liste möglicher Pfade (je nach Train-Sim-World-Teil/Zug heißen sie anders). Der erste, der
# antwortet, wird gemerkt. Umrechnung "ms" = Meter/Sekunde -> km/h, "aid" = Datenblock zum Durchsuchen.
PATHS = {
    "speed":    [("CurrentDrivableActor.Function.HUD_GetSpeed", "ms"),
                 ("CurrentFormation/0.Function.HUD_GetSpeed", "ms")],
    "power":    [("CurrentDrivableActor.Function.HUD_GetPowerHandle", ""),
                 ("CurrentDrivableActor.Function.HUD_GetThrottle", ""),
                 ("CurrentDrivableActor/Throttle(Lever).InputValue", "")],
    "brake":    [("CurrentDrivableActor.Function.HUD_GetTrainBrakeHandle", ""),
                 ("CurrentDrivableActor.Function.HUD_GetBrakeHandle", ""),
                 ("CurrentDrivableActor/TrainBrake(Lever).InputValue", "")],
    "reverser": [("CurrentDrivableActor.Function.HUD_GetDirection", ""),
                 ("CurrentDrivableActor.Function.HUD_GetReverser", ""),
                 ("CurrentDrivableActor/Reverser(Lever).InputValue", "")],
    "aid":      [("DriverAid.Data", "aid")],          # Streckendaten: Geschwindigkeitsbegrenzung, Steigung …
    "signal":   [("DriverAid.TrackData", "aid")],     # nächstes Signal / Halt
    "player":   [("DriverAid.PlayerInfo", "aid")],    # Ausweich-Quelle für die Geschwindigkeit
    "time":     [("TimeOfDay.Data", "aid")],
}

# Zugdetails (Tablet-Ansicht ZUG): nur lesen, seltener als die Fahrdaten. Name -> (Pfad, alle n Sekunden).
# Die HUD_-Funktionen hat jeder Zug (Basisklasse), liefern aber je nach Zug nicht alles.
_A = "CurrentDrivableActor"
DETAIL = {
    "te":     (f"{_A}.Function.HUD_GetTractiveEffort", 1),
    "accel":  (f"{_A}.Function.HUD_GetAcceleration", 1),
    "gauge1": (f"{_A}.Function.HUD_GetBrakeGauge_1", 2),
    "gauge2": (f"{_A}.Function.HUD_GetBrakeGauge_2", 3),
    "amps":   (f"{_A}.Function.HUD_GetAmmeter", 2),
    "rpm":    (f"{_A}.Function.HUD_GetEngineRPM", 2),
    "slip":   (f"{_A}.Function.HUD_GetIsSlipping", 2),
    "sifa":   (f"{_A}.Function.HUD_GetAlerter", 1),
    "afb":    (f"{_A}.Function.HUD_GetSpeedControlTarget", 3),
    "lzb":    (f"{_A}.Function.HUD_GetMaxPermittedSpeed", 3),
    "tlock":  (f"{_A}.Function.HUD_GetIsTractionLocked", 3),
    "ebrake": (f"{_A}.Function.HUD_GetElectricBrakeHandle", 2),
    "mass":   (f"{_A}.Property.FormationTotalWeightKG", 30),
    "length": (f"{_A}/RailVehiclePhysicsComponent0.Function.GetFormationLength", 30),
    "cls":    (f"{_A}.ObjectClass", 30),
}
DETAIL_PER_TICK = 3          # höchstens so viele Detail-Abfragen pro Durchlauf (das Spiel ist langsam)


def game_name(folder):
    """'TrainSimWorld' -> 'Train Sim World', 'TrainSimWorld7EGS' -> 'Train Sim World 7 (Epic)'."""
    m = re.match(r"TrainSimWorld(\d*)(.*)", folder)
    if not m:
        return folder
    n, rest = m.groups()
    name = "Train Sim World" + (f" {n}" if n else "")
    if rest:
        name += " (Epic)" if rest.upper().startswith("EGS") else f" ({rest})"
    return name


def train_name(cls):
    """'RVM_DCZ_DB_BR612_A_C' -> 'BR 612', sonst den Klassennamen ohne Vor- und Nachsilben."""
    m = re.search(r"(?:BR|Class|class)_?(\d{2,4}[A-Za-z]?)", cls or "")
    if m:
        return ("BR " if cls[m.start()] in "B" else "Class ") + m.group(1)
    t = re.sub(r"^(RVM|BP|RV)_|_C$", "", cls or "")
    return t.replace("_", " ")[:24]


def _doc_dirs():
    homes = [Path(os.environ.get("USERPROFILE", Path.home())) / "Documents", Path.home() / "Documents"]
    if os.environ.get("OneDrive"):
        homes.insert(0, Path(os.environ["OneDrive"]) / "Documents")
    seen, out = set(), []
    for h in homes:
        for d in (h / "My Games").glob("TrainSimWorld*"):
            r = d.resolve()
            if r not in seen and d.is_dir():
                seen.add(r)
                out.append(d)
    return out


def installed():
    """Alle Train-Sim-World-Teile mit Spielstand-Ordner: [(Name, Schlüsseldatei oder None)], neueste zuerst."""
    out = []
    for d in _doc_dirs():
        f = d / "Saved" / "Config" / "CommAPIKey.txt"
        out.append((game_name(d.name), f if f.is_file() else None, d.stat().st_mtime))
    out.sort(key=lambda x: max(x[2], x[1].stat().st_mtime if x[1] else 0), reverse=True)
    return [(n, f) for n, f, _ in out]


def key_file():
    """Schlüsseldatei des zuletzt benutzten Teils (für Rückwärtskompatibilität)."""
    return next((f for _, f in installed() if f), None)


def _num(v):
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:[.,]\d+)?", v)
        return float(m.group().replace(",", ".")) if m else None
    if isinstance(v, dict):
        for k in ("value", "Value"):
            if k in v:
                return _num(v[k])
    return None


def _flat(obj, prefix=""):
    """Verschachtelte Antwort zu {"a.b.c": wert} plätten (Schlüssel klein geschrieben)."""
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(_flat(v, f"{prefix}{str(k).lower()}."))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_flat(v, f"{prefix}{i}."))
    else:
        out[prefix.rstrip(".")] = obj
    return out


def _game_sec(t):
    """Spielzeit "…T13:05:20…" in Sekunden seit Mitternacht."""
    m = re.search(r"T(\d\d):(\d\d):(\d\d)", str(t or ""))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def _clock_sec(v):
    """Uhrzeit aus "…T13:05:20…" oder "13:05(:20)" in Sekunden seit Mitternacht."""
    m = re.search(r"(?:T|^|\s)(\d\d?):(\d\d)(?::(\d\d))?", str(v or ""))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3) or 0) if m else None


def _dsec(a, b):
    """a − b in Sekunden, über Mitternacht hinweg (−12 h … +12 h)."""
    return (a - b + 43200) % 86400 - 43200


def _pick(flat, *words, unit=None):
    """Ersten Wert, dessen Schlüssel alle Wörter enthält (und keins der ausgeschlossenen mit '!')."""
    want = [w for w in words if not w.startswith("!")]
    deny = [w[1:] for w in words if w.startswith("!")]
    for k, v in flat.items():
        if all(w in k for w in want) and not any(d in k for d in deny):
            n = _num(v)
            if n is not None:
                return n
    return None


def _kmh(v, flat=None, key=""):
    """Geschwindigkeitswerte der Streckenhilfe sind meist m/s; Schlüssel mit 'kph'/'mph' werden beachtet."""
    if v is None:
        return None
    if "mph" in key:
        return v * 1.609344
    if "kph" in key or "kmh" in key:
        return v
    return v * 3.6


class TSW:
    def __init__(self, extra_paths_file=None):
        self.client = None
        self.key = ""
        self.key_path = None
        self.game = ""
        self.tried = set()            # Schlüsseldateien, die das laufende Spiel abgelehnt hat
        self.task = None
        self.wanted = 0.0
        self.paths = {k: list(v) for k, v in PATHS.items()}
        self.good = {}                # Name -> Pfad, der zuletzt geantwortet hat
        self.misses = {}
        self.last = {}                # Name -> (Zeit, Wert, Umrechnung) – letzter gültiger Wert
        self.retry_at = {}            # Name -> Zeitpunkt, ab dem ein unbekannter Wert neu gesucht wird
        self.tick = 0
        self.conn_fails = 0
        self.controls = {}
        if extra_paths_file and Path(extra_paths_file).is_file():
            try:
                for k, v in json.loads(Path(extra_paths_file).read_text(encoding="utf-8")).items():
                    if isinstance(v, str):
                        v = [v, ""]
                    self.paths[k] = [tuple(v)] + self.paths.get(k, [])     # eigene Pfade zuerst probieren
            except Exception as e:
                print("tsw_paths.json fehlerhaft:", e)
        self.state = {"connected": False, "driving": False, "error": "noch nicht gestartet", "ts": 0}
        self.raw = {}
        self.detail = {}              # Name -> (Zeit, Wert) der Zugdetails
        self.detail_retry = {}        # Name -> Zeitpunkt, ab dem ein fehlender Wert neu gefragt wird
        self.cands, self.ranges = {}, {}
        self._route_reset()

    # ---- Verbindung ----
    def _load_key(self):
        """Nächsten noch nicht abgelehnten Schlüssel nehmen (zuletzt benutzter Teil zuerst)."""
        games = installed()
        cand = [(n, f) for n, f in games if f and str(f) not in self.tried]
        if not cand and self.tried:            # alle durch: von vorn (Spiel könnte gewechselt haben)
            self.tried.clear()
            cand = [(n, f) for n, f in games if f]
        if not cand:
            self.key = ""
            return False
        self.game, self.key_path = cand[0]
        self.key = self.key_path.read_text(encoding="utf-8-sig").strip()
        return bool(self.key)

    def _no_key_msg(self):
        games = installed()
        if not games:
            return "Kein Train Sim World gefunden. Spiel einmal mit der Startoption -HTTPAPI starten."
        names = ", ".join(n for n, _ in games)
        return (f"Gefunden: {names} – aber ohne Datenschlüssel. Spiel mit der Startoption -HTTPAPI starten "
                "(Steam/Epic → Eigenschaften → Startoptionen). Ältere Teile ohne diese Schnittstelle liefern keine Daten.")

    def _new_client(self):
        # wenige, langlebige Verbindungen: das Spiel bedient Anfragen nacheinander
        return httpx.AsyncClient(limits=httpx.Limits(max_connections=2, max_keepalive_connections=1))

    async def _reset_client(self):
        old, self.client = self.client, self._new_client()
        if old is not None:
            try:
                await old.aclose()
            except Exception:
                pass

    async def _request(self, method, url, **kw):
        """Anfrage ans Spiel; bricht die Verbindung kurz ab (passiert bei TSW öfter), einmal neu versuchen."""
        if self.client is None:
            self.client = self._new_client()
        try:
            return await self.client.request(method, url, **kw)
        except TRANSIENT:
            await self._reset_client()
            return await self.client.request(method, url, **kw)

    async def get(self, path):
        r = await self._request("GET", f"{URL}/get/{path}", headers={"DTGCommKey": self.key}, timeout=2.0)
        if r.status_code in (401, 403):
            raise PermissionError("Schlüssel abgelehnt")
        try:
            j = r.json()
        except ValueError:
            return None
        if r.status_code >= 400 or str(j.get("Result", "Success")).lower() not in ("success", "ok"):
            return None
        return j.get("Values", j)

    async def list(self, path=""):
        r = await self._request("GET", f"{URL}/list/{path}".rstrip("/"), headers={"DTGCommKey": self.key}, timeout=4)
        return r.json()

    async def info(self):
        try:
            r = await self._request("GET", f"{URL}/info", headers={"DTGCommKey": self.key}, timeout=2)
            return r.json()
        except Exception:
            return None

    # ---- Abfrage-Schleife ----
    def touch(self):
        """Ein Tablet schaut zu: Daten lesen (startet die Schleife bei Bedarf)."""
        self.wanted = time.time()
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._loop())

    async def _loop(self):
        self.client = self.client or self._new_client()
        while time.time() - self.wanted < IDLE_AFTER:
            try:
                if not self.key and not self._load_key():
                    self._fail(self._no_key_msg())
                    await asyncio.sleep(3)
                    continue
                await self._read()
                self.conn_fails = 0
                await asyncio.sleep(POLL)
            except PermissionError:
                # Schlüssel passt nicht zum laufenden Teil (z. B. TSW 6 offen, Schlüssel von TSW 5) -> nächsten
                self.tried.add(str(self.key_path))
                self.key = ""
                self._forget()
                self._fail(f"{self.game}: Schlüssel passt nicht – probiere den nächsten Teil …")
                await asyncio.sleep(0.5)
            except (httpx.ConnectError, httpx.ConnectTimeout) + TRANSIENT as e:
                # einzelne Aussetzer überbrücken; erst nach mehreren Fehlschlägen hintereinander "nicht verbunden"
                self.conn_fails += 1
                if self.conn_fails >= CONNECT_FAILS:
                    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
                        self.key = ""            # Spiel neu gestartet / anderer Teil? Schlüssel neu suchen
                        self._forget()
                        self._fail("Train Sim World läuft nicht (oder ohne Startoption -HTTPAPI)")
                    else:
                        self._fail("Train Sim World antwortet gerade nicht (lädt es noch?)")
                    await asyncio.sleep(2)
                else:
                    await asyncio.sleep(0.5)
            except Exception as e:
                self._fail(f"Train Sim World: {e}")
                await asyncio.sleep(1)

    def _forget(self):
        """Alles Zug-Spezifische vergessen (anderer Teil, anderer Zug)."""
        self.good.clear()
        self.misses.clear()
        self.last.clear()
        self.retry_at.clear()
        self.controls = {}
        self.detail, self.detail_retry = {}, {}
        self._route_reset()

    def _fail(self, msg):
        if self.state.get("connected") or self.state.get("error") != msg:
            print("TSW:", msg)
        self.state = {"connected": False, "driving": False, "error": msg, "ts": time.time(), "game": self.game}

    async def _fetch(self, name):
        """Wert für einen Namen holen; unbekannt -> alle möglichen Pfade probieren und den ersten merken."""
        if name in self.good:
            path, conv = self.good[name]
            v = await self.get(path)
            if v is not None:
                self.misses[name] = 0
                return v, conv
            self.misses[name] = self.misses.get(name, 0) + 1
            if self.misses[name] < 12:             # kurz weg (Zugwechsel, Menü, Ladebildschirm) – nicht gleich vergessen
                return None, conv
            self.good.pop(name, None)
            if name == "speed":
                self.controls = {}                 # vermutlich anderer Zug: Hebel beim nächsten Mal neu suchen
        if time.time() < self.retry_at.get(name, 0):
            return None, ""                        # dieser Zug hat den Wert nicht – nicht dauernd nachfragen
        for path, conv in self.paths.get(name, []):
            v = await self.get(path)
            if v is not None:
                self.good[name] = (path, conv)
                self.misses[name] = 0
                self.retry_at.pop(name, None)
                return v, conv
        self.retry_at[name] = time.time() + RETRY_UNKNOWN
        return None, ""

    async def _read(self):
        self.tick += 1
        now = time.time()
        got_any = False
        for n in self.paths:
            every = EVERY.get(n, 4)
            fresh = self.last.get(n)
            if every == 0:                          # Ausweich-Quellen nur, wenn die Hauptquelle fehlt
                sp = self.last.get("speed")
                if sp and now - sp[0] < STALE:
                    continue
                every = 4
            if fresh and self.tick % every and now - fresh[0] < STALE:
                continue                            # noch frisch genug, diesmal nicht fragen
            try:
                v, c = await self._fetch(n)
            except PermissionError:
                raise
            except TRANSIENT:
                continue                            # Aussetzer bei einem Wert: alten Wert weiter benutzen
            if v is not None:
                self.last[n] = (now, v, c)
                got_any = True
        if not got_any and not any(now - t < STALE for t, _, _ in self.last.values()):
            await self.info_or_raise()
        raw, conv = {}, {}
        for n, (t, v, c) in list(self.last.items()):
            limit = STALE if EVERY.get(n, 4) <= 1 else STALE * 5
            if now - t < limit:
                raw[n], conv[n] = v, c
        self.raw = raw
        s = {"connected": True, "error": "", "ts": time.time(), "game": self.game}
        sp = raw.get("speed")
        if sp is not None:
            v = next((_num(x) for x in _flat(sp).values() if _num(x) is not None), None)
            s["speed"] = None if v is None else abs(v) * (3.6 if conv.get("speed") == "ms" else 1)
        for n in ("power", "brake", "reverser"):
            if n in raw:
                s[n] = next((_num(x) for x in _flat(raw[n]).values() if _num(x) is not None), None)
        aid = {}
        for n in ("aid", "signal", "player", "time"):
            if n in raw:
                aid.update(_flat(raw[n], n + "."))
        if aid:
            # Nur echte Zahlen sind Geschwindigkeiten: Ja/Nein-Felder wie "speedLimitSeen": true
            # würden sonst als 1 m/s (= 3,6 km/h) gelesen.
            def speed_val(k):
                return not isinstance(aid[k], bool) and _num(aid[k]) is not None
            if s.get("speed") is None:              # Ausweich: Geschwindigkeit aus der Streckenhilfe
                k = next((k for k in aid if "speed" in k and "limit" not in k and speed_val(k)), "")
                if k:
                    s["speed"] = abs(_kmh(_num(aid[k]), key=k))
            lim_key = next((k for k in aid if "speedlimit" in k and "next" not in k and "dist" not in k
                            and speed_val(k)), "")
            nxt_key = next((k for k in aid if "nextspeedlimit" in k and "dist" not in k and speed_val(k)), "")
            s["limit"] = _kmh(_num(aid[lim_key]), key=lim_key) if lim_key else None
            s["next_limit"] = _kmh(_num(aid[nxt_key]), key=nxt_key) if nxt_key else None
            d = _pick(aid, "dist", "speedlimit")
            s["next_limit_dist"] = d / 100 if d is not None else None    # die Streckenhilfe misst in cm
            s["gradient"] = _pick(aid, "gradient")
            sig = _pick(aid, "signal", "dist")
            s["signal_dist"] = sig / 100 if sig is not None else None
            s["signal"] = next((str(v) for k, v in aid.items() if "aspect" in k or ("signal" in k and "state" in k)), "")
            s["time"] = next((str(v) for k, v in aid.items() if k.startswith("time.") and "iso" in k), "") or \
                next((str(v) for k, v in aid.items() if k.startswith("time.") and "localtime" in k), "")
            s["sun_alt"] = next((_num(v) for k, v in aid.items() if k.startswith("time.") and "sunpositionaltitude" in k), None)
        s["driving"] = s.get("speed") is not None
        if s["driving"]:
            s["route"] = self._route(raw, s, now)
            await self._read_detail(now)
            s["train"] = self._train(s, now)
        if not s["driving"]:
            s["error"] = f"{self.game} verbunden – warte, bis du einen Zug fährst …"
        if s["driving"] != self.state.get("driving") or not self.state.get("connected"):
            print("TSW:", f"{self.game}: Zug erkannt" if s["driving"] else s["error"])
        self.state = s

    # ---- Zugdetails ----
    async def _read_detail(self, now):
        """Die fälligsten Detailwerte lesen (höchstens DETAIL_PER_TICK pro Durchlauf)."""
        due = []
        for n, (path, every) in DETAIL.items():
            if now < self.detail_retry.get(n, 0):
                continue
            t = self.detail.get(n, (0, None))[0]
            if now - t >= every:
                due.append((t, n, path))
        for _, n, path in sorted(due)[:DETAIL_PER_TICK]:
            try:
                v = await self.get(path)
            except PermissionError:
                raise
            except TRANSIENT:
                continue
            if v is None:
                self.detail_retry[n] = now + 30           # hat dieser Zug nicht
                self.detail.pop(n, None)
            else:
                self.detail[n] = (now, v)

    def _dv(self, name, *words, now=None):
        """Zahl aus einem Detailwert (Schlüssel enthält alle Wörter, klein geschrieben)."""
        t, v = self.detail.get(name, (0, None))
        if v is None or (now and now - t > 15 + DETAIL[name][1] * 3):
            return None
        f = _flat(v)
        if not words:
            return next((_num(x) for x in f.values() if _num(x) is not None), None)
        return _pick(f, *words)

    def _train(self, s, now):
        d = lambda *a: self._dv(*a, now=now)
        sp = s.get("speed") or 0
        self.trip["vmax"] = max(self.trip["vmax"], sp)
        out = {"vmax_trip": round(self.trip["vmax"])}
        te, be = d("te", "tractive"), d("te", "brake")
        if te is not None:
            out["te_kn"] = round(te / 1000, 1)
        if be is not None:
            out["be_kn"] = round(be / 1000, 1)
        a = d("accel")
        if a is not None:
            out["accel"] = round(a, 2)
        for g in ("gauge1", "gauge2"):
            w, r = d(g, "white"), d(g, "red")
            if w or r:                                      # beide 0: diese Anzeige gibt es nicht
                out[g] = [round((w or 0) / 1e5, 2), round((r or 0) / 1e5, 2)]
        amps = d("amps", "amps")
        if amps is not None:
            out["amps"] = round(amps)
        rpm = d("rpm", "needle1")
        if rpm:
            out["rpm"] = round(rpm)
        slip = d("slip", "slip")
        if slip is not None:
            out["slip"] = bool(slip)
        st, en = d("sifa", "state"), d("sifa", "enabled")
        if st is not None:
            out["sifa"] = int(st)
            out["sifa_on"] = bool(en) if en is not None else True
        if d("afb", "active"):
            v = d("afb", "speed")
            out["afb"] = round(v * 3.6) if v is not None else None
        if d("lzb", "active"):
            mx, wn = d("lzb", "maxspeed"), d("lzb", "warning")
            out["lzb"] = round(mx * 3.6) if mx else None
            out["lzb_warn"] = round(wn * 3.6) if wn else None
        tl = d("tlock", "locked")
        if tl is not None:
            out["traction_lock"] = bool(tl)
        eb, eba = d("ebrake", "position"), d("ebrake", "active")
        if eb is not None and eba:
            out["ebrake"] = eb
        m = d("mass")
        if m:
            out["mass_t"] = round(m / 1000)
        ln = d("length")
        if ln:
            out["length_m"] = round(ln)
        cls = self.detail.get("cls", (0, None))[1]
        if cls:
            name = str(next(iter(_flat(cls).values()), "")) if isinstance(cls, dict) else str(cls)
            out["cls"] = train_name(name)
        return out

    # ---- Fahrplan: kommende Bahnsteige, Tunnel, Tempowechsel und Signale (aus der Streckenhilfe) ----
    # TSW liefert keine Kilometertafeln und keine Fahrplanzeiten. Deshalb: Kilometer ab Fahrtbeginn
    # (mitgezählt) und geschätzte Ankunft, wenn man jeweils so schnell fährt, wie erlaubt ist.
    def _route_reset(self):
        self.odo_m, self.odo_t = 0.0, None
        self.passed, self.near, self.pend = [], {}, {}
        self.slow_ends = set()
        self.plan = {}
        self.trip = {"vmax": 0.0}

    @staticmethod
    def _clean_name(n):
        n = re.sub(r"\s+Bstg\.?(\s*\d+[a-z]?)?$", "", str(n or "").strip())
        return n

    def _route(self, raw, s, now):
        speed_ms = (s.get("speed") or 0) / 3.6
        if self.odo_t is not None and now - self.odo_t < 5:
            self.odo_m += speed_ms * (now - self.odo_t)
        self.odo_t = now
        track, aid = raw.get("signal"), raw.get("aid")
        items, seen, gleise = [], set(), {}
        for m in (track.get("markers") or []) if isinstance(track, dict) else []:   # Gleise je Station zählen
            if str(m.get("markerType", "")) == "Platform":
                full = m.get("markerName") or m.get("stationName") or ""
                g = re.search(r"Bstg\.?\s*(\d+[a-z]?)$", full)
                gleise.setdefault(self._clean_name(full), set()).add(g.group(1) if g else full)
        for m in (track.get("markers") or []) if isinstance(track, dict) else []:
            kind = str(m.get("markerType", ""))
            if kind not in ("Platform", "Tunnel"):
                continue                           # "Destination" sind interne Streckenabschnitte
            full = m.get("markerName") or m.get("stationName") or ""
            dist = _num(m.get("distanceToStationCM"))
            if not full or dist is None or full in seen:
                continue
            seen.add(full)
            g = re.search(r"Bstg\.?\s*(\d+[a-z]?)$", full)
            # Soll-Ankunft, falls das Spiel sie an der Markierung mitliefert (bisher in keiner Aufzeichnung gesehen)
            sched = next((_clock_sec(v) for k, v in m.items() if re.search(r"arriv|sched|due", str(k), re.I)
                          and isinstance(v, str) and _clock_sec(v) is not None), None)
            items.append({"type": "stop" if kind == "Platform" else "tunnel", "name": self._clean_name(full),
                          "sched": sched,
                          "track": g.group(1) if g else "", "dist": dist / 100,
                          "len": round((_num(m.get("platformLength")) or 0) / 100), "key": full,
                          # mehrere Bahnsteiggleise = Bahnhof, eines = Haltepunkt (nur geschätzt aus den Markierungen)
                          # Bahnhof nur, wenn sicher: mehrere Bahnsteiggleise gemeldet oder "Hbf"/"Bf" im Namen.
                          # Sonst bleibt es offen (TSW meldet meist nur das eigene Gleis).
                          "kind": "bf" if kind == "Platform" and (len(gleise.get(self._clean_name(full), ())) > 1 or
                                                                  re.search(r"\b(Hbf|Bf|Bahnhof)\b", full)) else ""})
        items += self._grades(track)
        if isinstance(aid, dict):
            last = (s.get("limit") or 0)
            for l in aid.get("nextSpeedLimits") or []:
                v = _num((l.get("value") or {}).get("value") if isinstance(l.get("value"), dict) else l.get("value"))
                d = _num(l.get("distanceToNextSpeedLimit"))
                if v is None or d is None or v > 1e6:
                    continue
                kmh = round(v * 3.6)
                rt = str(l.get("restrictionType", "")).lower()
                temp = any(w in rt for w in ("temp", "tsr", "slow", "caution", "possession"))
                if kmh != round(last) or temp:
                    items.append({"type": "limit", "kmh": kmh, "dist": d / 100, "prev": round(last), "temp": temp})
                    last = kmh
            self._mark_slow([it for it in items if it["type"] == "limit"])
            first = True
            for g in aid.get("nextSignals") or []:
                d = _num(g.get("distanceToNextSignal"))
                if d is not None:
                    items.append({"type": "signal", "aspect": str(g.get("value", "")), "dist": d / 100,
                                  "permissive": bool(first and aid.get("bSignalIsPermissive"))})
                    first = False
        items.sort(key=lambda x: x["dist"])
        # geschätzte Fahrzeit bis zu jedem Punkt: Abschnitte mit dem jeweils erlaubten Tempo
        lim = max(s.get("limit") or 0, 30)
        pos, t = 0.0, 0.0
        for it in items:
            t += max(0.0, it["dist"] - pos) / (lim * 0.85 / 3.6)   # selten genau Höchsttempo: 85 % angenommen
            pos = max(pos, it["dist"])
            it["eta_s"] = round(t)
            it["km"] = round((self.odo_m + it["dist"]) / 1000, 2)
            if it["type"] == "limit":
                lim = max(it["kmh"], 30)
        gnow = _game_sec(s.get("time"))
        for it in items:
            if it["type"] == "stop" and gnow is not None:
                # Soll-Ankunft: vom Spiel, sonst die erste Schätzung, wenn der Halt auftaucht. Sie bleibt fest.
                # Verspätung erst, wenn diese Zeit überschritten ist und wir noch nicht da sind – vorher nichts.
                if it.get("sched") is not None:
                    self.plan[it["key"]] = it["sched"]
                plan = self.plan.setdefault(it["key"], (gnow + it["eta_s"]) % 86400)
                it["plan_s"] = plan
                late = _dsec(gnow, plan)
                it["delay_s"] = late if late >= 60 and it["dist"] > it["len"] + PLATFORM_TOL else None
            it.pop("sched", None)
            if self._must_brake(it, speed_ms):
                it["brake"] = True
        self._track_passed(items, s, speed_ms, gnow)
        vmax = None
        if isinstance(aid, dict):
            for k in ("formationMaxSpeed", "serviceMaxSpeed"):
                v = aid.get(k)
                v = _num(v.get("value") if isinstance(v, dict) else v)
                if v and 1 < v < 1e4:
                    vmax = round(v * 3.6) if vmax is None else min(vmax, round(v * 3.6))
        # Standort am Bahnsteig: Zugspitze irgendwo am Bahnsteig oder bis 20 m davor. TSW liefert nur die
        # Entfernung bis zum Bahnsteigende, nicht den Haltepunkt, den das Spiel anzeigt – deshalb großzügig.
        here = next((it for it in items if it["type"] == "stop" and it["dist"] <= it["len"] + PLATFORM_TOL), None)
        at = {"name": here["name"], "track": here["track"], "kind": here["kind"]} if here else None
        return {"odo_km": round(self.odo_m / 1000, 2), "ahead": items[:30], "passed": self.passed[-10:],
                "time": s.get("time", ""), "vmax": vmax, "at": at}

    @staticmethod
    def _must_brake(it, speed_ms):
        """Grob: Bremsweg bei 0,6 m/s² plus 4 s Reaktion – reicht die Entfernung gerade noch?"""
        if it["type"] == "signal" and "stop" in it.get("aspect", "").lower():
            target = 0.0
        elif it["type"] == "limit":
            target = it["kmh"] / 3.6
        else:
            return False
        if speed_ms <= target + 0.5:
            return False
        need = (speed_ms ** 2 - target ** 2) / (2 * 0.6) + speed_ms * 4
        return it["dist"] <= need

    @staticmethod
    def _grades(track):
        """Neigungswechsel aus dem Höhenprofil (Höhe und Abstand in cm). Gleichmäßige Abschnitte werden
        zusammengefasst; gemeldet wird erst eine Änderung ab 3 ‰ auf mindestens 300 m (kürzere sind meist Brücken)."""
        th = track.get("trackHeights") if isinstance(track, dict) else None
        pts = sorted(((_num(p.get("distanceToHeight")), _num(p.get("height"))) for p in th or [] if isinstance(p, dict)),
                     key=lambda x: x[0] if x[0] is not None else 0)
        pts = [(d / 100, h / 100) for d, h in pts if d is not None and h is not None]
        runs = []                                  # [start_m, end_m, Höhe_start, Höhe_ende]
        for (d0, h0), (d1, h1) in zip(pts, pts[1:]):
            if d1 - d0 < 1:
                continue
            g = (h1 - h0) / (d1 - d0) * 1000
            if runs:
                r = runs[-1]
                rg = (r[3] - r[2]) / max(1, r[1] - r[0]) * 1000
                if abs(g - rg) < 3:
                    r[1], r[3] = d1, h1
                    continue
            runs.append([d0, d1, h0, h1])
        out, last = [], None
        for a, b, ha, hb in runs:
            g = round((hb - ha) / max(1, b - a) * 1000)
            if abs(g) < 2:
                g = 0
            if b - a < 300 or (last is not None and abs(g - last) < 3):
                continue
            if last is not None or g != 0:
                out.append({"type": "grade", "permille": g, "dist": a, "len": round(b - a)})
            last = g
        return out[:8]

    def _mark_slow(self, limits):
        """Langsamfahrstellen erkennen: Das Tempo fällt und steigt nach höchstens 3 km wieder auf den alten Wert
        (oder die Strecke meldet die Beschränkung selbst als vorübergehend). Das Ende wird über die Position
        gemerkt, damit es auch noch angezeigt wird, wenn man schon in der Langsamfahrstelle ist."""
        limits.sort(key=lambda x: x["dist"])
        for i, a in enumerate(limits):
            if not (a["temp"] or a["kmh"] < a["prev"]):
                continue
            end = next((b for b in limits[i + 1:] if b["kmh"] >= a["prev"] or (a["temp"] and b["kmh"] > a["kmh"])), None)
            if end is None and not a["temp"]:
                continue
            if end is not None and end["dist"] - a["dist"] > 3000 and not a["temp"]:
                continue
            a["slow"] = True
            if end is not None:
                a["slow_len"] = round(end["dist"] - a["dist"])
                self.slow_ends.add(round(self.odo_m + end["dist"]))
        for b in limits:
            if any(abs(self.odo_m + b["dist"] - p) < 40 for p in self.slow_ends):
                b["slow_end"] = True
        self.slow_ends = {p for p in self.slow_ends if p > self.odo_m - 50}

    def _track_passed(self, items, s, speed_ms, gnow=None):
        """Bahnsteige merken, an denen man vorbeigekommen ist – mit Ankunft/Abfahrt, wenn man gehalten hat."""
        clock = str(s.get("time") or "")
        clock = re.sub(r"^.*T", "", clock)[:5]
        now_keys = {it["key"]: it for it in items if it["type"] == "stop"}
        for key, it in now_keys.items():
            n = self.near.setdefault(key, {"name": it["name"], "track": it["track"], "arr": "", "dep": "",
                                           "stopped": False, "close": False})
            if it["dist"] <= it["len"] + PLATFORM_TOL:   # Zugspitze am Bahnsteig (oder bis 20 m davor)
                n["close"] = True
                if speed_ms < 0.3 and not n["arr"]:
                    n["arr"], n["stopped"], n["arr_s"] = clock, True, gnow
                    n["delay_s"] = None if gnow is None or key not in self.plan else _dsec(gnow, self.plan[key])
                elif speed_ms >= 0.3 and n["arr"] and not n["dep"]:
                    n["dep"], n["dep_s"] = clock, gnow
                    self.plan = {}                 # neu planen ab hier: Schätzung gilt bis zum nächsten Halt
        names_ahead = {it["name"] for it in now_keys.values()}
        for key in [k for k in self.near if k not in now_keys]:
            n = self.near.pop(key)
            if n["close"]:                         # verschwunden, nachdem wir nah dran waren = vorbei
                if not n["dep"]:
                    n["dep"] = clock
                if n.get("delay_s") is None and key in self.plan and gnow is not None:
                    n["delay_s"] = _dsec(gnow, self.plan[key])     # durchgefahren: Zeitpunkt der Vorbeifahrt
                self.plan.pop(key, None)
                hs = n["dep_s"] - n["arr_s"] if n.get("dep_s") is not None and n.get("arr_s") is not None else None
                if hs is not None and hs < 0:
                    hs += 86400
                m = self.pend.get(n["name"])       # mehrere Bahnsteig-Markierungen je Station zusammenfassen
                if m:
                    m["arr"] = m["arr"] or n["arr"]
                    m["dep"] = n["dep"] or m["dep"]
                    m["halt"] = m["halt"] or n["stopped"]
                    m["track"] = m["track"] or n["track"]
                    m["halt_s"] = m["halt_s"] if m["halt_s"] is not None else hs
                    m["delay_s"] = m["delay_s"] if m["delay_s"] is not None else n.get("delay_s")
                else:
                    self.pend[n["name"]] = {"name": n["name"], "track": n["track"], "arr": n["arr"],
                                            "dep": n["dep"], "halt": n["stopped"], "halt_s": hs,
                                            "delay_s": n.get("delay_s")}
        for name in [k for k in self.pend if k not in names_ahead]:   # erst wenn die ganze Station hinter uns liegt
            e = self.pend.pop(name)
            e["km"] = round(self.odo_m / 1000, 2)
            self.passed.append(e)
        del self.passed[:-10]

    async def info_or_raise(self):
        """Gar nichts kam zurück: läuft das Spiel überhaupt noch? (wirft ConnectError, wenn nicht)"""
        r = await self._request("GET", f"{URL}/info", headers={"DTGCommKey": self.key}, timeout=2)
        if r.status_code in (401, 403):
            raise PermissionError("Schlüssel abgelehnt")

    # ---- Steuern (nur Tablet-Version): Hebel im Führerstand setzen ----
    # Die Bedienelemente heißen je nach Zug anders ("Throttle(Lever)", "MasterController", "TrainBrake" …).
    # Deshalb wird die Liste des aktuellen Zugs nach Stichwörtern durchsucht und das Ergebnis gemerkt.
    # Ausschlusswörter verhindern, dass ein Schalter erwischt wird (Batterie, Licht, Taste …) – wichtig, weil
    # set_control bei einem Hebel, der sich nicht bewegt, auch die weiteren Kandidaten probiert.
    _NOT_A_LEVER = ("lamp", "light", "indicator", "key", "switch", "button", "battery", "isolation", "dimmer",
                    "brightness", "cover", "guard", "afb", "cruise", "pzb", "lzb", "sifa", "horn", "door", "pantograph")
    CONTROL_WORDS = {
        "power":    (("throttle", "masterController", "mastercontroller", "combinedthrottle", "power", "regulator",
                      "fahrschalter", "fahrbremshebel"),
                     ("dynamicbrake", "transmission", "engine", "generator") + _NOT_A_LEVER),
        "brake":    (("trainbrake", "automaticbrake", "brakehandle", "brake"),
                     ("independent", "locobrake", "engine", "dynamic", "park", "handbrake", "test", "overcharge",
                      "magnetic", "emergency", "release", "apply", "bail", "throttle", "power") + _NOT_A_LEVER),
        "reverser": (("reverser", "direction", "fahrtrichtung"), _NOT_A_LEVER),
    }

    @staticmethod
    def _names(obj, out=None):
        """Alle Knotennamen aus einer /list-Antwort einsammeln (Aufbau je nach Spielversion verschieden)."""
        out = [] if out is None else out
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("NodeName", "Name") and isinstance(v, str):
                    out.append(v)
                else:
                    TSW._names(v, out)
        elif isinstance(obj, list):
            for v in obj:
                TSW._names(v, out)
        return out

    async def discover(self):
        """Bedienelemente des aktuellen Zugs suchen -> {"power": "Throttle(Lever)", …}.

        Pro Art werden alle passenden Knoten gemerkt (self.cands): nimmt das Spiel den ersten nicht an
        (falscher Hebel, z.B. eine Anzeige oder ein zweiter Führerstand), probiert set_control den nächsten."""
        self.client = self.client or self._new_client()
        if not self.key and not self._load_key():
            raise RuntimeError(self._no_key_msg())
        names = self._names(await self.list("CurrentDrivableActor"))
        if not names:
            raise RuntimeError("Kein Zug gefunden – sitzt du im Führerstand?")
        found, cands = {}, {}
        for kind, (want, deny) in self.CONTROL_WORDS.items():
            hits = []
            for w in want:
                for n in names:
                    if (w.lower() in n.lower().replace("_", "") and not any(d in n.lower() for d in deny)
                            and n not in hits):
                        hits.append(n)
            if hits:
                found[kind], cands[kind] = hits[0], hits
        self.controls, self.cands, self.ranges = found, cands, {}
        self.controls_for = self.state.get("game", "")
        if found:
            print("TSW: Hebel gefunden:", ", ".join(f"{k}={v}" for k, v in found.items()))
        return found

    async def _value(self, path):
        """Erste Zahl aus einer /get-Antwort (oder None)."""
        try:
            v = await self.get(path)
        except PermissionError:
            raise
        except Exception:
            return None
        if isinstance(v, dict):
            for x in _flat(v).values():
                n = _num(x)
                if n is not None:
                    return n
            return None
        return _num(v)

    async def _range(self, node):
        """Wertebereich eines Hebels (min, max). Viele Züge haben nicht 0..1 – z.B. kombinierte
        Fahr-/Bremshebel mit -1 (Bremse) .. 0 (Mitte) .. 1 (Fahren)."""
        if node in self.ranges:
            return self.ranges[node]
        base = f"CurrentDrivableActor/{node}.Function."
        lo = await self._value(base + "GetMinimumInputValue")
        hi = await self._value(base + "GetMaximumInputValue")
        r = (lo, hi) if lo is not None and hi is not None and hi > lo else (0.0, 1.0)
        self.ranges[node] = r
        olo = await self._value(base + "GetMinimumOutputValue")
        ohi = await self._value(base + "GetMaximumOutputValue")
        notches = await self._value(base + "GetNotchCount")
        print(f"TSW: Bereich {node}: Eingabe {r[0]:g} .. {r[1]:g}, Ausgabe {olo} .. {ohi}, Raststufen {notches}")
        return r

    @staticmethod
    def _target(kind, value, lo, hi):
        """Tablet-Wert (Fahren/Bremse 0..1, Richtung -1/0/1) in den Bereich des Hebels umrechnen."""
        value = float(value)
        if kind == "reverser":
            return max(lo, min(hi, value)) if lo < 0 else lo + (value + 1) / 2 * (hi - lo)
        value = max(0.0, min(1.0, value))
        if lo < -0.01 and hi > 0.01:                    # Mittelstellung 0: Fahren nach oben, Bremsen nach unten
            return value * hi if kind == "power" else value * lo
        return lo + value * (hi - lo)

    async def _set_node(self, kind, node, value):
        """Einen Knoten setzen; True, wenn das Spiel ihn angenommen hat und der Hebel sich bewegt hat."""
        lo, hi = await self._range(node)
        target = self._target(kind, value, lo, hi)
        path = f"CurrentDrivableActor/{node}.InputValue"
        before = await self._value(path)
        r = await self._request("PATCH", f"{URL}/set/{path}", params={"Value": f"{target:.3f}"},
                                headers={"DTGCommKey": self.key}, timeout=3)
        try:
            ok = str(r.json().get("Result", "")).lower() in ("success", "ok")
        except ValueError:
            ok = r.status_code < 300
        if not ok:
            return False
        if before is None:                             # nicht lesbar: Antwort des Spiels muss reichen
            return True
        await asyncio.sleep(0.15)
        after = await self._value(path)
        if after is None:
            return True
        tol = 0.15 * (hi - lo)                          # Raststufen: Hebel springt auf die nächste Stufe
        return abs(after - target) <= tol or abs(after - before) > 0.01 or abs(before - target) <= tol

    async def set_control(self, kind, value, _retry=True):
        """Hebel setzen: kind = power/brake/reverser, value meist 0..1 (Richtung -1/0/1)."""
        if not getattr(self, "controls", None) or kind not in self.controls:
            await self.discover()
        node = self.controls.get(kind)
        if not node:
            raise RuntimeError({"power": "Fahrschalter", "brake": "Bremshebel", "reverser": "Richtungswender"}[kind]
                               + " in diesem Zug nicht gefunden")
        order = [node] + [n for n in self.cands.get(kind, []) if n != node]
        for n in order[:4]:
            if await self._set_node(kind, n, value):
                if n != node:
                    print(f"TSW: {kind}: '{node}' reagiert nicht, nehme '{n}'")
                    self.controls[kind] = n
                return n
        if _retry:                                     # Zug gewechselt? Neu suchen und einmal nochmal probieren
            self.controls = {}
            return await self.set_control(kind, value, _retry=False)
        raise RuntimeError(f"Spiel hat '{node}' nicht angenommen")

    # ---- für Nova (Sprache) ----
    def summary(self):
        s = self.state
        if not s.get("driving"):
            return ""
        parts = [f"Aktuelle Geschwindigkeit {s['speed']:.0f} km/h"]
        if s.get("limit"):
            parts.append(f"erlaubt {s['limit']:.0f} km/h")
        if s.get("next_limit") and s.get("next_limit_dist"):
            parts.append(f"nächste Begrenzung {s['next_limit']:.0f} km/h in {s['next_limit_dist']:.0f} m")
        if s.get("signal"):
            parts.append(f"nächstes Signal: {s['signal']}" + (f" in {s['signal_dist']:.0f} m" if s.get("signal_dist") else ""))
        if s.get("gradient") is not None:
            parts.append(f"Steigung {s['gradient']:.1f}")
        return "Live-Daten aus Train Sim World (der Nutzer fährt gerade): " + ", ".join(parts) + "."
