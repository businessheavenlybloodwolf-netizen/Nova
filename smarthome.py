"""
Smart Home für Nova – ein Werkzeug für alle Marken.

Anbindungen (alle optional, Zugangsdaten bleiben lokal in %APPDATA%\\Nova\\smarthome.json):
  * Home Assistant      – lokal, Token. Deckt über 2000 Marken ab (Bosch Smart Home, Homematic IP, tado, Netatmo,
                          Miele, Sonos, Xiaomi, Matter/Thread, Zigbee, Ring, Eve …) – der Weg für alles Übrige.
  * Philips Hue         – lokal über die Bridge (Knopf drücken zum Koppeln).
  * Home Connect        – Bosch, Siemens, Neff, Gaggenau, Constructa (Kaffeevollautomat, Backofen, Spülmaschine …),
                          Cloud, Anmeldung per Gerätecode im Browser.
  * Shelly              – lokal (Gen1 + Gen2/3/4), Steckdosen, Relais, Dimmer, Rollladen.
  * AVM FRITZ!DECT      – über die FRITZ!Box: Steckdosen, Heizkörperregler, Lampen, Rollladen.
  * IKEA DIRIGERA       – lokal über den Hub (Aktionsknopf drücken zum Koppeln).
  * Govee               – Cloud, API-Key aus der Govee-App.
  * Tuya / Smart Life   – Cloud, eigenes (kostenloses) Tuya-IoT-Projekt.

Alexa und Google Home haben keine offene Steuer-Schnittstelle – deren Geräte gehen über die Hersteller oben
oder über Home Assistant.
"""
import base64
import colorsys
import difflib
import hashlib
import hmac
import json
import re
import secrets
import socket
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx

TRANSPORT = None          # nur für Tests: httpx.MockTransport
ACTIONS = ("geraete", "status", "an", "aus", "umschalten", "helligkeit", "farbe", "farbtemperatur", "temperatur",
           "position", "auf", "zu", "stopp", "lautstaerke", "szene", "programm", "programme", "sperren", "entsperren",
           "befehl", "einrichtung")


def _client(**kw):
    kw.setdefault("timeout", 10)
    if TRANSPORT is not None:
        kw["transport"] = TRANSPORT
    return httpx.Client(**kw)


def norm(s):
    s = str(s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("é", "e"), ("è", "e"), ("à", "a")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def camel_words(key):
    last = str(key).rsplit(".", 1)[-1]
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", last)


class SmartError(Exception):
    pass


# --------------------------------------------------------------------------
# Werte verstehen: Helligkeit, Farbe, Temperatur, Position
# --------------------------------------------------------------------------
COLORS = {"rot": (255, 0, 0), "gruen": (0, 255, 0), "blau": (0, 0, 255), "gelb": (255, 220, 0), "orange": (255, 120, 0),
          "lila": (150, 0, 255), "violett": (140, 0, 255), "pink": (255, 40, 160), "rosa": (255, 120, 180),
          "magenta": (255, 0, 255), "tuerkis": (0, 220, 200), "cyan": (0, 255, 255), "weiss": (255, 255, 255),
          "warmweiss": (255, 200, 130), "hellblau": (100, 180, 255), "dunkelblau": (0, 0, 160),
          "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 220, 0), "purple": (150, 0, 255),
          "white": (255, 255, 255)}
CT_WORDS = {"warm": 2700, "warmweiss": 2700, "gemuetlich": 2200, "kerze": 2200, "neutral": 4000, "neutralweiss": 4000,
            "kalt": 6000, "kaltweiss": 6000, "tageslicht": 6500, "hell": 5000, "konzentration": 5000, "lesen": 4000}


def parse_rgb(wert):
    w = str(wert or "").strip()
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", w)
    if m:
        h = m.group(1)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*", w)
    if m:
        return tuple(max(0, min(255, int(x))) for x in m.groups())
    n = norm(w).replace(" ", "")
    if n in COLORS:
        return COLORS[n]
    for k, v in COLORS.items():
        if k in n:
            return v
    raise SmartError(f"Die Farbe „{wert}“ kenne ich nicht (z. B. rot, blau, warmweiß oder #ff8800).")


def rgb_to_hs(rgb):
    """-> (Farbton 0-360, Sättigung 0-1, Helligkeit 0-1)"""
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    return round(h * 360), round(s, 3), round(v, 3)


def rgb_to_xy(rgb):
    """Philips-Hue-Farbraum (CIE xy)."""
    def g(c):
        c = c / 255
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92
    r, gg, b = (g(c) for c in rgb)
    X = r * 0.664511 + gg * 0.154324 + b * 0.162028
    Y = r * 0.283881 + gg * 0.668433 + b * 0.047685
    Z = r * 0.000088 + gg * 0.072310 + b * 0.986039
    s = X + Y + Z
    return [0.3227, 0.329] if s == 0 else [round(X / s, 4), round(Y / s, 4)]


def parse_kelvin(wert):
    n = norm(wert).replace(" ", "")
    for k, v in CT_WORDS.items():
        if n == k or n.startswith(k):
            return v
    m = re.search(r"\d{3,5}", str(wert or ""))
    if m:
        return max(1500, min(9000, int(m.group())))
    raise SmartError("Farbtemperatur: warm, neutral, kalt oder Kelvin (z. B. 2700).")


def parse_level(wert, current=None, step=20):
    """Prozent 0-100; versteht 'heller', 'dunkler', 'max', 'halb' usw."""
    n = norm(wert)
    cur = 50 if current is None else current
    if re.search(r"heller|mehr|hoch|lauter|rauf|groesser", n):
        return min(100, cur + step)
    if re.search(r"dunkler|weniger|runter|leiser|niedriger|kleiner", n):
        return max(1, cur - step)
    if re.search(r"max|voll|ganz hell|100", n):
        return 100
    if re.search(r"min|ganz dunkel|schwach", n):
        return 1
    if "halb" in n:
        return 50
    m = re.search(r"\d+(?:[.,]\d+)?", str(wert or ""))
    if m:
        return max(0, min(100, round(float(m.group().replace(",", ".")))))
    raise SmartError(f"„{wert}“ verstehe ich nicht als Prozentwert (0-100, heller, dunkler).")


def parse_temp(wert, current=None):
    n = norm(wert)
    if re.search(r"waermer|hoeher|rauf|mehr", n):
        return (current or 20) + 1
    if re.search(r"kaelter|kuehler|niedriger|runter|weniger", n):
        return (current or 20) - 1
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(wert or ""))
    if not m:
        raise SmartError("Welche Temperatur? (z. B. 21 oder 21,5)")
    return float(m.group().replace(",", "."))


