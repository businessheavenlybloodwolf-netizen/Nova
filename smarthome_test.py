"""Selbsttest für smarthome.py: jede Anbindung gegen eine nachgebaute Geräte-Schnittstelle (kein echtes Netz)."""
import hashlib
import json
import re
import tempfile
from urllib.parse import parse_qs

import httpx

import smarthome as sh


class Fake:
    def __init__(self):
        self.calls = []
        self.hue_on = {"1": False, "2": True}
        self.hc_power = "Standby"
        self.hc_started = None
        self.fritz_sid = "abcdef0123456789"

    def __call__(self, req: httpx.Request):
        host, path = req.url.host, req.url.path
        body = req.content.decode() if req.content else ""
        self.calls.append((req.method, host, path, str(req.url.query, "utf-8") if isinstance(req.url.query, bytes) else str(req.url.query), body))
        j = lambda data, code=200: httpx.Response(code, json=data)
        # ---------- Home Assistant ----------
        if host == "ha.local":
            if req.headers.get("authorization") != "Bearer TOK":
                return httpx.Response(401)
            if path == "/api/":
                return j({"message": "API running."})
            if path == "/api/template":
                return httpx.Response(200, text=json.dumps({"light.stehlampe": "Wohnzimmer", "light.decke_wz": "Wohnzimmer",
                                                            "climate.bad": "Bad", "light.kueche": "Küche"}))
            if path == "/api/states":
                return j([
                    {"entity_id": "light.stehlampe", "state": "on", "attributes": {"friendly_name": "Stehlampe", "brightness": 128}},
                    {"entity_id": "light.decke_wz", "state": "off", "attributes": {"friendly_name": "Deckenlicht Wohnzimmer"}},
                    {"entity_id": "light.kueche", "state": "off", "attributes": {"friendly_name": "Küchenlicht"}},
                    {"entity_id": "climate.bad", "state": "heat", "attributes": {"friendly_name": "Heizung Bad", "current_temperature": 20.5, "temperature": 21}},
                    {"entity_id": "lock.haustuer", "state": "locked", "attributes": {"friendly_name": "Haustür"}},
                    {"entity_id": "cover.garage", "state": "closed", "attributes": {"friendly_name": "Garagentor", "device_class": "garage"}},
                    {"entity_id": "scene.filmabend", "state": "scening", "attributes": {"friendly_name": "Filmabend"}},
                    {"entity_id": "sensor.cpu", "state": "3", "attributes": {"friendly_name": "CPU"}},
                    {"entity_id": "sensor.temp_wz", "state": "21.3", "attributes": {"friendly_name": "Temperatur Wohnzimmer", "device_class": "temperature", "unit_of_measurement": "°C"}},
                ])
            if path.startswith("/api/services/"):
                return j([])
            if path == "/api/conversation/process":
                return j({"response": {"speech": {"plain": {"speech": "Licht im Flur ist an."}}}})
        # ---------- Hue ----------
        if host == "hue.local":
            if path == "/api" and req.method == "POST":
                return j([{"success": {"username": "HUEUSER"}}])
            if path == "/api/HUEUSER/lights":
                return j({k: {"name": "Sofa" if k == "1" else "Esstisch", "type": "Extended color light",
                              "state": {"on": v, "bri": 200, "reachable": True, "xy": [0.3, 0.3], "ct": 300}} for k, v in self.hue_on.items()})
            if path == "/api/HUEUSER/groups":
                return j({"5": {"name": "Wohnzimmer", "type": "Room", "lights": ["1", "2"]}})
            if path == "/api/HUEUSER/scenes":
                return j({"abc": {"name": "Entspannen", "type": "GroupScene", "group": "5"}})
            if req.method == "PUT":
                m = re.match(r"/api/HUEUSER/lights/(\d+)/state", path)
                if m and "on" in json.loads(body):
                    self.hue_on[m.group(1)] = json.loads(body)["on"]
                return j([{"success": {}}])
        # ---------- Home Connect ----------
        if host == "api.home-connect.com":
            if path == "/security/oauth/token":
                f = parse_qs(body)
                if f.get("grant_type") == ["refresh_token"]:
                    return j({"access_token": "HCAT", "refresh_token": "HCRT2", "expires_in": 86400})
                return j({"error": "authorization_pending"}, 400)
            if path == "/security/oauth/device_authorization":
                return j({"device_code": "DC", "user_code": "ABCD-1234", "verification_uri": "https://x", "verification_uri_complete": "https://x?c=1", "interval": 5, "expires_in": 300})
            if req.headers.get("authorization") != "Bearer HCAT":
                return j({"error": {"key": "invalid_token"}}, 401)
            if path == "/api/homeappliances":
                return j({"data": {"homeappliances": [
                    {"haId": "SIEMENS-TI9-1", "name": "Kaffeevollautomat", "type": "CoffeeMaker", "brand": "Siemens", "vib": "TI9", "connected": True},
                    {"haId": "BOSCH-HBG-1", "name": "Backofen", "type": "Oven", "brand": "Bosch", "vib": "HBG", "connected": True}]}})
            if path.endswith("/programs/available"):
                return j({"data": {"programs": [
                    {"key": "ConsumerProducts.CoffeeMaker.Program.Beverage.Espresso", "name": "Espresso"},
                    {"key": "ConsumerProducts.CoffeeMaker.Program.Beverage.EspressoMacchiato", "name": "Espresso Macchiato"},
                    {"key": "ConsumerProducts.CoffeeMaker.Program.Beverage.Coffee", "name": "Caffè Crema"},
                    {"key": "ConsumerProducts.CoffeeMaker.Program.Beverage.Cappuccino", "name": "Cappuccino"},
                    {"key": "ConsumerProducts.CoffeeMaker.Program.Beverage.LatteMacchiato", "name": "Latte Macchiato"}]}})
            if path.endswith("/settings/BSH.Common.Setting.PowerState"):
                self.hc_power = json.loads(body)["data"]["value"].rsplit(".", 1)[-1]
                return httpx.Response(204)
            if path.endswith("/status"):
                return j({"data": {"status": [
                    {"key": "BSH.Common.Status.OperationState", "value": "BSH.Common.EnumType.OperationState." + ("Ready" if self.hc_power == "On" else "Inactive")},
                    {"key": "BSH.Common.Status.RemoteControlStartAllowed", "value": True},
                    {"key": "BSH.Common.Setting.PowerState", "value": "BSH.Common.EnumType.PowerState." + self.hc_power}]}})
            if path.endswith("/programs/active") and req.method == "PUT":
                if self.hc_power != "On":
                    return j({"error": {"key": "SDK.Error.WrongOperationState", "description": "wrong state"}}, 409)
                self.hc_started = json.loads(body)["data"]
                return httpx.Response(204)
        # ---------- Shelly ----------
        if host in ("10.0.0.5", "10.0.0.6"):
            if host == "10.0.0.5":
                if path == "/shelly":
                    return j({"gen": 2, "model": "SNPL-00112EU"})
                if path == "/rpc/Shelly.GetStatus":
                    return j({"switch:0": {"output": False, "apower": 0.0}})
                if path == "/rpc/Shelly.GetConfig":
                    return j({"sys": {"device": {"name": "Kaffeeecke"}}, "switch:0": {"name": "Wasserkocher"}})
                if path == "/rpc/Switch.Set":
                    return j({"was_on": False})
            else:
                if path == "/shelly":
                    return j({"type": "SHSW-25", "mac": "x"})
                if path == "/status":
                    return j({"rollers": [{"current_pos": 30}]})
                if path == "/settings":
                    return j({"name": "Rollo Schlafzimmer", "mode": "roller", "rollers": [{}]})
                if path == "/roller/0":
                    return j({"state": "open"})
        # ---------- FRITZ!Box ----------
        if host == "fritz.box":
            if path == "/login_sid.lua":
                q = parse_qs(str(req.url.query, "utf-8") if isinstance(req.url.query, bytes) else str(req.url.query))
                if "response" in q:
                    ok = q["response"][0] == sh.fritz_response("2$10$5A1711$2000$5A1722", "geheim") and q["username"] == ["nova"]
                    sid = self.fritz_sid if ok else "0000000000000000"
                    return httpx.Response(200, text=f"<SessionInfo><SID>{sid}</SID></SessionInfo>")
                return httpx.Response(200, text="<SessionInfo><SID>0000000000000000</SID><Challenge>2$10$5A1711$2000$5A1722</Challenge><BlockTime>0</BlockTime></SessionInfo>")
            if path == "/webservices/homeautoswitch.lua":
                q = parse_qs(str(req.url.query, "utf-8") if isinstance(req.url.query, bytes) else str(req.url.query))
                if q.get("sid") != [self.fritz_sid]:
                    return httpx.Response(403)
                if q["switchcmd"] == ["getdevicelistinfos"]:
                    return httpx.Response(200, text="""<devicelist version="1">
<device identifier="11630 0123456" functionbitmask="35712" productname="FRITZ!DECT 200"><present>1</present><name>Fernseher</name>
<switch><state>1</state></switch><powermeter><power>45230</power></powermeter><temperature><celsius>215</celsius></temperature></device>
<device identifier="09995 0123456" functionbitmask="320" productname="FRITZ!DECT 301"><present>1</present><name>Heizung Wohnzimmer</name>
<temperature><celsius>205</celsius></temperature><hkr><tist>41</tist><tsoll>42</tsoll><komfort>43</komfort></hkr></device>
</devicelist>""")
                return httpx.Response(200, text="1")
        # ---------- IKEA ----------
        if host == "ikea.local":
            if path == "/v1/devices":
                return j([{"id": "L1", "deviceType": "light", "isReachable": True, "room": {"name": "Flur"},
                           "attributes": {"customName": "Flurlampe", "isOn": False, "lightLevel": 40}},
                          {"id": "B1", "deviceType": "blinds", "isReachable": True, "room": {"name": "Büro"},
                           "attributes": {"customName": "Rollo Büro", "blindsCurrentLevel": 100}}])
            if path == "/v1/scenes":
                return j([{"id": "S1", "info": {"name": "Guten Morgen"}}])
            return j({})
        # ---------- Govee ----------
        if host == "openapi.api.govee.com":
            if path.endswith("/user/devices"):
                return j({"code": 200, "data": [{"sku": "H6008", "device": "AA:BB", "deviceName": "Lichtleiste", "type": "devices.types.light",
                                                 "capabilities": [{"instance": "powerSwitch"}, {"instance": "brightness"}]}]})
            return j({"code": 200, "payload": {"capabilities": [{"instance": "powerSwitch", "state": {"value": 0}}]}})
        # ---------- Tuya ----------
        if host == "openapi.tuyaeu.com":
            t, sign = req.headers.get("t"), req.headers.get("sign")
            tok = req.headers.get("access_token", "")
            want = TUYA._sign(req.method, path + (("?" + (str(req.url.query, "utf-8") if isinstance(req.url.query, bytes) else str(req.url.query))) if req.url.query else ""), body, tok, t)
            if sign != want:
                return j({"success": False, "code": 1004, "msg": "sign invalid"})
            if path == "/v1.0/token":
                return j({"success": True, "result": {"access_token": "TT", "expire_time": 7200}})
            if path == "/v1.0/iot-01/associated-users/devices":
                return j({"success": True, "result": {"devices": [{"id": "tuya1", "name": "Balkonlampe", "category": "dj", "online": True,
                                                                   "status": [{"code": "switch_led", "value": False}]}], "has_more": False}})
            if path.endswith("/specification"):
                return j({"success": True, "result": {"functions": [{"code": "bright_value_v2", "values": '{"min":10,"max":1000,"scale":0}'},
                                                                    {"code": "work_mode", "values": "{}"}]}})
            if path.endswith("/commands"):
                return j({"success": True, "result": True})
        return httpx.Response(404, json={"error": f"unbekannt {host}{path}"})


