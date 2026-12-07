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
READ_SIZE = 6168                     # alles bis einschließlich Verschleiß des ersten Anhängers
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
    # Lenkzeit, Liefertermin, Verbrauch, Warnungen
    "restStop":           (500, "i"),           # Minuten bis zur nötigen Pause (negativ = überfällig)
    "time_abs_delivery":  (88, "I"),            # Liefertermin, Spielzeit in Minuten
    "plannedDistanceKm":  (100, "I"),
    "retarderStepCount":  (76, "I"),
    "retarderBrake":      (108, "I"),
    "adblueCapacity":     (712, "f"),
    "fuelAvgConsumption": (1004, "f"),          # Liter pro km
    "adblue":             (1012, "f"),
    "oilPressure":        (1016, "f"),          # psi
    "waterTemperature":   (1024, "f"),          # °C
    "batteryVoltage":     (1028, "f"),
    "adblueWarning":      (1571, "?"),
    "oilPressureWarning": (1572, "?"),
    "waterTemperatureWarning": (1573, "?"),
    "batteryVoltageWarning": (1574, "?"),
    "differentialLock":   (1608, "?"),
    # Ereignisse (Strafzettel, Maut, Fähre, Zug, Tanken, Abgabe, Abbruch)
    "jobDeliveredDeliveryTime": (440, "I"),
    "jobDeliveredEarnedXp": (640, "i"),
    "jobDeliveredCargoDamage": (1456, "f"),
    "jobDeliveredDistanceKm": (1460, "f"),
    "refuelAmount":       (1464, "f"),
    "fineOffence":        (3436, "32s"),
    "ferryTargetName":    (3532, "64s"),
    "trainTargetName":    (3788, "64s"),
    "jobCancelledPenalty": (4200, "q"),
    "jobDeliveredRevenue": (4208, "q"),
    "fineAmount":         (4216, "q"),
    "tollgatePayAmount":  (4224, "q"),
    "ferryPayAmount":     (4232, "q"),
    "trainPayAmount":     (4240, "q"),
    "jobCancelled":       (4302, "?"),
    "jobDelivered":       (4303, "?"),
    "fined":              (4304, "?"),
    "tollgate":           (4305, "?"),
    "ferry":              (4306, "?"),
    "train":              (4307, "?"),
    "refuelPayed":        (4309, "?"),
    # für die Detail-Fenster
    "engineRpmMax":       (740, "f"),
    "cargoMass":          (748, "f"),           # kg
    "brakeTemperature":   (996, "f"),           # °C
    "oilTemperature":     (1020, "f"),          # °C
    "airPressureEmergency": (1569, "?"),
    "truckLicensePlate":  (3212, "64s"),
    "jobMarket":          (3404, "32s"),
    # erster Anhänger
    "trailerAttached":    (6080, "?"),
    "trailerWearChassis": (6156, "f"),
    "trailerWearWheels":  (6160, "f"),
    "trailerWearBody":    (6164, "f"),
}