def fmt_num(x):
    return (f"{x:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


# --------------------------------------------------------------------------
# Geräte + Grundgerüst
# --------------------------------------------------------------------------
TYP_WORDS = {
    "licht": ("licht", "lichter", "lampe", "lampen", "leuchte", "leuchten", "beleuchtung", "birne", "strip", "led", "spot", "spots"),
    "steckdose": ("steckdose", "steckdosen", "stecker", "zwischenstecker", "plug"),
    "thermostat": ("heizung", "heizungen", "thermostat", "heizkoerper", "heizkoerperthermostat", "thermostate"),
    "rollladen": ("rollladen", "rolladen", "rollaeden", "rollo", "rollos", "jalousie", "jalousien", "markise", "rolltor", "vorhang", "vorhaenge"),
    "schloss": ("schloss", "tuerschloss"),
    "sensor": ("sensor", "fenster", "temperatur", "luftfeuchtigkeit"),
    "medien": ("lautsprecher", "fernseher", "tv", "sonos", "musik", "receiver"),
    "staubsauger": ("staubsauger", "saugroboter", "roboter"),
    "ventilator": ("ventilator", "luefter"),
    "szene": ("szene", "stimmung"),
}
TYP_DE = {"licht": "Licht", "steckdose": "Steckdose", "schalter": "Schalter", "thermostat": "Heizung/Thermostat",
          "rollladen": "Rollladen", "schloss": "Schloss", "sensor": "Sensor", "medien": "Medien", "staubsauger": "Saugroboter",
          "ventilator": "Ventilator", "szene": "Szene", "skript": "Ablauf", "geraet": "Gerät", "klima": "Klimagerät",
          "luftreiniger": "Luftreiniger", "knopf": "Knopf", "alarm": "Alarmanlage"}
ROOM_WIDE = ("an", "aus", "umschalten", "helligkeit", "farbe", "farbtemperatur", "temperatur", "position", "auf", "zu", "stopp")


def dev(prov, ref, name, typ, raum="", an=None, info="", erreichbar=True, **extra):
    return {"id": f"{prov}:{ref}", "prov": prov, "ref": ref, "name": name or ref, "typ": typ, "raum": raum or "",
            "an": an, "info": info, "erreichbar": erreichbar, "extra": extra}


def dev_line(d):
    state = "" if d["an"] is None else (" – an" if d["an"] else " – aus")
    if not d["erreichbar"]:
        state = " – nicht erreichbar"
    label = d["extra"].get("label") or TYP_DE.get(d["typ"], d["typ"])
    raum = f" ({d['raum']})" if d["raum"] else ""
    info = f", {d['info']}" if d["info"] else ""
    return f"- {d['name']}{raum}: {label}{state}{info}"


class Provider:
    id = ""
    name = ""
    brands = ""
    fields = ()               # (key, Bezeichnung, Platzhalter, geheim?)
    help = ""
    buttons = ()              # zusätzliche Knöpfe: "suchen", "koppeln"
    cache_secs = 20

    def __init__(self, hub):
        self.hub = hub
        self.lock = threading.RLock()

    @property
    def c(self):
        return self.hub.conf.setdefault(self.id, {})

    def save(self):
        self.hub.save()

    def connected(self):
        return all(self.c.get(k) for k, _l, _p, _s in self.fields if not _p.startswith("optional"))

    def info(self):
        return ""

    def test(self):
        n = len(self.devices())
        return f"Verbunden – {n} Gerät{'e' if n != 1 else ''} gefunden."

    def devices(self):
        return []

    def act(self, d, aktion, wert, opt):
        raise SmartError(f"„{aktion}“ geht bei {d['name']} ({self.name}) nicht.")

    def confirm(self, d, aktion, wert):
        return None

    def discover(self):
        raise SmartError("Suchen gibt es hier nicht – bitte die Adresse eintragen.")

    def pair(self):
        raise SmartError("Koppeln gibt es hier nicht.")


# --------------------------------------------------------------------------
# Home Assistant
# --------------------------------------------------------------------------
HA_TYP = {"light": "licht", "switch": "schalter", "input_boolean": "schalter", "fan": "ventilator", "cover": "rollladen",
          "climate": "thermostat", "water_heater": "thermostat", "lock": "schloss", "media_player": "medien",
          "scene": "szene", "script": "skript", "vacuum": "staubsauger", "humidifier": "geraet", "button": "knopf",
          "lawn_mower": "geraet", "valve": "geraet", "alarm_control_panel": "alarm"}
HA_SENSORS = {"temperature", "humidity", "power", "battery", "door", "window", "garage_door", "opening", "moisture", "co2"}
HA_STATE = {"on": "an", "off": "aus", "open": "offen", "closed": "geschlossen", "opening": "öffnet", "closing": "schließt",
            "locked": "abgeschlossen", "unlocked": "aufgeschlossen", "playing": "spielt", "paused": "pausiert",
            "idle": "bereit", "heat": "heizt", "cool": "kühlt", "auto": "automatisch", "docked": "in der Station",
            "cleaning": "saugt", "returning": "fährt zurück", "unavailable": "nicht erreichbar", "armed_away": "scharf",
            "disarmed": "unscharf", "standby": "Standby"}


class HomeAssistant(Provider):
    id, name = "homeassistant", "Home Assistant"
    brands = "Bosch Smart Home, Homematic IP, tado, Netatmo, Miele, Sonos, Xiaomi, Ring, Eve, Matter, Zigbee u. v. m."
    fields = (("url", "Adresse", "http://homeassistant.local:8123", False), ("token", "Langlebiges Zugangstoken", "Token", True))
    help = ("Verbindet alles, was Ihr Home Assistant kennt (über 2000 Marken). Token: in Home Assistant unten links auf Ihr "
            "Profil → Reiter „Sicherheit“ → ganz unten „Token erstellen“ → Name „Nova“ → Token hier einfügen.")
    cache_secs = 10

    def _base(self):
        u = str(self.c.get("url") or "").strip().rstrip("/")
        if u and not re.match(r"https?://", u):
            u = "http://" + u
        return u

    def _req(self, method, path, **kw):
        with _client(timeout=12, verify=False) as h:
            r = h.request(method, self._base() + path, headers={"Authorization": f"Bearer {self.c.get('token', '').strip()}"}, **kw)
        if r.status_code == 401:
            raise SmartError("Home Assistant lehnt das Token ab – bitte ein neues langlebiges Zugangstoken eintragen.")
        if r.status_code >= 400:
            raise SmartError(f"Home Assistant: Fehler {r.status_code} {r.text[:200]}")
        return r.json() if r.content else {}

    areas_cache = (0.0, {})

    def _areas(self):
        now = time.time()
        if now - self.areas_cache[0] < 300:
            return self.areas_cache[1]
        tpl = ("{% set ns = namespace(o={}) %}{% for s in states %}{% set a = area_name(s.entity_id) %}"
               "{% if a %}{% set ns.o = dict(ns.o, **{s.entity_id: a}) %}{% endif %}{% endfor %}{{ ns.o | tojson }}")
        try:
            with _client(timeout=12, verify=False) as h:
                r = h.post(self._base() + "/api/template", json={"template": tpl},
                           headers={"Authorization": f"Bearer {self.c.get('token', '').strip()}"})
            areas = json.loads(r.text) if r.status_code == 200 else {}
        except Exception:
            areas = {}
        self.areas_cache = (now, areas)
        return areas

    def test(self):
        self._req("GET", "/api/")
        return super().test()

    def devices(self):
        areas = self._areas()
        out = []
        for s in self._req("GET", "/api/states"):
            eid = s.get("entity_id", "")
            dom = eid.split(".", 1)[0]
            a = s.get("attributes") or {}
            st = s.get("state")
            dc = a.get("device_class") or ""
            if dom in ("sensor", "binary_sensor"):
                if dc not in HA_SENSORS:
                    continue
                typ = "sensor"
            elif dom in HA_TYP:
                typ = HA_TYP[dom]
            else:
                continue
            if dom == "switch" and dc == "outlet":
                typ = "steckdose"
            info = []
            an = None
            if dom in ("light", "switch", "input_boolean", "fan", "humidifier", "media_player"):
                an = st not in ("off", "unavailable", "standby", "idle", "unknown") if dom == "media_player" else st == "on"
                if dom == "light" and a.get("brightness") is not None and st == "on":
                    info.append(f"Helligkeit {round(a['brightness'] / 2.55)} %")
                if dom == "media_player" and a.get("media_title"):
                    info.append(f"„{a['media_title']}“")
            elif dom == "climate":
                if a.get("current_temperature") is not None:
                    info.append(f"jetzt {fmt_num(a['current_temperature'])} °C")
                if a.get("temperature") is not None:
                    info.append(f"Soll {fmt_num(a['temperature'])} °C")
                info.append(HA_STATE.get(st, st))
            elif dom == "cover":
                info.append(HA_STATE.get(st, st))
                if a.get("current_position") is not None:
                    info.append(f"{a['current_position']} % offen")
            elif dom in ("sensor",):
                info.append(f"{st} {a.get('unit_of_measurement', '')}".strip())
            elif dom == "binary_sensor":
                info.append(("offen" if st == "on" else "zu") if dc in ("door", "window", "garage_door", "opening")
                            else ("ja" if st == "on" else "nein"))
            elif dom not in ("scene", "script", "button"):
                info.append(HA_STATE.get(st, st))
            out.append(dev(self.id, eid, a.get("friendly_name") or eid, typ, areas.get(eid, ""), an, ", ".join(i for i in info if i),
                           st != "unavailable", domain=dom, device_class=dc, attrs=a, state=st))
        return out

    def _svc(self, domain, service, d, **data):
        self._req("POST", f"/api/services/{domain}/{service}", json={"entity_id": d["ref"], **data})

    def confirm(self, d, aktion, wert):
        dom, dc = d["extra"].get("domain"), d["extra"].get("device_class")
        if dom == "lock" and aktion in ("entsperren", "auf", "aus"):
            return f"Soll ich „{d['name']}“ wirklich aufschließen?"
        if dom == "cover" and dc in ("garage", "gate", "door") and aktion in ("auf", "an", "position", "umschalten"):
            return f"Soll ich „{d['name']}“ wirklich öffnen?"
        if dom == "alarm_control_panel":
            return f"Soll ich die Alarmanlage „{d['name']}“ wirklich schalten?"
        return None

    def act(self, d, aktion, wert, opt):
        dom = d["extra"]["domain"]
        a = d["extra"].get("attrs") or {}
        n = d["name"]
        if dom in ("scene", "script") and aktion in ("an", "szene"):
            self._svc(dom, "turn_on", d)
            return f"„{n}“ ist aktiviert."
        if dom == "button" and aktion in ("an", "umschalten"):
            self._svc("button", "press", d)
            return f"„{n}“ gedrückt."
        if dom == "lock":
            if aktion in ("sperren", "zu", "an"):
                self._svc("lock", "lock", d)
                return f"{n} wird abgeschlossen."
            if aktion in ("entsperren", "auf", "aus"):
                self._svc("lock", "unlock", d)
                return f"{n} wird aufgeschlossen."
        if dom == "cover":
            if aktion in ("auf", "an"):
                self._svc("cover", "open_cover", d)
                return f"{n} fährt auf."
            if aktion in ("zu", "aus"):
                self._svc("cover", "close_cover", d)
                return f"{n} fährt zu."
            if aktion == "stopp":
                self._svc("cover", "stop_cover", d)
                return f"{n} gestoppt."
            if aktion == "umschalten":
                self._svc("cover", "toggle", d)
                return f"{n} umgeschaltet."
            if aktion in ("position", "helligkeit"):
                p = parse_level(wert, a.get("current_position"))
                self._svc("cover", "set_cover_position", d, position=p)
                return f"{n} fährt auf {p} % offen."
        if dom == "vacuum":
            svc = {"an": "start", "aus": "return_to_base", "stopp": "stop", "zu": "return_to_base"}.get(aktion)
            if svc:
                self._svc("vacuum", svc, d)
                return f"{n}: {'saugt los' if svc == 'start' else 'fährt zurück zur Station' if svc == 'return_to_base' else 'gestoppt'}."
        if dom == "lawn_mower" and aktion in ("an", "aus", "stopp"):
            self._svc("lawn_mower", {"an": "start_mowing", "aus": "dock", "stopp": "pause"}[aktion], d)
            return f"{n}: {'mäht los' if aktion == 'an' else 'fährt zurück' if aktion == 'aus' else 'pausiert'}."
        if dom in ("climate", "water_heater") and aktion == "temperatur":
            t = parse_temp(wert, a.get("temperature"))
            self._svc(dom, "set_temperature", d, temperature=t)
            return f"{n} ist auf {fmt_num(t)} °C gestellt."
        if dom == "media_player":
            if aktion == "lautstaerke":
                cur = a.get("volume_level")
                p = parse_level(wert, None if cur is None else round(cur * 100), step=10)
                self._svc("media_player", "volume_set", d, volume_level=round(p / 100, 2))
                return f"{n}: Lautstärke {p} %."
            if aktion == "stopp":
                self._svc("media_player", "media_pause", d)
                return f"{n} pausiert."
        if dom == "light":
            if aktion == "helligkeit":
                cur = a.get("brightness")
                p = parse_level(wert, None if cur is None or d["extra"].get("state") != "on" else round(cur / 2.55))
                if p == 0:
                    self._svc("light", "turn_off", d)
                    return f"{n} ist aus."
                self._svc("light", "turn_on", d, brightness_pct=p)
                return f"{n}: Helligkeit {p} %."
            if aktion == "farbe":
                self._svc("light", "turn_on", d, rgb_color=list(parse_rgb(wert)))
                return f"{n} leuchtet jetzt {wert}."
            if aktion == "farbtemperatur":
                k = parse_kelvin(wert)
                self._svc("light", "turn_on", d, color_temp_kelvin=k)
                return f"{n}: {k} K."
        if aktion in ("an", "aus", "umschalten") and dom in ("light", "switch", "input_boolean", "fan", "humidifier",
                                                               "media_player", "climate", "water_heater", "siren", "valve"):
            svc = {"an": "turn_on", "aus": "turn_off", "umschalten": "toggle"}[aktion]
            if dom == "valve":
                svc = {"an": "open_valve", "aus": "close_valve", "umschalten": "toggle"}[aktion]
            self._svc(dom, svc, d)
            return f"{n} ist {'an' if aktion == 'an' else 'aus' if aktion == 'aus' else 'umgeschaltet'}."
        return super().act(d, aktion, wert, opt)

    def command(self, text):
        r = self._req("POST", "/api/conversation/process", json={"text": text, "language": "de"})
        try:
            return r["response"]["speech"]["plain"]["speech"] or "Erledigt."
        except Exception:
            return "Home Assistant hat den Befehl bekommen."


# --------------------------------------------------------------------------
# Philips Hue (Bridge, lokal)
# --------------------------------------------------------------------------
class Hue(Provider):
    id, name = "hue", "Philips Hue"
    brands = "Philips Hue (und Lampen anderer Marken an der Hue Bridge)"
    fields = (("ip", "IP der Bridge", "z. B. 192.168.178.40", False),)
    buttons = ("suchen", "koppeln")
    help = ("„Suchen“ findet die Bridge im Heimnetz. Dann den runden Knopf oben auf der Bridge drücken und innerhalb "
            "von 30 Sekunden „Koppeln“ klicken.")

    def connected(self):
        return bool(self.c.get("ip") and self.c.get("user"))

    def info(self):
        if self.c.get("ip") and not self.c.get("user"):
            return "Bridge eingetragen – jetzt den Knopf auf der Bridge drücken und „Koppeln“ klicken."
        return ""

    def _url(self, path=""):
        return f"http://{self.c['ip']}/api/{self.c['user']}{path}"

    def _get(self, path):
        with _client() as h:
            r = h.get(self._url(path))
        data = r.json()
        if isinstance(data, list) and data and "error" in data[0]:
            raise SmartError("Hue: " + data[0]["error"].get("description", "Fehler") + " – bitte neu koppeln.")
        return data

    def _put(self, path, body):
        with _client() as h:
            r = h.put(self._url(path), json=body)
        errs = [x["error"].get("description", "") for x in (r.json() or []) if isinstance(x, dict) and "error" in x]
        if errs:
            raise SmartError("Hue: " + "; ".join(errs))

    def discover(self):
        ips = []
        try:
            with _client(timeout=6) as h:
                ips = [b.get("internalipaddress") for b in h.get("https://discovery.meethue.com/").json() if b.get("internalipaddress")]
        except Exception:
            pass
        if not ips:
            raise SmartError("Keine Bridge gefunden. Die IP steht in der Hue-App: Einstellungen → Bridges → (i).")
        self.c["ip"] = ips[0]
        self.save()
        return f"Bridge gefunden: {ips[0]}. Jetzt den Knopf auf der Bridge drücken und „Koppeln“ klicken."

    def pair(self):
        if not self.c.get("ip"):
            self.discover()
        with _client() as h:
            r = h.post(f"http://{self.c['ip']}/api", json={"devicetype": "nova#pc"}).json()
        r = r[0] if isinstance(r, list) and r else {}
        if "success" in r:
            self.c["user"] = r["success"]["username"]
            self.save()
            return "Gekoppelt! " + self.test()
        if r.get("error", {}).get("type") == 101:
            raise SmartError("Bitte zuerst den runden Knopf auf der Bridge drücken und dann innerhalb von 30 Sekunden nochmal „Koppeln“.")
        raise SmartError("Hue: " + str(r.get("error", {}).get("description", r)))

    def devices(self):
        lights = self._get("/lights")
        groups = self._get("/groups")
        room = {}
        for g in groups.values():
            if g.get("type") == "Room":
                for lid in g.get("lights", []):
                    room[lid] = g.get("name", "")
        out = []
        for lid, l in lights.items():
            st = l.get("state", {})
            typ = "steckdose" if "plug" in (l.get("type", "") + l.get("productname", "")).lower() else "licht"
            info = f"Helligkeit {round(st['bri'] / 2.54)} %" if st.get("on") and "bri" in st else ""
            out.append(dev(self.id, "l" + lid, l.get("name"), typ, room.get(lid, ""), bool(st.get("on")), info,
                           st.get("reachable", True), bri=st.get("bri"), color="xy" in st, ct="ct" in st))
        try:
            for sid, s in self._get("/scenes").items():
                if s.get("type") == "GroupScene" and s.get("group") in groups:
                    out.append(dev(self.id, "s" + sid, s.get("name"), "szene", groups[s["group"]].get("name", ""), group=s["group"]))
        except Exception:
            pass
        return out

    def act(self, d, aktion, wert, opt):
        ref, n = d["ref"], d["name"]
        if ref.startswith("s"):
            if aktion in ("an", "szene"):
                self._put(f"/groups/{d['extra']['group']}/action", {"scene": ref[1:]})
                return f"Szene „{n}“ ({d['raum']}) ist aktiv."
            return super().act(d, aktion, wert, opt)
        path = f"/lights/{ref[1:]}/state"
        if aktion in ("an", "aus", "umschalten"):
            on = (not d["an"]) if aktion == "umschalten" else aktion == "an"
            self._put(path, {"on": on})
            return f"{n} ist {'an' if on else 'aus'}."
        if aktion == "helligkeit":
            cur = d["extra"].get("bri")
            p = parse_level(wert, round(cur / 2.54) if cur and d["an"] else None)
            self._put(path, {"on": False} if p == 0 else {"on": True, "bri": max(1, round(p * 2.54))})
            return f"{n}: Helligkeit {p} %."
        if aktion == "farbe":
            rgb = parse_rgb(wert)
            if norm(wert).replace(" ", "") in ("weiss", "warmweiss", "white") and d["extra"].get("ct"):
                self._put(path, {"on": True, "ct": 370 if "warm" in norm(wert) else 250})
            else:
                self._put(path, {"on": True, "xy": rgb_to_xy(rgb)})
            return f"{n} leuchtet jetzt {wert}."
        if aktion == "farbtemperatur":
            k = parse_kelvin(wert)
            self._put(path, {"on": True, "ct": max(153, min(500, round(1e6 / k)))})
            return f"{n}: {k} K."
        return super().act(d, aktion, wert, opt)


# --------------------------------------------------------------------------
# Home Connect (Bosch, Siemens, Neff, Gaggenau, Constructa)
# --------------------------------------------------------------------------
HC_TYPE = {"CoffeeMaker": "Kaffeemaschine", "Oven": "Backofen", "Dishwasher": "Geschirrspüler", "Washer": "Waschmaschine",
           "Dryer": "Trockner", "WasherDryer": "Waschtrockner", "FridgeFreezer": "Kühl-Gefrierkombination",
           "Refrigerator": "Kühlschrank", "Freezer": "Gefrierschrank", "WineCooler": "Weinkühlschrank", "Hood": "Dunstabzug",
           "Hob": "Kochfeld", "CookProcessor": "Küchenmaschine", "WarmingDrawer": "Wärmeschublade",
           "CleaningRobot": "Saugroboter", "Microwave": "Mikrowelle", "AirConditioner": "Klimagerät"}
HC_CONFIRM = {"Oven", "Hob", "CookProcessor", "WarmingDrawer", "Microwave"}
HC_ALIAS = {"kaffee": "Coffee", "kaffee crema": "Coffee", "cafe creme": "Coffee", "caffe crema": "Coffee", "crema": "Coffee",
            "grosser kaffee": "XLCoffee", "xl kaffee": "XLCoffee", "doppelter espresso": "EspressoDoppio", "doppio": "EspressoDoppio",
            "milchschaum": "MilkFroth", "warme milch": "WarmMilk", "heisses wasser": "HotWater", "heisswasser": "HotWater",
            "milchkaffee": "CaffeLatte", "latte": "LatteMacchiato", "cafe au lait": "CafeAuLait", "flat white": "FlatWhite",
            "americano": "Americano", "macchiato": "EspressoMacchiato", "eco": "Eco50", "spar": "Eco50", "schnell": "Quick45",
            "kurz": "Quick45", "intensiv": "Intensiv70", "automatik": "Auto2", "auto": "Auto2", "vorspuelen": "PreRinse",
            "baumwolle": "Cotton", "pflegeleicht": "EasyCare", "feinwaesche": "DelicatesSilk", "wolle": "Wool",
            "mix": "Mix", "heissluft": "HotAir", "umluft": "HotAir", "ober unterhitze": "TopBottomHeating",
            "ober und unterhitze": "TopBottomHeating", "pizza": "PizzaSetting", "pizzastufe": "PizzaSetting",
            "vorheizen": "PreHeating", "auftauen": "Defrost", "grill": "Grill"}
HC_STRENGTH = {"sehr mild": "VeryMild", "mild": "Mild", "normal": "Normal", "stark": "Strong", "sehr stark": "VeryStrong",
               "extra stark": "ExtraStrong", "doppelt": "DoubleShot", "doppelt plus": "DoubleShotPlus", "triple": "TripleShot"}
HC_OPSTATE = {"Inactive": "aus", "Ready": "bereit", "DelayedStart": "Startzeit gesetzt", "Run": "läuft", "Pause": "pausiert",
              "ActionRequired": "wartet auf Sie (z. B. Wasser nachfüllen, Tür schließen)", "Finished": "fertig",
              "Error": "Fehler", "Aborting": "bricht ab"}


class HomeConnect(Provider):
    id, name = "homeconnect", "Home Connect"
    brands = "Bosch, Siemens, Neff, Gaggenau, Constructa – Kaffeevollautomat, Backofen, Geschirrspüler, Waschmaschine, Kühlschrank …"
    fields = (("client_id", "Client ID", "Client ID von developer.home-connect.com", False),
              ("client_secret", "Client Secret", "optional (Client Secret)", True))
    buttons = ("koppeln",)
    help = ("Einmalig (kostenlos, ca. 5 Min.): auf developer.home-connect.com mit einem neuen Konto registrieren – bei "
            "„Home Connect User Account for Testing“ die E-Mail Ihres Home-Connect-App-Kontos angeben. Dann „Applications“ → "
            "„Register Application“: Application ID „Nova“, OAuth Flow „Device Flow“ → speichern → Client ID (und ggf. "
            "Client Secret) hier eintragen → „Koppeln“ und im Browser mit dem Home-Connect-App-Konto bestätigen. "
            "Für Kaffee & Co. per Sprache am Gerät bzw. in der Home Connect App „Fernstart“ erlauben.")
    cache_secs = 300
    API = "https://api.home-connect.com"
    SCOPE = "IdentifyAppliance Monitor Control Settings"
    pending = None

    def connected(self):
        return bool(self.c.get("client_id") and self.c.get("refresh_token"))

    def info(self):
        p = self.pending
        if p and p.get("code"):
            return f"Bitte im Browser bestätigen: {p['url']} – Code {p['code']}"
        if p and p.get("error"):
            return "⚠ " + p["error"]
        if self.c.get("client_id") and not self.c.get("refresh_token"):
            return "Client ID eingetragen – jetzt „Koppeln“ klicken."
        return ""

    def _token_req(self, data):
        if self.c.get("client_secret"):
            data["client_secret"] = self.c["client_secret"].strip()
        with _client() as h:
            r = h.post(self.API + "/security/oauth/token", data=data)
        return r.status_code, (r.json() if r.content else {})

    def _store(self, tok):
        self.c["access_token"] = tok["access_token"]
        if tok.get("refresh_token"):
            self.c["refresh_token"] = tok["refresh_token"]
        self.c["expires_at"] = time.time() + float(tok.get("expires_in", 86400)) - 120
        self.save()

    def pair(self):
        cid = str(self.c.get("client_id") or "").strip()
        if not cid:
            raise SmartError("Zuerst die Client ID eintragen und speichern.")
        with _client() as h:
            r = h.post(self.API + "/security/oauth/device_authorization", data={"client_id": cid, "scope": self.SCOPE})
        if r.status_code >= 400:
            raise SmartError(f"Home Connect lehnt ab ({r.status_code}): {r.text[:200]} – stimmt die Client ID und ist "
                             "„Device Flow“ gewählt?")
        d = r.json()
        url = d.get("verification_uri_complete") or d.get("verification_uri")
        self.pending = {"code": d.get("user_code"), "url": url}
        threading.Thread(target=self._poll, args=(d, cid), daemon=True).start()
        return {"text": f"Im Browser anmelden und bestätigen (Code {d.get('user_code')}).", "open": url}

    def _poll(self, d, cid):
        end = time.time() + float(d.get("expires_in", 300))
        wait = max(2.0, float(d.get("interval", 5)))
        while time.time() < end:
            time.sleep(wait)
            try:
                code, tok = self._token_req({"grant_type": "device_code", "device_code": d["device_code"], "client_id": cid})
            except Exception:
                continue
            if code == 200 and tok.get("access_token"):
                with self.lock:
                    self._store(tok)
                self.pending = None
                self.hub.invalidate()
                return
            err = str(tok.get("error", ""))
            if err == "slow_down":
                wait += 2
            elif err not in ("authorization_pending", ""):
                self.pending = {"error": f"Anmeldung abgebrochen ({tok.get('error_description') or err})."}
                return
        self.pending = {"error": "Zeit abgelaufen – bitte nochmal „Koppeln“."}

    def _token(self):
        with self.lock:
            if self.c.get("access_token") and time.time() < self.c.get("expires_at", 0):
                return self.c["access_token"]
            if not self.c.get("refresh_token"):
                raise SmartError("Home Connect ist noch nicht gekoppelt (Nova ⚙ → Smart Home → Home Connect → Koppeln).")
            code, tok = self._token_req({"grant_type": "refresh_token", "refresh_token": self.c["refresh_token"],
                                         "client_id": self.c.get("client_id", "")})
            if code != 200 or not tok.get("access_token"):
                raise SmartError("Die Anmeldung bei Home Connect ist abgelaufen – bitte unter ⚙ → Smart Home neu koppeln.")
            self._store(tok)
            return self.c["access_token"]

    @staticmethod
    def _err(r):
        try:
            e = r.json().get("error", {})
            key, desc = str(e.get("key", "")), str(e.get("description", ""))
        except Exception:
            key, desc = "", r.text[:200]
        if r.status_code == 429:
            return "Home Connect: Tageslimit an Anfragen erreicht – bitte später nochmal."
        if "RemoteStart" in key or "RemoteControl" in key or "remote" in desc.lower():
            return ("Fernstart ist am Gerät nicht erlaubt – bitte am Gerät bzw. in der Home Connect App „Fernstart“ "
                    "einschalten (bei Kaffeemaschinen oft unter Einstellungen → Home Connect).")
        if "OperationState" in key or "WrongOperationState" in key:
            return "Das Gerät ist gerade nicht bereit (aus, Tür offen, Wasser/Bohnen leer oder es läuft schon etwas)."
        if "Connection" in key or "Offline" in key or r.status_code == 409 and "connect" in desc.lower():
            return "Das Gerät ist gerade nicht mit dem WLAN verbunden."
        if "Unsupported" in key or "NotSupported" in key:
            return f"Das unterstützt das Gerät nicht ({desc or key})."
        return f"Home Connect: Fehler {r.status_code} {desc or key}".strip()

    def _req(self, method, path, body=None):
        hdr = {"Authorization": f"Bearer {self._token()}", "Accept": "application/vnd.bsh.sdk.v1+json",
               "Accept-Language": "de-DE"}
        if body is not None:
            hdr["Content-Type"] = "application/vnd.bsh.sdk.v1+json"
        with _client(timeout=15) as h:
            r = h.request(method, self.API + path, headers=hdr, content=json.dumps(body) if body is not None else None)
        if r.status_code >= 400:
            raise SmartError(self._err(r))
        return r.json().get("data", {}) if r.content else {}

    def devices(self):
        out = []
        for a in self._req("GET", "/api/homeappliances").get("homeappliances", []):
            label = HC_TYPE.get(a.get("type"), a.get("type", "Gerät"))
            out.append(dev(self.id, a["haId"], a.get("name") or label, "geraet", "", None,
                           f"{a.get('brand', '')} {a.get('vib', '')}".strip(), bool(a.get("connected", True)),
                           label=label, hctype=a.get("type", ""), search=f"{label} {a.get('brand', '')} {a.get('type', '')}"))
        return out

    def confirm(self, d, aktion, wert):
        if d["extra"].get("hctype") in HC_CONFIRM and aktion in ("programm", "an"):
            return f"Soll ich {d['extra']['label']} „{d['name']}“ wirklich {'mit ' + str(wert) if wert else 'aus der Ferne'} starten?"
        return None

    def _power(self, ha, on):
        vals = ["On"] if on else ["Standby", "Off"]
        last = None
        for v in vals:
            try:
                self._req("PUT", f"/api/homeappliances/{ha}/settings/BSH.Common.Setting.PowerState",
                          {"data": {"key": "BSH.Common.Setting.PowerState", "value": f"BSH.Common.EnumType.PowerState.{v}"}})
                return
            except SmartError as e:
                last = e
        raise last

    def _status(self, ha):
        st = {s["key"].rsplit(".", 1)[-1]: s.get("value") for s in self._req("GET", f"/api/homeappliances/{ha}/status").get("status", [])}
        return {k: (str(v).rsplit(".", 1)[-1] if isinstance(v, str) else v) for k, v in st.items()}

    def _programs(self, ha):
        return self._req("GET", f"/api/homeappliances/{ha}/programs/available").get("programs", [])

    def match_program(self, progs, wert):
        q = norm(wert)
        alias = HC_ALIAS.get(q)
        best, score = None, 0.0
        for p in progs:
            key = p.get("key", "")
            suffix = key.rsplit(".", 1)[-1]
            names = [norm(p.get("name", "")), norm(camel_words(key))]
            s = 0.0
            if alias and suffix.lower() == alias.lower():
                s = 4
            elif q in names:
                s = 3.5
            elif any(n.startswith(q) or q.startswith(n) for n in names if n):
                s = 2.5 - len(min(names, key=len)) / 100
            elif any(q in n for n in names if n):
                s = 2 - len(min(names, key=len)) / 100
            else:
                s = max(difflib.SequenceMatcher(None, q, n).ratio() for n in names if n) if any(names) else 0
                s = s if s >= 0.75 else 0
            if s > score:
                best, score = p, s
        return best

    def act(self, d, aktion, wert, opt):
        ha, n, label = d["ref"], d["name"], d["extra"].get("label", "Gerät")
        if aktion == "an":
            self._power(ha, True)
            return f"{label} „{n}“ ist eingeschaltet."
        if aktion == "aus":
            self._power(ha, False)
            return f"{label} „{n}“ ist ausgeschaltet."
        if aktion == "stopp":
            self._req("DELETE", f"/api/homeappliances/{ha}/programs/active")
            return f"Programm an „{n}“ abgebrochen."
        if aktion == "status":
            st = self._status(ha)
            parts = [f"{label} „{n}“: {HC_OPSTATE.get(st.get('OperationState'), st.get('OperationState') or 'unbekannt')}"]
            if st.get("DoorState"):
                parts.append("Tür " + {"Open": "offen", "Closed": "zu", "Locked": "verriegelt"}.get(st["DoorState"], st["DoorState"]))
            if st.get("RemoteControlStartAllowed") is False:
                parts.append("Fernstart ist am Gerät nicht erlaubt")
            if st.get("OperationState") in ("Run", "Pause", "DelayedStart"):
                try:
                    act = self._req("GET", f"/api/homeappliances/{ha}/programs/active")
                    parts.append("Programm " + (act.get("name") or camel_words(act.get("key", ""))))
                    for o in act.get("options", []):
                        k = o.get("key", "")
                        if k.endswith("RemainingProgramTime") and o.get("value"):
                            parts.append(f"noch {round(o['value'] / 60)} Min.")
                        if k.endswith("ProgramProgress") and o.get("value") is not None:
                            parts.append(f"{o['value']} % geschafft")
                except SmartError:
                    pass
            return ", ".join(parts) + "."
        if aktion == "programme":
            progs = self._programs(ha)
            if not progs:
                return f"„{n}“ meldet gerade keine Programme (ist es an und verbunden?)."
            return f"Programme von „{n}“: " + ", ".join(p.get("name") or camel_words(p["key"]) for p in progs) + "."
        if aktion == "temperatur" and d["extra"].get("hctype") in ("FridgeFreezer", "Refrigerator", "Freezer", "WineCooler"):
            sets = self._req("GET", f"/api/homeappliances/{ha}/settings").get("settings", [])
            keys = [s["key"] for s in sets if "SetpointTemperature" in s["key"]]
            want_freezer = "gefrier" in norm(f"{opt.get('geraet', '')} {wert}") or d["extra"]["hctype"] == "Freezer"
            keys.sort(key=lambda k: ("Freezer" in k) != want_freezer)
            if not keys:
                raise SmartError("Die Temperatur lässt sich hier nicht einstellen.")
            t = round(parse_temp(wert))
            self._req("PUT", f"/api/homeappliances/{ha}/settings/{keys[0]}", {"data": {"key": keys[0], "value": t, "unit": "°C"}})
            return f"„{n}“: {'Gefrierteil' if 'Freezer' in keys[0] else 'Kühlteil'} auf {t} °C gestellt."
        if aktion == "programm":
            if not wert:
                return self.act(d, "programme", None, opt)
            progs = self._programs(ha)
            p = self.match_program(progs, wert)
            if not p:
                names = ", ".join(x.get("name") or camel_words(x["key"]) for x in progs)
                return (f"„{wert}“ finde ich bei „{n}“ nicht." + (f" Möglich: {names}." if names else
                        " Das Gerät meldet gerade keine Programme – ist es an und mit dem WLAN verbunden?"))
            opts = []
            hct = d["extra"].get("hctype")
            if opt.get("menge"):
                opts.append({"key": "ConsumerProducts.CoffeeMaker.Option.FillQuantity", "value": int(float(opt["menge"])), "unit": "ml"})
            if opt.get("staerke"):
                s = HC_STRENGTH.get(norm(opt["staerke"]))
                if s:
                    opts.append({"key": "ConsumerProducts.CoffeeMaker.Option.BeanAmount",
                                 "value": f"ConsumerProducts.CoffeeMaker.EnumType.BeanAmount.{s}"})
            if opt.get("temperatur") and hct in ("Oven", "Microwave"):
                opts.append({"key": "Cooking.Oven.Option.SetpointTemperature", "value": int(float(opt["temperatur"])), "unit": "°C"})
            if opt.get("dauer"):
                opts.append({"key": "BSH.Common.Option.Duration", "value": int(float(opt["dauer"]) * 60), "unit": "seconds"})
            body = {"data": {"key": p["key"], "options": opts}}
            pname = p.get("name") or camel_words(p["key"])
            try:
                self._req("PUT", f"/api/homeappliances/{ha}/programs/active", body)
            except SmartError as e:
                if "nicht bereit" not in str(e) or hct != "CoffeeMaker":
                    raise
                st = self._status(ha)
                if st.get("PowerState") not in ("Standby", "Off") and st.get("OperationState") not in ("Inactive",):
                    raise
                self._power(ha, True)                  # Kaffeemaschine erst einschalten (spült kurz)
                for _ in range(30):
                    time.sleep(2)
                    if self._status(ha).get("OperationState") == "Ready":
                        break
                self._req("PUT", f"/api/homeappliances/{ha}/programs/active", body)
            extra = []
            if opt.get("menge"):
                extra.append(f"{int(float(opt['menge']))} ml")
            if opt.get("staerke"):
                extra.append(str(opt["staerke"]))
            if opt.get("temperatur") and hct in ("Oven", "Microwave"):
                extra.append(f"{int(float(opt['temperatur']))} °C")
            if opt.get("dauer"):
                extra.append(f"{int(float(opt['dauer']))} Min.")
            return f"„{n}“ startet {pname}" + (f" ({', '.join(extra)})" if extra else "") + "."
        return super().act(d, aktion, wert, opt)


# --------------------------------------------------------------------------
# Shelly (lokal, Gen1 und Gen2+)
# --------------------------------------------------------------------------
def local_subnets():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    return sorted({ip.rsplit(".", 1)[0] for ip in ips if re.match(r"(192\.168|10\.|172\.(1[6-9]|2\d|3[01]))", ip)})


class Shelly(Provider):
    id, name = "shelly", "Shelly"
    brands = "Shelly Plug, Plus/Pro 1/2PM, Dimmer, RGBW, Rollladen (Gen1 bis Gen4)"
    fields = (("hosts", "IP-Adressen (mit Komma)", "z. B. 192.168.178.50, 192.168.178.51", False),
              ("password", "Passwort", "optional, nur wenn am Shelly gesetzt", True))
    buttons = ("suchen",)
    help = "„Suchen“ findet alle Shellys im Heimnetz (dauert ca. 10 Sekunden). Passwort nur, wenn Sie am Shelly eines gesetzt haben."
    cache_secs = 10

    def connected(self):
        return bool(self.hosts())

    def hosts(self):
        return [h.strip() for h in re.split(r"[,;\s]+", str(self.c.get("hosts") or "")) if h.strip()]

    def _get(self, host, path, gen=1, **params):
        pw = self.c.get("password") or ""
        auth = None
        if pw:
            auth = httpx.DigestAuth("admin", pw) if gen >= 2 else httpx.BasicAuth("admin", pw)
        with _client(timeout=4, auth=auth) as h:
            r = h.get(f"http://{host}{path}", params={k: (str(v).lower() if isinstance(v, bool) else v) for k, v in params.items()})
        if r.status_code == 401:
            raise SmartError(f"Shelly {host}: Passwort falsch oder fehlt.")
        if r.status_code >= 400:
            raise SmartError(f"Shelly {host}: Fehler {r.status_code} {r.text[:120]}")
        return r.json() if r.content else {}

    def discover(self):
        nets = local_subnets()
        if not nets:
            raise SmartError("Kein Heimnetz gefunden.")

        def probe(ip):
            try:
                with _client(timeout=1.2) as h:
                    j = h.get(f"http://{ip}/shelly").json()
                return ip if ("gen" in j or "type" in j or "mac" in j) else None
            except Exception:
                return None
        cands = [f"{n}.{i}" for n in nets[:2] for i in range(1, 255)]
        with ThreadPoolExecutor(64) as ex:
            found = [ip for ip in ex.map(probe, cands) if ip]
        if not found:
            raise SmartError("Keine Shellys gefunden. Sind sie im selben WLAN? Sonst IP-Adressen aus der Shelly-App eintragen.")
        merged = list(dict.fromkeys(self.hosts() + found))
        self.c["hosts"] = ", ".join(merged)
        self.save()
        return f"{len(found)} Shelly gefunden: {', '.join(found)}."

    def _host_devices(self, host):
        info = self._get(host, "/shelly")
        gen = int(info.get("gen") or 1)
        model = str(info.get("model") or info.get("type") or "")
        plug = "PL" in model.upper() and "PLUS" not in model.upper() or "PLUG" in model.upper()
        out = []
        if gen >= 2:
            st = self._get(host, "/rpc/Shelly.GetStatus", gen)
            cfg = self._get(host, "/rpc/Shelly.GetConfig", gen)
            dname = (cfg.get("sys", {}).get("device", {}) or {}).get("name") or model or host
            comps = [k for k in st if re.match(r"(switch|light|cover|rgb|rgbw):\d+$", k)]
            for k in comps:
                kind, cid = k.split(":")
                s, c = st[k], cfg.get(k, {})
                nm = c.get("name") or (dname if len(comps) == 1 else f"{dname} {int(cid) + 1}")
                typ = {"switch": "steckdose" if plug else "schalter", "light": "licht", "rgb": "licht", "rgbw": "licht",
                       "cover": "rollladen"}[kind]
                info_t = []
                if s.get("apower") is not None:
                    info_t.append(f"{fmt_num(s['apower'])} W")
                if kind == "cover":
                    info_t.append({"open": "offen", "closed": "zu", "opening": "fährt auf", "closing": "fährt zu",
                                   "stopped": "gestoppt"}.get(s.get("state"), s.get("state", "")))
                    if s.get("current_pos") is not None:
                        info_t.append(f"{s['current_pos']} % offen")
                if kind in ("light", "rgb", "rgbw") and s.get("output") and s.get("brightness") is not None:
                    info_t.append(f"Helligkeit {s['brightness']} %")
                out.append(dev(self.id, f"{host}|{kind}|{cid}", nm, typ, "", s.get("output") if kind != "cover" else None,
                               ", ".join(i for i in info_t if i), True, gen=gen, kind=kind.replace("rgbw", "rgb"), host=host,
                               bri=s.get("brightness"), pos=s.get("current_pos")))
        else:
            st = self._get(host, "/status")
            cfg = self._get(host, "/settings")
            dname = cfg.get("name") or model or host
            mode = cfg.get("mode", "relay")
            if mode == "roller":
                for i, r in enumerate(st.get("rollers", [])):
                    nm = (cfg.get("rollers", [{}])[i] or {}).get("name") or dname
                    out.append(dev(self.id, f"{host}|roller|{i}", nm, "rollladen", "", None,
                                   f"{r.get('current_pos', '?')} % offen", True, gen=1, kind="roller", host=host, pos=r.get("current_pos")))
            else:
                relays = st.get("relays", [])
                for i, r in enumerate(relays):
                    c = (cfg.get("relays") or [{}] * len(relays))[i] or {}
                    nm = c.get("name") or (dname if len(relays) == 1 else f"{dname} {i + 1}")
                    meters = st.get("meters") or []
                    w = meters[i].get("power") if i < len(meters) else None
                    out.append(dev(self.id, f"{host}|relay|{i}", nm, "steckdose" if plug else "schalter", "", r.get("ison"),
                                   f"{fmt_num(w)} W" if w is not None else "", True, gen=1, kind="relay", host=host))
            for i, l in enumerate(st.get("lights", [])):
                nm = dname if len(st.get("lights", [])) == 1 else f"{dname} {i + 1}"
                out.append(dev(self.id, f"{host}|light|{i}", nm, "licht", "", l.get("ison"),
                               f"Helligkeit {l.get('brightness')} %" if l.get("ison") and l.get("brightness") is not None else "",
                               True, gen=1, kind="light", host=host, bri=l.get("brightness")))
        return out

    def devices(self):
        out = []

        def one(h):
            try:
                return self._host_devices(h)
            except Exception:
                return [dev(self.id, f"{h}|x|0", f"Shelly {h}", "schalter", "", None, "", False, gen=1, kind="x", host=h)]
        with ThreadPoolExecutor(8) as ex:
            for lst in ex.map(one, self.hosts()):
                out.extend(lst)
        return out

    def act(self, d, aktion, wert, opt):
        x = d["extra"]
        host, kind, gen, n = x["host"], x["kind"], x["gen"], d["name"]
        cid = d["ref"].rsplit("|", 1)[-1]
        if not d["erreichbar"]:
            raise SmartError(f"{n} ist gerade nicht erreichbar.")
        if kind in ("cover", "roller"):
            go = {"auf": "open", "an": "open", "zu": "close", "aus": "close", "stopp": "stop"}.get(aktion)
            if aktion in ("position", "helligkeit"):
                p = parse_level(wert, x.get("pos"))
                if gen >= 2:
                    self._get(host, "/rpc/Cover.GoToPosition", gen, id=cid, pos=p)
                else:
                    self._get(host, f"/roller/{cid}", gen, go="to_pos", roller_pos=p)
                return f"{n} fährt auf {p} % offen."
            if go:
                if gen >= 2:
                    self._get(host, f"/rpc/Cover.{go.capitalize()}", gen, id=cid)
                else:
                    self._get(host, f"/roller/{cid}", gen, go=go)
                return f"{n}: {'fährt auf' if go == 'open' else 'fährt zu' if go == 'close' else 'gestoppt'}."
            return super().act(d, aktion, wert, opt)
        comp = {"switch": "Switch", "light": "Light", "rgb": "RGB", "relay": "Switch"}.get(kind, "Switch")
        if aktion in ("an", "aus", "umschalten"):
            if gen >= 2:
                if aktion == "umschalten":
                    self._get(host, f"/rpc/{comp}.Toggle", gen, id=cid)
                else:
                    self._get(host, f"/rpc/{comp}.Set", gen, id=cid, on=aktion == "an")
            else:
                self._get(host, f"/{'light' if kind == 'light' else 'relay'}/{cid}", gen,
                          turn={"an": "on", "aus": "off", "umschalten": "toggle"}[aktion])
            return f"{n} ist {'an' if aktion == 'an' else 'aus' if aktion == 'aus' else 'umgeschaltet'}."
        if aktion == "helligkeit" and kind in ("light", "rgb"):
            p = parse_level(wert, x.get("bri") if d["an"] else None)
            if gen >= 2:
                self._get(host, f"/rpc/{comp}.Set", gen, id=cid, on=p > 0, brightness=max(1, p))
            else:
                self._get(host, f"/light/{cid}", gen, turn="on" if p > 0 else "off", brightness=max(1, p))
            return f"{n}: Helligkeit {p} %."
        if aktion == "farbe" and kind == "rgb" and gen >= 2:
            r, g, b = parse_rgb(wert)
            self._get(host, "/rpc/RGB.Set", gen, id=cid, on=True, rgb=f"[{r},{g},{b}]")
            return f"{n} leuchtet jetzt {wert}."
        return super().act(d, aktion, wert, opt)


# --------------------------------------------------------------------------
# AVM FRITZ!DECT über die FRITZ!Box (AHA-HTTP-Schnittstelle)
# --------------------------------------------------------------------------
def fritz_response(challenge, password):
    if challenge.startswith("2$"):
        _, it1, salt1, it2, salt2 = challenge.split("$")
        h1 = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt1), int(it1))
        h2 = hashlib.pbkdf2_hmac("sha256", h1, bytes.fromhex(salt2), int(it2))
        return f"{salt2}${h2.hex()}"
    pw = "".join(c if ord(c) < 256 else "." for c in password)
    return f"{challenge}-" + hashlib.md5(f"{challenge}-{pw}".encode("utf-16le")).hexdigest()


