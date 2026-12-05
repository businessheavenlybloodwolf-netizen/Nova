"""Euro Truck Simulator 2 / American Truck Simulator: Live-Daten für die Tablet-Version.

Quelle ist das Telemetrie-Plugin "scs-telemetry.dll" (RenCloud/scs-sdk-plugin, MIT, baut auf dem offiziellen
SCS-SDK auf). Es liegt im Spielordner unter bin\\win_x64\\plugins und stellt die Daten in einem gemeinsamen
Speicherbereich "Local\\SCSTelemetry" bereit. Nova liest ihn nur (nichts wird ins Spiel geschrieben).

Die Byte-Positionen unten gehören zu Plugin-Revision 12. GitHub prüft sie bei jedem Build gegen den
Quellcode des Plugins (ets2/layout_check.cpp) – passt etwas nicht, schlägt der Build fehl.
"""
import os
import struct
import time

MMF_NAME = "Local\\SCSTelemetry"
READ_SIZE = 4400                     # alles bis vor die Anhänger-Daten
PLUGIN_REVISION = 12

# Name -> (Byte-Position, struct-Format). Feldnamen wie im Plugin-Header (für die Prüfung im Build).
FIELDS = {
    "sdkActive":          (0, "?"),
    "paused":             (4, "?"),
    "telemetry_plugin_revision": (40, "I"),
    "game":               (52, "I"),            # 1 = ETS2, 2 = ATS
    "time_abs":           (64, "I"),            # Spielzeit in Minuten
    "gearDashboard":      (508, "i"),
    "fuelCapacity":       (704, "f"),
    "speed":              (948, "f"),           # m/s (rückwärts negativ)
    "engineRpm":          (952, "f"),
    "userThrottle":       (960, "f"),
    "userBrake":          (964, "f"),
    "cruiseControlSpeed": (988, "f"),           # m/s
    "airPressure":        (992, "f"),           # psi
    "fuel":               (1000, "f"),          # Liter
    "fuelRange":          (1008, "f"),          # km
    "wearEngine":         (1036, "f"),
    "wearTransmission":   (1040, "f"),
    "wearCabin":          (1044, "f"),
    "wearChassis":        (1048, "f"),
    "wearWheels":         (1052, "f"),
    "truckOdometer":      (1056, "f"),          # km
    "routeDistance":      (1060, "f"),          # m bis zum Navi-Ziel
    "routeTime":          (1064, "f"),          # s bis zum Navi-Ziel (Spielzeit)
    "speedLimit":         (1068, "f"),          # m/s, 0 = keins
    "cargoDamage":        (1468, "f"),
    "parkBrake":          (1566, "?"),
    "airPressureWarning": (1568, "?"),
    "fuelWarning":        (1570, "?"),
    "engineEnabled":      (1576, "?"),
    "blinkerLeftOn":      (1580, "?"),
    "blinkerRightOn":     (1581, "?"),
    "lightsBeamLow":      (1583, "?"),
    "lightsBeamHigh":     (1584, "?"),
    "lightsHazard":       (1588, "?"),
    "cruiseControl":      (1589, "?"),
    "coordinateX":        (2200, "d"),
    "coordinateY":        (2208, "d"),
    "coordinateZ":        (2216, "d"),
    "rotationX":          (2224, "d"),          # Fahrtrichtung 0..1 (eine volle Drehung)
    "truckBrand":         (2364, "64s"),
    "truckName":          (2492, "64s"),
    "cargo":              (2620, "64s"),
    "cityDstId":          (2684, "64s"),         # interner Name der Zielstadt (z. B. "muenchen")
    "cityDst":            (2748, "64s"),
    "compDst":            (2876, "64s"),
    "citySrc":            (3004, "64s"),
    "compSrc":            (3132, "64s"),
    "jobIncome":          (4000, "Q"),
    "onJob":              (4300, "?"),
}


def parse(buf):
    """Rohbytes -> dict mit den Feldern oben (Texte dekodiert)."""
    out = {}
    for name, (off, fmt) in FIELDS.items():
        v = struct.unpack_from("<" + fmt, buf, off)[0]
        if isinstance(v, bytes):
            v = v.split(b"\0", 1)[0].decode("utf-8", "replace")
        out[name] = v
    return out


class _WinMMF:
    """Vorhandenen Speicherbereich nur öffnen (nicht anlegen – sonst gäbe es ihn ohne Spiel)."""
    FILE_MAP_READ = 0x0004

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenFileMappingW.restype = wintypes.HANDLE
        k.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k.MapViewOfFile.restype = ctypes.c_void_p
        k.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k, self.ctypes = k, ctypes
        self.h = k.OpenFileMappingW(self.FILE_MAP_READ, False, MMF_NAME)
        if not self.h:
            raise FileNotFoundError("Telemetrie nicht gefunden")
        self.view = k.MapViewOfFile(self.h, self.FILE_MAP_READ, 0, 0, READ_SIZE)
        if not self.view:
            k.CloseHandle(self.h)
            raise OSError("Telemetrie nicht lesbar")

    def read(self):
        return self.ctypes.string_at(self.view, READ_SIZE)

    def close(self):
        try:
            self.k.UnmapViewOfFile(self.view)
            self.k.CloseHandle(self.h)
        except Exception:
            pass


