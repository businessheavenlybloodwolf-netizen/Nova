"""Train Sim World: Live-Daten aus der offiziellen Schnittstelle des Spiels (nur für die Tablet-Version).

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

# Name -> (Pfad, Umrechnung). Umrechnung "ms" = Meter/Sekunde -> km/h.
PATHS = {
    "speed":   ("CurrentDrivableActor.Function.HUD_GetSpeed", "ms"),
    "power":   ("CurrentDrivableActor.Function.HUD_GetPowerHandle", ""),
    "brake":   ("CurrentDrivableActor.Function.HUD_GetTrainBrakeHandle", ""),
    "reverser": ("CurrentDrivableActor.Function.HUD_GetDirection", ""),
    "aid":     ("DriverAid.Data", "aid"),          # Streckendaten: Geschwindigkeitsbegrenzung, Steigung …
    "signal":  ("DriverAid.TrackData", "aid"),     # nächstes Signal / Halt (falls angeboten)
    "time":    ("TimeOfDay.Data", "aid"),
}


def key_file():
    """CommAPIKey.txt der neuesten installierten Train-Sim-World-Version suchen."""
    homes = [Path(os.environ.get("USERPROFILE", Path.home())) / "Documents", Path.home() / "Documents"]
    if os.environ.get("OneDrive"):
        homes.insert(0, Path(os.environ["OneDrive"]) / "Documents")
    found = []
    for h in homes:
        for d in (h / "My Games").glob("TrainSimWorld*"):
            f = d / "Saved" / "Config" / "CommAPIKey.txt"
            if f.is_file():
                found.append(f)
    return max(found, key=lambda f: f.stat().st_mtime) if found else None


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
        self.task = None
        self.wanted = 0.0
        self.paths = dict(PATHS)
        if extra_paths_file and Path(extra_paths_file).is_file():
            try:
                for k, v in json.loads(Path(extra_paths_file).read_text(encoding="utf-8")).items():
                    self.paths[k] = tuple(v) if isinstance(v, list) else (v, "")
            except Exception as e:
                print("tsw_paths.json fehlerhaft:", e)
        self.state = {"connected": False, "driving": False, "error": "noch nicht gestartet", "ts": 0}
        self.raw = {}

    # ---- Verbindung ----
    def _load_key(self):
        f = key_file()
        if f:
            self.key_path = f
            self.key = f.read_text(encoding="utf-8-sig").strip()
        return bool(self.key)

    async def get(self, path):
        r = await self.client.get(f"{URL}/get/{path}", headers={"DTGCommKey": self.key}, timeout=1.5)
        if r.status_code in (401, 403):
            self.key = ""                                # Schlüssel neu lesen (Spiel hat einen neuen erzeugt)
            raise PermissionError("Schlüssel abgelehnt")
        j = r.json()
        if str(j.get("Result", "Success")).lower() not in ("success", "ok"):
            return None
        return j.get("Values", j)

    async def list(self, path=""):
        r = await self.client.get(f"{URL}/list/{path}".rstrip("/"), headers={"DTGCommKey": self.key}, timeout=3)
        return r.json()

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
                    self._fail("Train Sim World: CommAPIKey.txt nicht gefunden (Spiel einmal mit -HTTPAPI starten)")
                    await asyncio.sleep(3)
                    continue
                await self._read()
                await asyncio.sleep(POLL)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                self._fail("Train Sim World läuft nicht (oder ohne Startoption -HTTPAPI)")
                await asyncio.sleep(2)
            except Exception as e:
                self._fail(f"Train Sim World: {e}")
                await asyncio.sleep(1)

    def _fail(self, msg):
        self.state = {"connected": False, "driving": False, "error": msg, "ts": time.time()}

    async def _read(self):
        names = list(self.paths)
        res = await asyncio.gather(*(self.get(self.paths[n][0]) for n in names), return_exceptions=True)
        raw = {}
        for n, r in zip(names, res):
            if isinstance(r, PermissionError):
                raise r
            if not isinstance(r, Exception) and r is not None:
                raw[n] = r
        self.raw = raw
        s = {"connected": True, "error": "", "ts": time.time()}
        sp = raw.get("speed")
        if sp is not None:
            flat = _flat(sp)
            v = next((_num(x) for x in flat.values() if _num(x) is not None), None)
            s["speed"] = None if v is None else abs(v) * (3.6 if self.paths["speed"][1] == "ms" else 1)
        for n in ("power", "brake", "reverser"):
            if n in raw:
                flat = _flat(raw[n])
                s[n] = next((_num(x) for x in flat.values() if _num(x) is not None), None)
        aid = {}
        for n in ("aid", "signal", "time"):
            if n in raw:
                aid.update(_flat(raw[n], n + "."))
        if aid:
            lim_key = next((k for k in aid if "speedlimit" in k and "next" not in k and _num(aid[k]) is not None), "")
            nxt_key = next((k for k in aid if "nextspeedlimit" in k and "dist" not in k and _num(aid[k]) is not None), "")
            s["limit"] = _kmh(_num(aid[lim_key]), key=lim_key) if lim_key else None
            s["next_limit"] = _kmh(_num(aid[nxt_key]), key=nxt_key) if nxt_key else None
            d = _pick(aid, "dist", "speedlimit")
            s["next_limit_dist"] = d / 100 if d and d > 20000 else d      # cm -> m, falls das Spiel cm liefert
            s["gradient"] = _pick(aid, "gradient")
            sig = _pick(aid, "signal", "dist")
            s["signal_dist"] = sig / 100 if sig and sig > 20000 else sig
            asp = next((str(v) for k, v in aid.items() if "aspect" in k or ("signal" in k and "state" in k)), "")
            s["signal"] = asp
            t = next((str(v) for k, v in aid.items() if k.startswith("time.") and ("localtime" in k or "iso" in k)), "")
            s["time"] = t
        s["driving"] = s.get("speed") is not None
        self.state = s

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