class Fritz(Provider):
    id, name = "fritz", "AVM FRITZ!DECT"
    brands = "FRITZ!DECT-Steckdosen, Heizkörperregler, Lampen, Rollladen und DECT-ULE-Geräte an der FRITZ!Box"
    fields = (("url", "FRITZ!Box-Adresse", "http://fritz.box", False), ("user", "Benutzer", "FRITZ!Box-Benutzer", False),
              ("password", "Kennwort", "Kennwort", True))
    help = ("Am besten einen eigenen Benutzer anlegen: fritz.box → System → FRITZ!Box-Benutzer → „Benutzer hinzufügen“ → "
            "Name z. B. „nova“, Recht „Smart Home“ anhaken.")
    sid = None

    def connected(self):
        return bool(self.c.get("user") and self.c.get("password"))

    def _base(self):
        u = str(self.c.get("url") or "http://fritz.box").strip().rstrip("/")
        return u if re.match(r"https?://", u) else "http://" + u

    def _login(self):
        with _client(verify=False) as h:
            x = ET.fromstring(h.get(self._base() + "/login_sid.lua?version=2").text)
            ch = x.findtext("Challenge") or ""
            block = int(x.findtext("BlockTime") or 0)
            if block > 0:
                time.sleep(min(block, 10))
            x = ET.fromstring(h.get(self._base() + "/login_sid.lua?version=2", params={
                "username": self.c.get("user", ""), "response": fritz_response(ch, self.c.get("password", ""))}).text)
        sid = x.findtext("SID") or "0" * 16
        if set(sid) == {"0"}:
            raise SmartError("FRITZ!Box: Benutzer oder Kennwort falsch (oder dem Benutzer fehlt das Recht „Smart Home“).")
        self.sid = sid
        return sid

    def _cmd(self, cmd, ain=None, **params):
        for attempt in (0, 1):
            sid = self.sid or self._login()
            q = {"switchcmd": cmd, "sid": sid, **params}
            if ain:
                q["ain"] = ain
            with _client(verify=False) as h:
                r = h.get(self._base() + "/webservices/homeautoswitch.lua", params=q)
            if r.status_code == 403 and attempt == 0:
                self.sid = None
                continue
            if r.status_code >= 400:
                raise SmartError(f"FRITZ!Box: Fehler {r.status_code} bei {cmd}.")
            return r.text.strip()
        raise SmartError("FRITZ!Box: Anmeldung fehlgeschlagen.")

    def devices(self):
        root = ET.fromstring(self._cmd("getdevicelistinfos"))
        out = []
        for e in list(root):
            ain = e.get("identifier", "").strip()
            name = e.findtext("name") or ain
            present = e.findtext("present") == "1"
            info, an, typ = [], None, "sensor"
            sw, hkr, blind = e.find("switch"), e.find("hkr"), e.find("blind")
            so, lvl, col = e.find("simpleonoff"), e.find("levelcontrol"), e.find("colorcontrol")
            extra = {"tag": e.tag}
            if sw is not None:
                typ, an = "steckdose", sw.findtext("state") == "1"
                pw = e.find("powermeter")
                if pw is not None and pw.findtext("power"):
                    info.append(f"{fmt_num(int(pw.findtext('power')) / 1000)} W")
            elif hkr is not None:
                typ = "thermostat"
                tist, tsoll = hkr.findtext("tist"), hkr.findtext("tsoll")
                if tist and tist.isdigit():
                    info.append(f"jetzt {fmt_num(int(tist) / 2)} °C")
                if tsoll and tsoll.isdigit():
                    v = int(tsoll)
                    info.append("aus" if v == 253 else "voll an" if v == 254 else f"Soll {fmt_num(v / 2)} °C")
                    an = v != 253
                    extra["tsoll"] = v / 2 if v < 253 else None
                kom = hkr.findtext("komfort")
                extra["komfort"] = int(kom) / 2 if kom and kom.isdigit() and int(kom) < 253 else 21
            elif blind is not None:
                typ = "rollladen"
                if lvl is not None and lvl.findtext("levelpercentage"):
                    info.append(f"{lvl.findtext('levelpercentage')} % zu")
            elif so is not None:
                typ = "licht" if (lvl is not None or col is not None) else "schalter"
                an = so.findtext("state") == "1"
                if an and lvl is not None and lvl.findtext("levelpercentage"):
                    info.append(f"Helligkeit {lvl.findtext('levelpercentage')} %")
            t = e.find("temperature")
            if t is not None and t.findtext("celsius") and typ != "thermostat":
                info.append(f"{fmt_num(int(t.findtext('celsius')) / 10)} °C")
            hum = e.find("humidity")
            if hum is not None and hum.findtext("rel_humidity"):
                info.append(f"{hum.findtext('rel_humidity')} % Luftfeuchte")
            if typ == "sensor" and not info:
                continue
            out.append(dev(self.id, ain, name, typ, "Gruppe" if e.tag == "group" else "", an, ", ".join(info), present, **extra))
        return out

    def act(self, d, aktion, wert, opt):
        ain, n, typ = d["ref"], d["name"], d["typ"]
        if typ == "steckdose" and aktion in ("an", "aus", "umschalten"):
            self._cmd({"an": "setswitchon", "aus": "setswitchoff", "umschalten": "setswitchtoggle"}[aktion], ain)
            return f"{n} ist {'an' if aktion == 'an' else 'aus' if aktion == 'aus' else 'umgeschaltet'}."
        if typ == "thermostat":
            if aktion == "temperatur":
                t = parse_temp(wert, d["extra"].get("tsoll"))
                t = max(8.0, min(28.0, round(t * 2) / 2))
                self._cmd("sethkrtsoll", ain, param=int(t * 2))
                return f"{n} ist auf {fmt_num(t)} °C gestellt."
            if aktion in ("an", "aus"):
                v = 253 if aktion == "aus" else int(d["extra"].get("komfort", 21) * 2)
                self._cmd("sethkrtsoll", ain, param=v)
                return f"{n} ist {'aus' if aktion == 'aus' else 'an (Komforttemperatur)'}."
        if typ == "rollladen":
            tgt = {"auf": "open", "an": "open", "zu": "close", "aus": "close", "stopp": "stop"}.get(aktion)
            if tgt:
                self._cmd("setblind", ain, target=tgt)
                return f"{n}: {'fährt auf' if tgt == 'open' else 'fährt zu' if tgt == 'close' else 'gestoppt'}."
            if aktion == "position":
                p = parse_level(wert)
                self._cmd("setlevelpercentage", ain, level=100 - p)
                return f"{n} fährt auf {p} % offen."
        if typ in ("licht", "schalter"):
            if aktion in ("an", "aus", "umschalten"):
                self._cmd("setsimpleonoff", ain, onoff={"an": 1, "aus": 0, "umschalten": 2}[aktion])
                return f"{n} ist {'an' if aktion == 'an' else 'aus' if aktion == 'aus' else 'umgeschaltet'}."
            if aktion == "helligkeit":
                p = parse_level(wert)
                if p == 0:
                    self._cmd("setsimpleonoff", ain, onoff=0)
                else:
                    self._cmd("setsimpleonoff", ain, onoff=1)
                    self._cmd("setlevelpercentage", ain, level=p)
                return f"{n}: Helligkeit {p} %."
            if aktion == "farbtemperatur":
                k = min((2700, 3000, 3400, 3800, 4200, 4700, 5300, 5900, 6500), key=lambda v: abs(v - parse_kelvin(wert)))
                self._cmd("setcolortemperature", ain, temperature=k, duration=0)
                return f"{n}: {k} K."
            if aktion == "farbe":
                h, s, _v = rgb_to_hs(parse_rgb(wert))
                self._cmd("setunmappedcolor", ain, hue=h, saturation=round(s * 255), duration=0)
                return f"{n} leuchtet jetzt {wert}."
        return super().act(d, aktion, wert, opt)