class _FileMMF:
    """Nur für Tests: Telemetrie aus einer Datei statt aus dem Spiel (NOVA_TELEMETRY_FILE)."""
    def __init__(self):
        self.path = os.environ["NOVA_TELEMETRY_FILE"]
        if not os.path.isfile(self.path):
            raise FileNotFoundError(self.path)

    def read(self):
        with open(self.path, "rb") as f:
            return f.read(READ_SIZE).ljust(READ_SIZE, b"\0")

    def close(self):
        pass


class Truck:
    """Liest die Telemetrie (nur solange ein Tablet zuschaut) und bereitet sie fürs Tablet auf."""

    def __init__(self, opener=None):
        self.opener = opener or (_FileMMF if os.environ.get("NOVA_TELEMETRY_FILE")
                                 else _WinMMF if os.name == "nt" else None)
        self.mmf = None
        self.state = {"connected": False, "driving": False, "error": "noch nicht gestartet", "ts": 0}
        self.raw = {}
        self.last_open_try = 0.0

    def _fail(self, msg):
        self.state = {"connected": False, "driving": False, "error": msg, "ts": time.time()}
        return self.state

    def poll(self):
        """Einmal lesen (schnell, ohne Warten) und den Zustand zurückgeben."""
        if self.mmf is None:
            if self.opener is None:
                return self._fail("Lkw-Telemetrie gibt es nur unter Windows")
            if time.time() - self.last_open_try < 2:
                return self.state
            self.last_open_try = time.time()
            try:
                self.mmf = self.opener()
            except Exception:
                return self._fail("Euro Truck Simulator läuft nicht (oder das Nova-Plugin fehlt: "
                                  "python tablet/nova_tablet.py ets2)")
        try:
            r = parse(self.mmf.read())
        except Exception as e:
            self.mmf.close()
            self.mmf = None
            return self._fail(f"Lkw-Telemetrie: {e}")
        self.raw = r
        if r["telemetry_plugin_revision"] not in (0, PLUGIN_REVISION):
            return self._fail(f"Plugin-Version {r['telemetry_plugin_revision']} passt nicht "
                              f"(erwartet {PLUGIN_REVISION}) – python tablet/nova_tablet.py ets2")
        if not r["sdkActive"]:
            self.mmf.close()                      # Spiel beendet -> beim nächsten Mal neu öffnen
            self.mmf = None
            return self._fail("Euro Truck Simulator ist nicht aktiv (beim Spielstart 'SDK aktiviert' mit OK bestätigen)")
        game = {1: "Euro Truck Simulator 2", 2: "American Truck Simulator"}.get(r["game"], "Truck Simulator")
        ats = r["game"] == 2
        kmh = lambda ms: ms * 3.6
        s = {
            "connected": True, "error": "", "ts": time.time(), "game": game, "ats": ats,
            "paused": r["paused"],
            "speed": abs(kmh(r["speed"])),
            "reverse": r["speed"] < -0.3,
            "limit": kmh(r["speedLimit"]) if r["speedLimit"] > 0.5 else None,
            "cruise": kmh(r["cruiseControlSpeed"]) if r["cruiseControl"] else None,
            "gear": r["gearDashboard"],
            "rpm": r["engineRpm"],
            "fuel": r["fuel"], "fuel_cap": r["fuelCapacity"], "fuel_range": r["fuelRange"],
            "fuel_warn": r["fuelWarning"], "air_warn": r["airPressureWarning"],
            "park_brake": r["parkBrake"], "engine": r["engineEnabled"],
            "blink_l": r["blinkerLeftOn"], "blink_r": r["blinkerRightOn"],
            "light_low": r["lightsBeamLow"], "light_high": r["lightsBeamHigh"], "hazard": r["lightsHazard"],
            "throttle": r["userThrottle"], "brake": r["userBrake"],
            "damage": round(100 * max(r["wearEngine"], r["wearTransmission"], r["wearCabin"],
                                      r["wearChassis"], r["wearWheels"])),
            "route_dist": r["routeDistance"], "route_time": r["routeTime"],
            "x": r["coordinateX"], "y": r["coordinateY"], "z": r["coordinateZ"],
            "heading": r["rotationX"],
            "job": r["onJob"], "cargo": r["cargo"], "cargo_damage": round(100 * r["cargoDamage"]),
            "src": ", ".join(x for x in (r["citySrc"], r["compSrc"]) if x),
            "dst": ", ".join(x for x in (r["cityDst"], r["compDst"]) if x),
            "dst_city": r["cityDst"], "dst_city_id": r["cityDstId"],
            "income": r["jobIncome"], "truck": " ".join(x for x in (r["truckBrand"], r["truckName"]) if x),
            "game_time": r["time_abs"],
        }
        s["driving"] = True                           # Spiel aktiv: Cockpit zeigen (auch im Stand)
        self.state = s
        return s

    # ---- für Nova (Sprache) ----
    def summary(self):
        s = self.state
        if not s.get("connected"):
            return ""
        unit = "mph" if s.get("ats") else "km/h"
        f = (1 / 1.609344) if s.get("ats") else 1
        parts = [f"Geschwindigkeit {s['speed'] * f:.0f} {unit}"]
        if s.get("limit"):
            parts.append(f"Tempolimit {s['limit'] * f:.0f} {unit}")
        if s.get("cruise"):
            parts.append(f"Tempomat {s['cruise'] * f:.0f} {unit}")
        if s.get("route_dist", 0) > 0:
            parts.append(f"Navi: noch {s['route_dist'] / 1000:.0f} km, ca. {fmt_minutes(s['route_time'] / 60)}")
        if s.get("job") and s.get("dst"):
            parts.append(f"Auftrag: {s.get('cargo') or 'Fracht'} von {s['src']} nach {s['dst']}")
        if s.get("fuel_cap"):
            parts.append(f"Tank {100 * s['fuel'] / s['fuel_cap']:.0f} % (Reichweite {s['fuel_range']:.0f} km)")
        if s.get("damage"):
            parts.append(f"Lkw-Schaden {s['damage']} %")
        return f"Live-Daten aus {s['game']} (der Nutzer fährt gerade Lkw): " + ", ".join(parts) + "."