TUYA = None


def run():
    global TUYA
    fake = Fake()
    sh.TRANSPORT = httpx.MockTransport(fake)
    tmp = tempfile.mkdtemp()
    try:
        hub = sh.SmartHome(tmp, log=lambda *_: None)
        assert "Noch kein Smart Home" in hub.tool("geraete")
        hub.configure("homeassistant", {"url": "ha.local", "token": "TOK"})
        hub.configure("hue", {"ip": "hue.local"})
        r = hub.action("hue", "koppeln")["text"]
        assert "Gekoppelt" in r, r
        hub.conf["homeconnect"] = {"client_id": "CID", "refresh_token": "HCRT"}
        hub.configure("shelly", {"hosts": "10.0.0.5, 10.0.0.6"})
        hub.configure("fritz", {"url": "fritz.box", "user": "nova", "password": "geheim"})
        hub.conf["dirigera"] = {"ip": "ikea.local", "token": "IK"}
        hub.configure("govee", {"api_key": "GK"})
        TUYA = hub.providers["tuya"]
        hub.configure("tuya", {"access_id": "TID", "access_secret": "TSEC", "region": "eu"})
        devs, errors = hub.devices(refresh=True)
        assert not errors, errors
        names = {d["name"] for d in devs}
        for n in ("Stehlampe", "Sofa", "Kaffeevollautomat", "Wasserkocher", "Rollo Schlafzimmer", "Fernseher",
                  "Heizung Wohnzimmer", "Flurlampe", "Lichtleiste", "Balkonlampe", "Filmabend", "Entspannen", "Guten Morgen"):
            assert n in names, (n, names)
        assert "CPU" not in names
        # Namen finden
        r = hub.tool("an", geraet="Stehlampe")
        assert "Stehlampe ist an" in r, r
        r = hub.tool("aus", geraet="Licht Wohnzimmer")          # Raum + Typ -> alle Lichter im Wohnzimmer (HA + Hue)
        assert all(x in r for x in ("Stehlampe", "Deckenlicht Wohnzimmer", "Sofa", "Esstisch")), r
        assert fake.hue_on == {"1": False, "2": False}
        r = hub.tool("helligkeit", geraet="Sofa", wert="60")
        assert "60 %" in r and fake.hue_on["1"] is True, r
        r = hub.tool("farbe", geraet="Sofa", wert="rot")
        assert "rot" in r, r
        r = hub.tool("temperatur", geraet="Heizung Bad", wert="22,5")
        assert "22,5 °C" in r, r
        r = hub.tool("szene", wert="Entspannen")
        assert "Entspannen" in r, r
        r = hub.tool("szene", geraet="Filmabend")
        assert "aktiviert" in r, r
        r = hub.tool("befehl", wert="Mach das Licht im Flur an")
        assert "Flur" in r, r
        # Sicherheitsabfragen
        assert hub.confirm_question({"aktion": "entsperren", "geraet": "Haustür"})
        assert hub.confirm_question({"aktion": "auf", "geraet": "Garagentor"})
        assert hub.confirm_question({"aktion": "programm", "geraet": "Backofen", "wert": "Heißluft"})
        assert not hub.confirm_question({"aktion": "programm", "geraet": "Kaffeemaschine", "wert": "Espresso"})
        assert not hub.confirm_question({"aktion": "an", "geraet": "Stehlampe"})
        # Home Connect: Kaffeemaschine ist im Standby -> einschalten, warten, Espresso
        hc = hub.providers["homeconnect"]
        devs, _ = hub.devices()
        km = hub.resolve(devs, "Kaffeemaschine")
        assert km and km[0]["name"] == "Kaffeevollautomat", km
        progs = hc._programs("SIEMENS-TI9-1")
        assert hc.match_program(progs, "Espresso")["key"].endswith(".Espresso")
        assert hc.match_program(progs, "kaffee")["key"].endswith(".Coffee")
        assert hc.match_program(progs, "latte")["key"].endswith(".LatteMacchiato")
        assert hc.match_program(progs, "Capuccino")["key"].endswith(".Cappuccino")
        import time as _t
        sleep, _t.sleep = _t.sleep, (lambda s: None)
        try:
            r = hub.tool("programm", geraet="Kaffeemaschine", wert="Espresso", menge=40, staerke="stark")
        finally:
            _t.sleep = sleep
        assert "startet Espresso" in r and fake.hc_started["key"].endswith(".Espresso"), r
        assert {"key": "ConsumerProducts.CoffeeMaker.Option.FillQuantity", "value": 40, "unit": "ml"} in fake.hc_started["options"]
        r = hub.tool("status", geraet="Kaffeemaschine")
        assert "bereit" in r, r
        r = hc.pair()
        assert r["open"] and "ABCD-1234" in r["text"]
        hc.pending = None
        # Shelly
        r = hub.tool("an", geraet="Wasserkocher")
        assert "Wasserkocher ist an" in r, r
        assert any(c[2] == "/rpc/Switch.Set" and "on=true" in c[3] for c in fake.calls), fake.calls[-3:]
        r = hub.tool("position", geraet="Rollo Schlafzimmer", wert="50")
        assert "50 %" in r and any(c[2] == "/roller/0" and "roller_pos=50" in c[3] for c in fake.calls), r
        # FRITZ!
        r = hub.tool("aus", geraet="Fernseher")
        assert "Fernseher ist aus" in r, r
        assert any("setswitchoff" in c[3] for c in fake.calls)
        r = hub.tool("temperatur", geraet="Heizung Wohnzimmer", wert="wärmer")
        assert "22 °C" in r and any("sethkrtsoll" in c[3] and "param=44" in c[3] for c in fake.calls), r
        # IKEA
        r = hub.tool("an", geraet="Flurlampe")
        assert "Flurlampe ist an" in r, r
        r = hub.tool("auf", geraet="Rollo Büro")
        assert "100 % offen" in r and any(c[2] == "/v1/devices/B1" and json.loads(c[4]) == [{"attributes": {"blindsTargetLevel": 0}}] for c in fake.calls), r
        r = hub.tool("szene", wert="Guten Morgen")
        assert "Guten Morgen" in r, r
        # Govee + Tuya
        r = hub.tool("an", geraet="Lichtleiste")
        assert "an" in r and any(c[2].endswith("/device/control") for c in fake.calls), r
        r = hub.tool("helligkeit", geraet="Balkonlampe", wert="50")
        assert "50 %" in r, r
        cmd = [c for c in fake.calls if c[2].endswith("/commands")][-1][4]
        assert {"code": "bright_value_v2", "value": 505} in json.loads(cmd)["commands"], cmd
        # Werte
        assert sh.parse_rgb("#ff8800") == (255, 136, 0) and sh.parse_kelvin("warm") == 2700
        assert sh.parse_level("heller", 50) == 70 and sh.parse_temp("21,5") == 21.5
        r = hub.tool("an", geraet="Raumschiff")
        assert "finde kein Gerät" in r, r
        r = hub.tool("geraete", raum="Wohnzimmer")
        assert "Stehlampe" in r and "Küchenlicht" not in r, r
        assert "verbunden" in hub.tool("einrichtung")
        st = hub.status()
        assert all("fields" in p for p in st) and not any(f["value"] for p in st for f in p["fields"] if f["secret"])
        return f"8 Anbindungen, {len(devs)} Testgeräte, Kaffee/Licht/Heizung/Rollo/Szenen ok"
    finally:
        sh.TRANSPORT = None


if __name__ == "__main__":
    print(run())