# --------------------------------------------------------------------------
# IKEA DIRIGERA (lokal)
# --------------------------------------------------------------------------
DIR_TYP = {"light": "licht", "outlet": "steckdose", "blinds": "rollladen", "airPurifier": "luftreiniger", "speaker": "medien",
           "environmentSensor": "sensor", "openCloseSensor": "sensor", "motionSensor": "sensor", "waterSensor": "sensor"}


class Dirigera(Provider):
    id, name = "dirigera", "IKEA DIRIGERA"
    brands = "IKEA Home smart: TRÅDFRI-Lampen, Steckdosen, Rollos (FYRTUR/KADRILJ/PRAKTLYSING), Luftreiniger, Sensoren"
    fields = (("ip", "IP des Hubs", "z. B. 192.168.178.60", False),)
    buttons = ("koppeln",)
    help = ("IP-Adresse steht in der IKEA Home smart App (Hub → Einstellungen) oder im Router. Eintragen, „Koppeln“ klicken "
            "und dann innerhalb von 60 Sekunden den Aktionsknopf unten am Hub kurz drücken.")
    pending = None

    def connected(self):
        return bool(self.c.get("ip") and self.c.get("token"))

    def info(self):
        p = self.pending
        if p and p.get("wait"):
            return "Jetzt den Aktionsknopf unten am DIRIGERA-Hub drücken …"
        if p and p.get("error"):
            return "⚠ " + p["error"]
        return ""

    def _base(self):
        return f"https://{self.c['ip']}:8443/v1"

    def pair(self):
        if not self.c.get("ip"):
            raise SmartError("Zuerst die IP des Hubs eintragen und speichern.")
        verifier = "".join(secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~") for _ in range(128))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        with _client(verify=False) as h:
            r = h.get(self._base() + "/oauth/authorize", params={"audience": "homesmart.local", "response_type": "code",
                                                                  "code_challenge": challenge, "code_challenge_method": "S256"})
        if r.status_code >= 400 or "code" not in r.text:
            raise SmartError(f"Der Hub antwortet nicht wie erwartet ({r.status_code}). Stimmt die IP?")
        code = r.json()["code"]
        self.pending = {"wait": True}
        threading.Thread(target=self._poll, args=(code, verifier), daemon=True).start()
        return "Jetzt innerhalb von 60 Sekunden den Aktionsknopf unten am Hub drücken."

    def _poll(self, code, verifier):
        end = time.time() + 70
        while time.time() < end:
            time.sleep(2)
            try:
                with _client(verify=False) as h:
                    r = h.post(self._base() + "/oauth/token", data={"code": code, "name": socket.gethostname() or "Nova",
                                                                     "grant_type": "authorization_code", "code_verifier": verifier})
                if r.status_code == 200 and r.json().get("access_token"):
                    self.c["token"] = r.json()["access_token"]
                    self.save()
                    self.pending = None
                    self.hub.invalidate()
                    return
            except Exception:
                pass
        self.pending = {"error": "Kein Knopfdruck erkannt – bitte nochmal „Koppeln“."}

    def _req(self, method, path, body=None):
        with _client(verify=False) as h:
            r = h.request(method, self._base() + path, headers={"Authorization": f"Bearer {self.c.get('token', '')}"},
                          json=body)
        if r.status_code == 401:
            raise SmartError("IKEA-Hub: Kopplung ungültig – bitte neu koppeln.")
        if r.status_code >= 400:
            raise SmartError(f"IKEA-Hub: Fehler {r.status_code} {r.text[:150]}")
        return r.json() if r.content else {}

    def devices(self):
        out = []
        for x in self._req("GET", "/devices"):
            typ = DIR_TYP.get(x.get("deviceType"))
            if not typ:
                continue
            a = x.get("attributes", {})
            info, an = [], a.get("isOn")
            if typ == "licht" and an and a.get("lightLevel") is not None:
                info.append(f"Helligkeit {a['lightLevel']} %")
            if typ == "rollladen" and a.get("blindsCurrentLevel") is not None:
                info.append(f"{100 - a['blindsCurrentLevel']} % offen")
            if a.get("currentTemperature") is not None:
                info.append(f"{fmt_num(a['currentTemperature'])} °C")
            if a.get("currentRH") is not None:
                info.append(f"{a['currentRH']} % Luftfeuchte")
            if a.get("isOpen") is not None:
                info.append("offen" if a["isOpen"] else "zu")
            if a.get("isDetected") is not None:
                info.append("Bewegung" if a["isDetected"] else "keine Bewegung")
            if typ == "sensor" and not info:
                continue
            out.append(dev(self.id, x["id"], a.get("customName") or x.get("deviceType"), typ, (x.get("room") or {}).get("name", ""),
                           an, ", ".join(info), x.get("isReachable", True), level=a.get("lightLevel"),
                           pos=None if a.get("blindsCurrentLevel") is None else 100 - a["blindsCurrentLevel"],
                           caps=(x.get("capabilities") or {}).get("canReceive", [])))
        try:
            for s in self._req("GET", "/scenes"):
                out.append(dev(self.id, "scene:" + s["id"], (s.get("info") or {}).get("name", "Szene"), "szene"))
        except Exception:
            pass
        return out

    def _patch(self, d, **attrs):
        self._req("PATCH", f"/devices/{d['ref']}", [{"attributes": attrs}])

    def act(self, d, aktion, wert, opt):
        n, typ = d["name"], d["typ"]
        if d["ref"].startswith("scene:"):
            if aktion in ("an", "szene"):
                self._req("POST", f"/scenes/{d['ref'][6:]}/trigger")
                return f"Szene „{n}“ ist aktiv."
            return super().act(d, aktion, wert, opt)
        if typ == "rollladen":
            p = {"auf": 100, "an": 100, "zu": 0, "aus": 0}.get(aktion)
            if aktion in ("position", "helligkeit"):
                p = parse_level(wert, d["extra"].get("pos"))
            if p is not None:
                self._patch(d, blindsTargetLevel=100 - p)
                return f"{n} fährt auf {p} % offen."
        if aktion in ("an", "aus", "umschalten") and typ != "sensor":
            on = (not d["an"]) if aktion == "umschalten" else aktion == "an"
            self._patch(d, isOn=on)
            return f"{n} ist {'an' if on else 'aus'}."
        if typ == "licht":
            if aktion == "helligkeit":
                p = parse_level(wert, d["extra"].get("level") if d["an"] else None)
                if p == 0:
                    self._patch(d, isOn=False)
                else:
                    self._patch(d, isOn=True)
                    self._patch(d, lightLevel=max(1, p))
                return f"{n}: Helligkeit {p} %."
            if aktion == "farbtemperatur":
                k = parse_kelvin(wert)
                self._patch(d, colorTemperature=k)
                return f"{n}: {k} K."
            if aktion == "farbe":
                h, s, _v = rgb_to_hs(parse_rgb(wert))
                self._patch(d, colorHue=h, colorSaturation=s)
                return f"{n} leuchtet jetzt {wert}."
        return super().act(d, aktion, wert, opt)


# --------------------------------------------------------------------------
# Govee (Cloud, API-Key)
# --------------------------------------------------------------------------
class Govee(Provider):
    id, name = "govee", "Govee"
    brands = "Govee-Lampen, LED-Streifen, Steckdosen, Luftbefeuchter …"
    fields = (("api_key", "API-Key", "Govee API-Key", True),)
    help = "API-Key in der Govee Home App: Profil → Einstellungen (Zahnrad) → „API-Key beantragen“ – kommt per E-Mail."
    cache_secs = 120
    API = "https://openapi.api.govee.com/router/api/v1"

    def _req(self, method, path, body=None):
        with _client() as h:
            r = h.request(method, self.API + path, headers={"Govee-API-Key": self.c.get("api_key", "").strip()}, json=body)
        if r.status_code == 401:
            raise SmartError("Govee lehnt den API-Key ab.")
        if r.status_code == 429:
            raise SmartError("Govee: zu viele Anfragen – bitte kurz warten.")
        j = r.json() if r.content else {}
        if r.status_code >= 400 or j.get("code") not in (200, None):
            raise SmartError(f"Govee: {j.get('msg') or j.get('message') or r.status_code}")
        return j

    def devices(self):
        out = []
        for x in self._req("GET", "/user/devices").get("data", []):
            t = str(x.get("type", ""))
            typ = "licht" if "light" in t else "steckdose" if "socket" in t else "geraet"
            caps = {c.get("instance"): c for c in x.get("capabilities", [])}
            out.append(dev(self.id, f"{x['sku']}|{x['device']}", x.get("deviceName") or x["sku"], typ, "", None, "", True,
                           sku=x["sku"], device=x["device"], caps=list(caps)))
        return out

    def _control(self, d, ctype, instance, value):
        self._req("POST", "/device/control", {"requestId": str(uuid.uuid4()), "payload": {
            "sku": d["extra"]["sku"], "device": d["extra"]["device"],
            "capability": {"type": ctype, "instance": instance, "value": value}}})

    def _state(self, d):
        j = self._req("POST", "/device/state", {"requestId": str(uuid.uuid4()), "payload": {
            "sku": d["extra"]["sku"], "device": d["extra"]["device"]}})
        return {c.get("instance"): (c.get("state") or {}).get("value") for c in (j.get("payload") or {}).get("capabilities", [])}

    def act(self, d, aktion, wert, opt):
        n = d["name"]
        if aktion == "status":
            st = self._state(d)
            parts = [f"{n}: {'an' if st.get('powerSwitch') else 'aus'}"]
            if st.get("brightness") is not None and st.get("powerSwitch"):
                parts.append(f"Helligkeit {st['brightness']} %")
            if st.get("online") is False:
                parts = [f"{n}: nicht erreichbar"]
            return ", ".join(parts) + "."
        if aktion in ("an", "aus", "umschalten"):
            on = (not self._state(d).get("powerSwitch")) if aktion == "umschalten" else aktion == "an"
            self._control(d, "devices.capabilities.on_off", "powerSwitch", 1 if on else 0)
            return f"{n} ist {'an' if on else 'aus'}."
        if aktion == "helligkeit":
            p = parse_level(wert, self._state(d).get("brightness") if re.search(r"heller|dunkler", norm(wert)) else None)
            if p == 0:
                self._control(d, "devices.capabilities.on_off", "powerSwitch", 0)
            else:
                self._control(d, "devices.capabilities.range", "brightness", max(1, p))
            return f"{n}: Helligkeit {p} %."
        if aktion == "farbe":
            r, g, b = parse_rgb(wert)
            self._control(d, "devices.capabilities.color_setting", "colorRgb", (r << 16) + (g << 8) + b)
            return f"{n} leuchtet jetzt {wert}."
        if aktion == "farbtemperatur":
            k = parse_kelvin(wert)
            self._control(d, "devices.capabilities.color_setting", "colorTemperatureK", k)
            return f"{n}: {k} K."
        return super().act(d, aktion, wert, opt)


# --------------------------------------------------------------------------
# Tuya / Smart Life (Cloud)
# --------------------------------------------------------------------------
TUYA_HOSTS = {"eu": "https://openapi.tuyaeu.com", "eu-west": "https://openapi-weaz.tuyaeu.com",
              "us": "https://openapi.tuyaus.com", "us-east": "https://openapi-ueaz.tuyaus.com",
              "cn": "https://openapi.tuyacn.com", "in": "https://openapi.tuyain.com"}
TUYA_TYP = {"dj": "licht", "dd": "licht", "xdd": "licht", "fwd": "licht", "dc": "licht", "tgq": "licht", "tgkg": "licht",
            "fsd": "licht", "cz": "steckdose", "pc": "steckdose", "kg": "schalter", "tdq": "schalter", "cl": "rollladen",
            "clkg": "rollladen", "wk": "thermostat", "wkf": "thermostat", "kt": "klima", "sd": "staubsauger",
            "fs": "ventilator", "kj": "luftreiniger", "wsdcg": "sensor", "mcs": "sensor"}
TUYA_SWITCH = ("switch_led", "switch", "switch_1", "power")


class Tuya(Provider):
    id, name = "tuya", "Tuya / Smart Life"
    brands = "Smart Life, Tuya, Lidl Smart Home, Nedis, Lsc, Moes, Gosund, Blitzwolf u. v. m."
    fields = (("access_id", "Access ID", "Access ID / Client ID", False), ("access_secret", "Access Secret", "Access Secret", True),
              ("region", "Rechenzentrum", "eu (Central Europe), eu-west, us, us-east, cn, in", False))
    help = ("Einmalig (kostenlos, ca. 10 Min.): auf iot.tuya.com registrieren → Cloud → Development → „Create Cloud Project“ "
            "(Industry „Smart Home“, Development Method „Smart Home“, Data Center „Central Europe“) → im Projekt Reiter "
            "„Devices“ → „Link App Account“ → QR-Code mit der Smart Life/Tuya-App scannen (Ich → oben rechts Scannen). "
            "Unter „Overview“ Access ID und Access Secret kopieren und hier eintragen.")
    cache_secs = 30
    tok = None
    specs = None

    def connected(self):
        return bool(self.c.get("access_id") and self.c.get("access_secret"))

    def _host(self):
        return TUYA_HOSTS.get(str(self.c.get("region") or "eu").strip().lower().split(" ")[0], TUYA_HOSTS["eu"])

    def _sign(self, method, path, body, token, t):
        content_hash = hashlib.sha256((body or "").encode()).hexdigest()
        string_to_sign = f"{method}\n{content_hash}\n\n{path}"
        msg = self.c["access_id"].strip() + (token or "") + t + string_to_sign
        return hmac.new(self.c["access_secret"].strip().encode(), msg.encode(), hashlib.sha256).hexdigest().upper()

    def _raw(self, method, path, body=None, token=None):
        t = str(int(time.time() * 1000))
        data = json.dumps(body) if body is not None else ""
        hdr = {"client_id": self.c["access_id"].strip(), "t": t, "sign_method": "HMAC-SHA256",
               "sign": self._sign(method, path, data, token, t)}
        if token:
            hdr["access_token"] = token
        if body is not None:
            hdr["Content-Type"] = "application/json"
        with _client() as h:
            r = h.request(method, self._host() + path, headers=hdr, content=data or None)
        j = r.json() if r.content else {}
        if not j.get("success"):
            code = j.get("code")
            if code in (1010, 1011):
                self.tok = None
            msg = j.get("msg") or r.status_code
            if code == 1004:
                msg = "Signatur ungültig – Access ID/Secret prüfen"
            elif code == 28841105 or "No permissions" in str(msg):
                msg = f"{msg} – im Tuya-Projekt fehlt eine API-Freigabe oder das falsche Rechenzentrum ist gewählt"
            raise SmartError(f"Tuya: {msg}")
        return j.get("result")

    def _token(self):
        if self.tok and time.time() < self.tok[1]:
            return self.tok[0]
        r = self._raw("GET", "/v1.0/token?grant_type=1")
        self.tok = (r["access_token"], time.time() + int(r.get("expire_time", 7200)) - 120)
        return self.tok[0]

    def _req(self, method, path, body=None):
        try:
            return self._raw(method, path, body, self._token())
        except SmartError:
            if self.tok is None:
                return self._raw(method, path, body, self._token())
            raise

    def devices(self):
        items, last = [], ""
        try:
            for _ in range(10):
                q = "/v1.0/iot-01/associated-users/devices?size=100" + (f"&last_row_key={last}" if last else "")
                r = self._req("GET", q)
                items += r.get("devices", [])
                last = r.get("last_row_key", "")
                if not r.get("has_more") or not last:
                    break
        except SmartError:
            if items:
                raise
            items = self._req("GET", "/v2.0/cloud/thing/device?page_size=20") or []
        out = []
        for x in items:
            st = {s["code"]: s["value"] for s in x.get("status", []) if "code" in s}
            typ = TUYA_TYP.get(x.get("category"), "geraet")
            sw = next((c for c in TUYA_SWITCH if c in st), None)
            info = []
            for code in ("va_temperature", "temp_current"):
                if code in st:
                    info.append(f"{st[code] / 10 if st[code] > 60 else st[code]} °C".replace(".", ","))
                    break
            if "va_humidity" in st or "humidity_value" in st:
                info.append(f"{st.get('va_humidity', st.get('humidity_value'))} % Luftfeuchte")
            if "cur_power" in st:
                info.append(f"{fmt_num(st['cur_power'] / 10)} W")
            out.append(dev(self.id, x["id"], x.get("name") or x.get("product_name") or x["id"], typ, "",
                           st.get(sw) if sw else None, ", ".join(info), bool(x.get("online", x.get("isOnline", True))),
                           status=st, switch=sw, category=x.get("category")))
        return out

    def _spec(self, did):
        self.specs = self.specs or {}
        if did not in self.specs:
            r = self._req("GET", f"/v1.0/iot-03/devices/{did}/specification") or {}
            self.specs[did] = {f["code"]: json.loads(f.get("values") or "{}") for f in r.get("functions", [])}
        return self.specs[did]

    def _send(self, d, cmds):
        self._req("POST", f"/v1.0/iot-03/devices/{d['ref']}/commands", {"commands": [{"code": c, "value": v} for c, v in cmds]})

    def _range(self, spec, code, frac=None, value=None):
        v = spec.get(code, {})
        lo, hi, scale = v.get("min", 0), v.get("max", 1000), int(v.get("scale", 0))
        if frac is not None:
            return round(lo + (hi - lo) * frac)
        return max(lo, min(hi, round(value * 10 ** scale)))

    def act(self, d, aktion, wert, opt):
        n, st, x = d["name"], d["extra"]["status"], d["extra"]
        if not d["erreichbar"]:
            raise SmartError(f"{n} ist gerade offline.")
        sw = x.get("switch")
        if d["typ"] == "rollladen":
            m = {"auf": "open", "an": "open", "zu": "close", "aus": "close", "stopp": "stop"}.get(aktion)
            if aktion in ("position", "helligkeit"):
                p = parse_level(wert)
                self._send(d, [("percent_control", p)])
                return f"{n} fährt auf {p} %."
            if m:
                self._send(d, [("control", m)])
                return f"{n}: {'fährt auf' if m == 'open' else 'fährt zu' if m == 'close' else 'gestoppt'}."
        if aktion in ("an", "aus", "umschalten") and sw:
            on = (not st.get(sw)) if aktion == "umschalten" else aktion == "an"
            self._send(d, [(sw, on)])
            return f"{n} ist {'an' if on else 'aus'}."
        spec = self._spec(d["ref"])
        if aktion == "helligkeit":
            code = next((c for c in ("bright_value_v2", "bright_value", "bright_value_1") if c in spec), None)
            if not code:
                return super().act(d, aktion, wert, opt)
            p = parse_level(wert)
            cmds = [(sw, p > 0)] if sw else []
            if p > 0:
                if "work_mode" in spec:
                    cmds.append(("work_mode", "white"))
                cmds.append((code, self._range(spec, code, frac=p / 100)))
            self._send(d, cmds)
            return f"{n}: Helligkeit {p} %."
        if aktion == "farbtemperatur":
            code = next((c for c in ("temp_value_v2", "temp_value") if c in spec), None)
            if not code:
                return super().act(d, aktion, wert, opt)
            k = parse_kelvin(wert)
            cmds = ([(sw, True)] if sw else []) + ([("work_mode", "white")] if "work_mode" in spec else [])
            self._send(d, cmds + [(code, self._range(spec, code, frac=max(0, min(1, (k - 2700) / 3800))))])
            return f"{n}: {k} K."
        if aktion == "farbe":
            code = next((c for c in ("colour_data_v2", "colour_data") if c in spec), None)
            if not code:
                return super().act(d, aktion, wert, opt)
            h, s, v = rgb_to_hs(parse_rgb(wert))
            mx = 1000 if code.endswith("v2") else 255
            cmds = ([(sw, True)] if sw else []) + ([("work_mode", "colour")] if "work_mode" in spec else [])
            self._send(d, cmds + [(code, {"h": h, "s": round(s * mx), "v": round(max(v, 0.5) * mx)})])
            return f"{n} leuchtet jetzt {wert}."
        if aktion == "temperatur":
            code = next((c for c in ("temp_set", "temp_set_f") if c in spec), None)
            if not code:
                return super().act(d, aktion, wert, opt)
            t = parse_temp(wert)
            self._send(d, [(code, self._range(spec, code, value=t))])
            return f"{n} ist auf {fmt_num(t)} °C gestellt."
        return super().act(d, aktion, wert, opt)


PROVIDERS = (HomeAssistant, Hue, HomeConnect, Shelly, Fritz, Dirigera, Govee, Tuya)


# --------------------------------------------------------------------------
# Zentrale: Geräteliste, Namen finden, Werkzeug
# --------------------------------------------------------------------------
class SmartHome:
    def __init__(self, data_dir, log=print):
        self.file = Path(data_dir) / "smarthome.json"
        self.log = log
        try:
            self.conf = json.loads(self.file.read_text(encoding="utf-8"))
        except Exception:
            self.conf = {}
        self.providers = {P.id: P(self) for P in PROVIDERS}
        self.cache = {}                                # provider -> (zeit, geräte, fehler)
        self.lock = threading.RLock()

    def save(self):
        with self.lock:
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.conf, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.file)

    def invalidate(self, pid=None):
        with self.lock:
            if pid:
                self.cache.pop(pid, None)
            else:
                self.cache.clear()

    def active(self):
        return [p for p in self.providers.values() if p.connected()]

    def devices(self, refresh=False):
        out, errors = [], []
        todo = []
        now = time.time()
        for p in self.active():
            c = self.cache.get(p.id)
            if c and not refresh and now - c[0] < p.cache_secs:
                out.extend(c[1])
                if c[2]:
                    errors.append(c[2])
            else:
                todo.append(p)

        def load(p):
            try:
                return p, p.devices(), ""
            except Exception as e:
                return p, [], f"{p.name}: {e}"
        if todo:
            with ThreadPoolExecutor(len(todo)) as ex:
                for p, lst, err in ex.map(load, todo):
                    with self.lock:
                        old = self.cache.get(p.id)
                        if err and old and old[1]:
                            lst = old[1]                # Gerätenamen behalten, wenn der Dienst kurz hakt
                        self.cache[p.id] = (time.time(), lst, err)
                    out.extend(lst)
                    if err:
                        errors.append(err)
                        self.log(f"Smart Home {err}")
        return out, errors

    # ---------- Namen auflösen ----------
    @staticmethod
    def _typ_from_words(words):
        for typ, ws in TYP_WORDS.items():
            if any(w in ws for w in words):
                return typ
        return None

    def resolve(self, devs, geraet=None, raum=None, typ=None, aktion=None):
        q = norm(geraet)
        words = q.split()
        typ = typ and (self._typ_from_words(norm(typ).split()) or norm(typ))
        cand = [d for d in devs if d["typ"] != "szene"] if aktion != "szene" else [d for d in devs if d["typ"] in ("szene", "skript")]
        if raum:
            r = norm(raum)
            cand = [d for d in cand if r and (r in norm(d["raum"]) or r in norm(d["name"]))]
        if typ:
            cand = [d for d in cand if d["typ"] == typ or (typ == "licht" and d["typ"] == "licht")] or cand
        if not q:
            return cand if (raum or typ) else []
        if q in ("alle", "alles", "ueberall", "ganze haus", "ganzes haus", "haus", "wohnung"):
            t = typ or ("licht" if aktion in ("an", "aus", "helligkeit", "farbe", "farbtemperatur", "umschalten") else None)
            return [d for d in cand if not t or d["typ"] == t]

        def text(d):
            return norm(f"{d['name']} {d['extra'].get('search', '')}")
        exact = [d for d in cand if norm(d["name"]) == q]
        if exact:
            return exact[:1] if len({x["typ"] for x in exact}) > 1 else exact
        # nur Raum + Typ ("Licht Wohnzimmer", "alle Lampen im Bad", "Wohnzimmer") -> alle passenden Geräte im Raum
        filler = ("im", "in", "der", "die", "das", "den", "dem", "vom", "von", "am", "alle", "alles", "ganze", "ganzen", "komplette")
        wt = self._typ_from_words(words)
        rooms_all = {norm(d["raum"]) for d in cand if d["raum"]}
        left = [w for w in words if w not in filler and not (wt and w in TYP_WORDS[wt])]
        room_q = " ".join(left)
        if room_q and room_q in rooms_all:
            t = wt or typ or ("licht" if aktion in ROOM_WIDE[:6] else None)
            inroom = [d for d in cand if norm(d["raum"]) == room_q and (not t or d["typ"] == t)]
            if inroom:
                return inroom
        # ganze Anfrage steckt im Namen ("Stehlampe" in "Stehlampe Wohnzimmer") oder umgekehrt
        part = [d for d in cand if q in text(d) or (norm(d["name"]) and norm(d["name"]) in q)]
        if part:
            part.sort(key=lambda d: (q not in text(d), abs(len(norm(d["name"])) - len(q))))
            best = part[0]
            same = [d for d in part if norm(d["name"]) == norm(best["name"])]
            return same if len(same) > 1 else [best]
        # Raum + Typ aus den Wörtern ("Licht Wohnzimmer", "Wohnzimmerlampe", "Heizung im Bad")
        t = self._typ_from_words(words) or next((tp for tp, ws in TYP_WORDS.items() if any(w.endswith(x) for w in words for x in ws if len(x) > 4)), None)
        rest = [w for w in words if w not in ("im", "in", "der", "die", "das", "den", "dem", "vom", "von", "am", "an")]
        rooms = {norm(d["raum"]) for d in cand if d["raum"]}
        room = next((r for r in rooms if r and any(w == r or w.startswith(r) or r.startswith(w) and len(w) > 2 for w in rest)), None)
        if room:
            inroom = [d for d in cand if norm(d["raum"]) == room]
            t = t or typ or ("licht" if aktion in ROOM_WIDE[:6] else None)
            inroom = [d for d in inroom if not t or d["typ"] == t] or ([] if t else inroom)
            if inroom:
                return inroom
        if t:
            ofs = [d for d in cand if d["typ"] == t]
            others = [w for w in rest if w not in TYP_WORDS[t]]
            if ofs and others:
                hit = [d for d in ofs if any(w in text(d) or w in norm(d["raum"]) for w in others)]
                if hit:
                    return hit
            if ofs and len(ofs) == 1:
                return ofs
        # unscharf (Tippfehler, Spracherkennung)
        scored = []
        for d in cand:
            r = max(difflib.SequenceMatcher(None, q, norm(d["name"])).ratio(),
                    max((difflib.SequenceMatcher(None, q, w).ratio() for w in norm(d["name"]).split()), default=0) * 0.9)
            scored.append((r, d))
        scored.sort(key=lambda x: -x[0])
        if scored and scored[0][0] >= 0.72:
            return [scored[0][1]]
        return []

    def setup_text(self):
        lines = []
        for p in self.providers.values():
            ok = p.connected()
            c = self.cache.get(p.id)
            err = c[2] if c else ""
            lines.append(f"- {p.name}: {'verbunden' if ok and not err else 'Fehler: ' + err if ok else 'nicht eingerichtet'}")
        return ("Smart-Home-Anbindungen:\n" + "\n".join(lines) +
                "\nEinrichten: Nova ⚙ → „Smart Home“. Alles Übrige (Bosch Smart Home, Homematic IP, tado, Netatmo, Miele, Sonos, "
                "Matter, Zigbee …) über Home Assistant. Alexa und Google Home haben keine offene Schnittstelle.")

    # ---------- Werkzeug ----------
    def find(self, geraet=None, raum=None, typ=None, aktion=None):
        devs, errors = self.devices()
        hits = self.resolve(devs, geraet, raum, typ, aktion)
        return devs, hits, errors

    def confirm_question(self, inp):
        """(Frage, Detail) wenn die Aktion vorher bestätigt werden muss (Schloss öffnen, Backofen starten …)."""
        aktion = inp.get("aktion")
        if aktion in (None, "geraete", "status", "einrichtung", "programme"):
            return None
        if aktion == "befehl":
            w = norm(inp.get("wert"))
            if re.search(r"(auf|ent)schliess|entsperr|oeffne.*(tuer|tor|garage)|alarm.*(aus|unscharf)|deaktiviere.*alarm", w):
                return (f"Soll ich das wirklich an Home Assistant geben: „{inp.get('wert')}“?", "Smart Home")
            return None
        try:
            _d, hits, _e = self.find(inp.get("geraet"), inp.get("raum"), inp.get("typ"), aktion)
        except Exception:
            return None
        for d in hits[:10]:
            q = self.providers[d["prov"]].confirm(d, aktion, inp.get("wert") or inp.get("programm"))
            if q:
                return (q, "Smart Home")
        return None

    def tool(self, aktion, geraet=None, wert=None, raum=None, typ=None, menge=None, staerke=None, temperatur=None, dauer=None):
        aktion = str(aktion or "").strip().lower()
        if not self.active():
            return ("Noch kein Smart Home verbunden. Einrichten: Nova ⚙ → „Smart Home“ (Home Assistant, Philips Hue, "
                    "Home Connect für Bosch/Siemens/Neff, Shelly, FRITZ!DECT, IKEA, Govee, Tuya/Smart Life).")
        if aktion == "einrichtung":
            self.devices(refresh=True)
            return self.setup_text()
        if aktion == "befehl":
            ha = self.providers["homeassistant"]
            if not ha.connected():
                return "Freie Befehle gehen über Home Assistant – das ist noch nicht verbunden."
            return ha.command(str(wert or geraet or ""))
        if aktion == "szene" and not geraet and wert:
            geraet, wert = wert, None
        devs, errors = self.devices(refresh=aktion == "geraete")
        warn = ("\n(Hinweis: " + "; ".join(errors) + ")") if errors else ""
        if aktion == "geraete" or (aktion == "status" and not geraet and not raum and not typ):
            sel = self.resolve(devs, geraet, raum, typ, aktion) if (geraet or raum or typ) else devs
            sel = [d for d in sel if d["typ"] not in ("szene", "skript", "knopf")] + [d for d in sel if d["typ"] in ("szene", "skript")]
            if not sel:
                return "Keine passenden Geräte gefunden." + warn
            lines = [dev_line(d) for d in sel[:120]]
            more = f"\n… und {len(sel) - 120} weitere" if len(sel) > 120 else ""
            return f"{len(sel)} Geräte:\n" + "\n".join(lines) + more + warn
        hits = self.resolve(devs, geraet, raum, typ, aktion)
        if not hits:
            names = ", ".join(sorted({d["name"] for d in devs if d["typ"] not in ("szene", "sensor")})[:40])
            what = geraet or raum or typ or "?"
            return (f"Ich finde kein Gerät „{what}“. Vorhanden: {names or 'keine'}." + warn)
        if aktion == "status":
            out = []
            for d in hits[:20]:
                p = self.providers[d["prov"]]
                if d["prov"] in ("homeconnect", "govee"):
                    try:
                        out.append(p.act(d, "status", wert, {}))
                        continue
                    except SmartError as e:
                        out.append(f"{d['name']}: {e}")
                        continue
                out.append(dev_line(d)[2:])
            return "\n".join(out)
        opt = {"menge": menge, "staerke": staerke, "temperatur": temperatur, "dauer": dauer, "geraet": geraet}
        if aktion == "programm" and not wert and geraet and not hits[0]["prov"] == "homeconnect":
            return "Programme gibt es nur bei Haushaltsgeräten (Home Connect)."
        if aktion == "temperatur" and hits[0]["prov"] == "homeconnect" and hits[0]["extra"].get("hctype") in ("Oven", "Microwave"):
            return "Beim Backofen die Temperatur bitte mit dem Programm angeben (aktion programm, wert=Heißluft, temperatur=180)."
        results, fails = [], []
        if len(hits) > 1 and aktion in ("programm", "programme", "lautstaerke", "entsperren"):
            hits = hits[:1]

        def one(d):
            p = self.providers[d["prov"]]
            try:
                return p.act(d, aktion, wert, opt), None
            except SmartError as e:
                return None, str(e)
            except httpx.HTTPError as e:
                return None, f"{d['name']}: nicht erreichbar ({type(e).__name__})"
            except Exception as e:
                return None, f"{d['name']}: {type(e).__name__}: {e}"
        with ThreadPoolExecutor(min(8, len(hits))) as ex:
            for ok, err in ex.map(one, hits[:40]):
                (results if ok else fails).append(ok or err)
        for pid in {d["prov"] for d in hits}:
            self.invalidate(pid)
        if len(hits) > 3 and results and not fails:
            raum = hits[0]["raum"] if hits[0]["raum"] and len({d["raum"] for d in hits}) == 1 else ""
            return (f"Erledigt für {len(results)} Geräte{' in ' + raum if raum else ''}: "
                    + ", ".join(d["name"] for d in hits[:12]) + (" …" if len(hits) > 12 else "") + ".")
        return "\n".join(results + [("Fehler: " + f) if not f.startswith("Fehler") else f for f in fails])

    # ---------- Einstellungen ----------
    def status(self):
        out = []
        for p in self.providers.values():
            c = self.cache.get(p.id)
            out.append({"id": p.id, "name": p.name, "brands": p.brands, "help": p.help, "buttons": list(p.buttons),
                         "connected": p.connected(), "info": p.info(), "error": (c[2] if c else ""),
                         "count": len(c[1]) if c else None,
                         "fields": [{"key": k, "label": l, "placeholder": ph, "secret": s,
                                     "value": "" if s else str(p.c.get(k) or ""), "set": bool(p.c.get(k))}
                                    for k, l, ph, s in p.fields]})
        return out

    def configure(self, pid, values):
        p = self.providers.get(pid)
        if not p:
            raise SmartError("Unbekannte Anbindung.")
        for k, _l, _ph, secret in p.fields:
            if k in values:
                v = str(values[k] or "").strip()[:500]
                if secret and not v:
                    continue                           # leeres Geheimfeld = alten Wert behalten
                p.c[k] = v
        self.save()
        self.invalidate(pid)
        if not p.connected():
            return p.info() or "Gespeichert."
        return p.test()

    def disconnect(self, pid):
        p = self.providers.get(pid)
        if p:
            self.conf.pop(pid, None)
            p.pending = None
            self.save()
            self.invalidate(pid)

    def action(self, pid, what):
        p = self.providers.get(pid)
        if not p:
            raise SmartError("Unbekannte Anbindung.")
        r = p.discover() if what == "suchen" else p.pair() if what == "koppeln" else p.test()
        self.invalidate(pid)
        return r if isinstance(r, dict) else {"text": r}