def fmt_minutes(m):
    m = int(round(m))
    return f"{m // 60} Std {m % 60} Min" if m >= 60 else f"{m} Min"


# ---- Karte (Kacheln aus ts-map, aus den eigenen Spieldateien erzeugt) ----
def map_dir(data_dir, ats):
    return os.path.join(str(data_dir), "ets2map", "ats" if ats else "ets2")


def map_info(data_dir, ats):
    """TileMapInfo.json der Karte lesen (x1,x2,y1,y2,maxZoom) – oder None, wenn noch keine Karte da ist."""
    import json
    p = os.path.join(map_dir(data_dir, ats), "TileMapInfo.json")
    try:
        with open(p, encoding="utf-8-sig") as f:
            j = json.load(f)
        info = {k: float(j[k]) for k in ("x1", "x2", "y1", "y2")}
        info["maxZoom"] = int(j.get("maxZoom", 4))
        info["minZoom"] = int(j.get("minZoom", 0))
        return info
    except Exception:
        return None


_CITIES = {}


def _norm(s):
    s = str(s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("é", "e"), ("è", "e"), ("á", "a"),
                 ("ó", "o"), ("í", "i"), ("ú", "u"), ("ł", "l"), ("ø", "o"), ("å", "a")):
        s = s.replace(a, b)
    return "".join(ch for ch in s if ch.isalnum())


def cities(data_dir, ats):
    """Städteliste aus dem ts-map-Export (Cities.json) – zwischengespeichert, solange sich die Datei nicht ändert."""
    import json
    p = os.path.join(map_dir(data_dir, ats), "Cities.json")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return []
    hit = _CITIES.get(p)
    if hit and hit[0] == mt:
        return hit[1]
    try:
        with open(p, encoding="utf-8-sig") as f:
            raw = json.load(f)
    except Exception:
        raw = []
    out = []
    for c in raw if isinstance(raw, list) else []:
        try:
            names = {_norm(c.get("Name"))} | {_norm(v) for v in (c.get("LocalizedNames") or {}).values()}
            out.append({"name": c.get("Name") or "", "x": float(c["X"]), "z": float(c["Y"]), "keys": names - {""}})
        except (KeyError, TypeError, ValueError):
            continue
    _CITIES[p] = (mt, out)
    return out


def find_city(data_dir, ats, name="", city_id=""):
    """Zielstadt in der Städteliste suchen: zuerst über den internen Namen, dann über den angezeigten."""
    keys = [k for k in (_norm(city_id), _norm(name)) if k]
    if not keys:
        return None
    for k in keys:
        for c in cities(data_dir, ats):
            if k in c["keys"]:
                return {"name": name or c["name"], "x": c["x"], "z": c["z"]}
    return None


def world_to_pixel(info, x, z, zoom):
    """Spielkoordinaten -> Pixel auf der Gesamtkarte bei einer Zoomstufe (256er-Kacheln, Zeile wächst mit Z)."""
    w = (2 ** zoom) * 256
    return (x - info["x1"]) * w / (info["x2"] - info["x1"]), (z - info["y1"]) * w / (info["y2"] - info["y1"])