FINES = {"crash": "Unfall", "avoid_sleeping": "keine Pause gemacht", "wrong_way": "Falschfahrt",
         "speeding_camera": "Blitzer", "no_lights": "ohne Licht", "red_signal": "rote Ampel",
         "speeding": "zu schnell", "avoid_weighing": "Waage umfahren", "illegal_trailer": "unerlaubter Anhänger",
         "avoid_inspection": "Kontrolle umfahren", "illegal_border_crossing": "illegaler Grenzübertritt",
         "hard_shoulder_violation": "Standstreifen benutzt", "damaged_vehicle_usage": "beschädigtes Fahrzeug",
         "generic": "Verstoß"}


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
        self.prev = {}                       # für Ereignisse: Zustand beim letzten Lesen
        self.events = []                     # [{id, ts, kind, text}]
        self.event_id = 0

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
        s.update(self._extra(r, ats))
        self._events(r, ats)
        s["events"] = [e for e in self.events if time.time() - e["ts"] < 30]
        s["history"] = [{"text": e["text"], "kind": e["kind"], "game_time": e.get("game_time")} for e in self.events]
        s["driving"] = True                           # Spiel aktiv: Cockpit zeigen (auch im Stand)
        self.state = s
        return s

    @staticmethod
    def _extra(r, ats):
        """Lenkzeit, Liefertermin, Verbrauch, Warnungen, Verschleiß im Detail, Retarder."""
        x = {}
        rest = r["restStop"]
        x["rest_min"] = rest if -100000 < rest < 100000 and r["time_abs"] else None
        left = None
        if r["onJob"] and 0 < r["time_abs_delivery"] < 4000000000 and r["time_abs"]:
            left = r["time_abs_delivery"] - r["time_abs"]
            if left > 60 * 24 * 30:                # ohne echten Termin (z. B. Sonderaufträge)
                left = None
        x["deadline_min"] = left
        x["late_min"] = round(r["routeTime"] / 60 - left) if left is not None and r["routeDistance"] > 0 else None
        x["planned_km"] = r["plannedDistanceKm"] or None
        c = r["fuelAvgConsumption"]
        x["consumption"] = round(c * 100, 1) if 0 < c < 5 else None          # l/100 km
        x["adblue"] = round(100 * r["adblue"] / r["adblueCapacity"]) if r["adblueCapacity"] > 0 else None
        x["oil_psi"], x["water_c"], x["battery_v"] = r["oilPressure"], r["waterTemperature"], r["batteryVoltage"]
        warn = []
        for key, name in (("oilPressureWarning", "ÖLDRUCK"), ("waterTemperatureWarning", "WASSERTEMPERATUR"),
                          ("batteryVoltageWarning", "BATTERIE"), ("adblueWarning", "ADBLUE")):
            if r[key] and r["engineEnabled"] or (key == "adblueWarning" and r[key]):
                warn.append(name)
        x["warnings"] = warn
        x["wear"] = {"motor": round(100 * r["wearEngine"]), "getriebe": round(100 * r["wearTransmission"]),
                     "kabine": round(100 * r["wearCabin"]), "rahmen": round(100 * r["wearChassis"]),
                     "räder": round(100 * r["wearWheels"])}
        x["trailer"] = r["trailerAttached"]
        x["trailer_wear"] = round(100 * max(r["trailerWearChassis"], r["trailerWearWheels"], r["trailerWearBody"])) \
            if r["trailerAttached"] else None
        x["retarder"] = r["retarderBrake"] if r["retarderStepCount"] else None
        x["retarder_max"] = r["retarderStepCount"] or None
        x["diff_lock"] = r["differentialLock"]
        # nur für die Detail-Fenster auf dem Tablet
        x["rpm_max"] = r["engineRpmMax"] or None
        x["oil_c"], x["brake_c"] = r["oilTemperature"], r["brakeTemperature"]
        x["air_bar"] = round(r["airPressure"] * 0.0689476, 1)
        x["air_emergency"] = r["airPressureEmergency"]
        x["plate"] = r["truckLicensePlate"]
        x["market"] = {"cargo_market": "Frachtmarkt", "freight_market": "Frachtmarkt", "quick_job": "Schnellauftrag",
                       "external_contracts": "Externer Auftrag", "external_market": "Externer Markt"}.get(
                           r["jobMarket"], r["jobMarket"])
        x["cargo_t"] = round(r["cargoMass"] / 1000, 1) if r["cargoMass"] > 0 else None
        x["odometer"] = r["truckOdometer"]
        x["due_abs"] = r["time_abs_delivery"] if left is not None else None
        x["trailer_parts"] = {"fahrgestell": round(100 * r["trailerWearChassis"]), "räder": round(100 * r["trailerWearWheels"]),
                              "aufbau": round(100 * r["trailerWearBody"])} if r["trailerAttached"] else None
        return x

    def _events(self, r, ats):
        """Spiel-Ereignisse als kurze Meldung (Strafzettel, Maut, Fähre, Zug, Tanken, Abgabe, Abbruch).
        Ausgelöst, wenn das Kennzeichen anspringt – oder bei gesetztem Kennzeichen der Betrag wechselt."""
        cur = "$" if ats else "€"
        p = self.prev
        def fired(flag, *vals):
            if not r[flag]:
                return False
            if not p.get(flag):
                return True
            return any(r[v] != p.get(v) for v in vals)
        msgs = []
        if p:                                         # beim ersten Lesen nichts melden (alte Kennzeichen)
            if fired("fined", "fineAmount", "fineOffence"):
                msgs.append(("fine", f"Strafzettel: {FINES.get(r['fineOffence'], r['fineOffence'] or 'Verstoß')}"
                                     f" – {r['fineAmount']} {cur}"))
            if fired("tollgate", "tollgatePayAmount"):
                msgs.append(("toll", f"Maut bezahlt: {r['tollgatePayAmount']} {cur}"))
            if fired("ferry", "ferryTargetName", "ferryPayAmount"):
                msgs.append(("ferry", f"Fähre nach {r['ferryTargetName'] or '?'}: {r['ferryPayAmount']} {cur}"))
            if fired("train", "trainTargetName", "trainPayAmount"):
                msgs.append(("train", f"Zug nach {r['trainTargetName'] or '?'}: {r['trainPayAmount']} {cur}"))
            if fired("refuelPayed", "refuelAmount"):
                msgs.append(("fuel", f"Getankt: {r['refuelAmount']:.0f} l" if r["refuelAmount"] > 0 else "Getankt"))
            if fired("jobDelivered", "jobDeliveredRevenue", "jobDeliveredEarnedXp"):
                msgs.append(("delivered", f"Abgeliefert: {r['jobDeliveredRevenue']} {cur} · +{r['jobDeliveredEarnedXp']} EP"
                                          f" · Ladungsschaden {100 * r['jobDeliveredCargoDamage']:.0f} %"
                                          f" · {r['jobDeliveredDistanceKm']:.0f} km"))
            if fired("jobCancelled", "jobCancelledPenalty"):
                msgs.append(("cancelled", f"Auftrag abgebrochen: Strafe {r['jobCancelledPenalty']} {cur}"))
        self.prev = dict(r)
        for kind, text in msgs:
            self.event_id += 1
            self.events.append({"id": self.event_id, "ts": time.time(), "kind": kind, "text": text,
                                "game_time": r["time_abs"]})
        del self.events[:-10]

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
        if s.get("rest_min") is not None:
            parts.append("Pause überfällig" if s["rest_min"] <= 0 else f"Pause nötig in {fmt_minutes(s['rest_min'])}")
        if s.get("deadline_min") is not None:
            late = s.get("late_min")
            parts.append(f"Liefertermin in {fmt_minutes(max(0, s['deadline_min']))}"
                         + ("" if late is None else f" ({late} Min zu spät)" if late > 0 else " (pünktlich)"))
        if s.get("consumption"):
            parts.append(f"Verbrauch {s['consumption']:.0f} l/100 km")
        if s.get("warnings"):
            parts.append("Warnung: " + ", ".join(s["warnings"]))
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
