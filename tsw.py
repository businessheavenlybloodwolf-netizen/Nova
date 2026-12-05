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
POLL = 0.25                  # Sekunden zwischen zwei Abfragen, solange ein Tablet zuschaut
IDLE_AFTER = 15              # so lange nach der letzten Tablet-Abfrage weiterlesen, dann Pause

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

    async def get(self, path):
        r = await self.client.get(f"{URL}/get/{path}", headers={"DTGCommKey": self.key}, timeout=1.5)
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
        r = await self.client.get(f"{URL}/list/{path}".rstrip("/"), headers={"DTGCommKey": self.key}, timeout=3)
        return r.json()

    async def info(self):
        try:
            r = await self.client.get(f"{URL}/info", headers={"DTGCommKey": self.key}, timeout=2)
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
        self.client = self.client or httpx.AsyncClient()
        while time.time() - self.wanted < IDLE_AFTER:
            try:
                if not self.key and not self._load_key():
                    self._fail(self._no_key_msg())
                    await asyncio.sleep(3)
                    continue
                await self._read()
                await asyncio.sleep(POLL)
            except PermissionError:
                # Schlüssel passt nicht zum laufenden Teil (z. B. TSW 6 offen, Schlüssel von TSW 5) -> nächsten
                self.tried.add(str(self.key_path))
                self.key = ""
                self.good.clear()
                self._fail(f"{self.game}: Schlüssel passt nicht – probiere den nächsten Teil …")
                await asyncio.sleep(0.5)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                self.key = ""                    # beim nächsten Start neu suchen (anderer Teil?)
                self._fail("Train Sim World läuft nicht (oder ohne Startoption -HTTPAPI)")
                await asyncio.sleep(2)
            except Exception as e:
                self._fail(f"Train Sim World: {e}")
                await asyncio.sleep(1)

    def _fail(self, msg):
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
            if self.misses[name] < 8:              # kurz weg (Zugwechsel, Menü) – nicht gleich vergessen
                return None, conv
            self.good.pop(name, None)
        for path, conv in self.paths.get(name, []):
            v = await self.get(path)
            if v is not None:
                self.good[name] = (path, conv)
                self.misses[name] = 0
                return v, conv
        return None, ""

    async def _read(self):
        names = list(self.paths)
        res = await asyncio.gather(*(self._fetch(n) for n in names), return_exceptions=True)
        raw, conv = {}, {}
        for n, r in zip(names, res):
            if isinstance(r, PermissionError):
                raise r
            if not isinstance(r, Exception) and r[0] is not None:
                raw[n], conv[n] = r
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
            if s.get("speed") is None:              # Ausweich: Geschwindigkeit aus der Streckenhilfe
                k = next((k for k in aid if "speed" in k and "limit" not in k and _num(aid[k]) is not None), "")
                if k:
                    s["speed"] = abs(_kmh(_num(aid[k]), key=k))
            lim_key = next((k for k in aid if "speedlimit" in k and "next" not in k and "dist" not in k
                            and _num(aid[k]) is not None), "")
            nxt_key = next((k for k in aid if "nextspeedlimit" in k and "dist" not in k and _num(aid[k]) is not None), "")
            s["limit"] = _kmh(_num(aid[lim_key]), key=lim_key) if lim_key else None
            s["next_limit"] = _kmh(_num(aid[nxt_key]), key=nxt_key) if nxt_key else None
            d = _pick(aid, "dist", "speedlimit")
            s["next_limit_dist"] = d / 100 if d and d > 20000 else d      # cm -> m, falls das Spiel cm liefert
            s["gradient"] = _pick(aid, "gradient")
            sig = _pick(aid, "signal", "dist")
            s["signal_dist"] = sig / 100 if sig and sig > 20000 else sig
            s["signal"] = next((str(v) for k, v in aid.items() if "aspect" in k or ("signal" in k and "state" in k)), "")
            s["time"] = next((str(v) for k, v in aid.items() if k.startswith("time.") and ("localtime" in k or "iso" in k)), "")
        s["driving"] = s.get("speed") is not None
        if not s["driving"]:
            s["error"] = f"{self.game} verbunden – warte, bis du einen Zug fährst …"
        self.state = s

    # ---- Steuern (nur Tablet-Version): Hebel im Führerstand setzen ----
    # Die Bedienelemente heißen je nach Zug anders ("Throttle(Lever)", "MasterController", "TrainBrake" …).
    # Deshalb wird die Liste des aktuellen Zugs nach Stichwörtern durchsucht und das Ergebnis gemerkt.
    CONTROL_WORDS = {
        "power":    (("throttle", "masterController", "mastercontroller", "combinedthrottle", "power", "regulator",
                      "fahrschalter", "fahrbremshebel"), ("dynamicbrake", "lamp", "light", "indicator")),
        "brake":    (("trainbrake", "automaticbrake", "brakehandle", "brake"),
                     ("independent", "locobrake", "engine", "dynamic", "park", "hand", "lamp", "light", "indicator", "test")),
        "reverser": (("reverser", "direction", "fahrtrichtung"), ("lamp", "light", "indicator")),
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
        """Bedienelemente des aktuellen Zugs suchen -> {"power": "Throttle(Lever)", …}."""
        self.client = self.client or httpx.AsyncClient()
        if not self.key and not self._load_key():
            raise RuntimeError(self._no_key_msg())
        names = self._names(await self.list("CurrentDrivableActor"))
        found = {}
        for kind, (want, deny) in self.CONTROL_WORDS.items():
            for w in want:
                hit = next((n for n in names if w.lower() in n.lower().replace("_", "")
                            and not any(d in n.lower() for d in deny)), None)
                if hit:
                    found[kind] = hit
                    break
        self.controls = found
        self.controls_for = self.state.get("game", "")
        return found

    async def set_control(self, kind, value):
        """Hebel setzen: kind = power/brake/reverser, value meist 0..1 (Richtung -1/0/1)."""
        if not getattr(self, "controls", None) or kind not in self.controls:
            await self.discover()
        node = self.controls.get(kind)
        if not node:
            raise RuntimeError({"power": "Fahrschalter", "brake": "Bremshebel", "reverser": "Richtungswender"}[kind]
                               + " in diesem Zug nicht gefunden")
        path = f"CurrentDrivableActor/{node}.InputValue"
        r = await self.client.patch(f"{URL}/set/{path}", params={"Value": f"{float(value):.3f}"},
                                    headers={"DTGCommKey": self.key}, timeout=2)
        try:
            ok = str(r.json().get("Result", "")).lower() in ("success", "ok")
        except ValueError:
            ok = r.status_code < 300
        if not ok:
            self.controls = {}                         # Zug gewechselt? Beim nächsten Mal neu suchen
            raise RuntimeError(f"Spiel hat '{node}' nicht angenommen")
        return node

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
