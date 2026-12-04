"""Ende-zu-Ende-Test für Anrufe im Android-Emulator (läuft auf GitHub):
  prefs <datei>   -> neue Kopplung erzeugen, Einstellungsdatei für die App schreiben
  send            -> verschlüsselten Anruf über ntfy.sh schicken (wie Nova am PC)
  wait            -> auf die Antwort des Handys warten (angenommen/abgelehnt)
"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import relay  # noqa: E402

STATE = "/tmp/nova_call_test.json"
URL = "https://ntfy.sh"


def main():
    cmd = sys.argv[1]
    if cmd == "prefs":
        p = relay.new_pairing()
        json.dump(p, open(STATE, "w"))
        xml = ('<?xml version="1.0" encoding="utf-8" standalone="yes" ?>\n<map>\n'
               '    <boolean name="enabled" value="true" />\n'
               f'    <string name="server">{URL}</string>\n    <string name="rid">{p["id"]}</string>\n'
               f'    <string name="key">{p["key"]}</string>\n    <int name="ring" value="40" />\n</map>\n')
        open(sys.argv[2], "w").write(xml)
        print("Kopplung:", p["id"])
        return
    p = json.load(open(STATE))
    t_pc, t_ph = relay.topics(p["id"])
    box = relay.Box(p["key"])
    import httpx
    if cmd == "send":
        msg = box.seal({"t": "call", "id": "testanruf1", "text": "Das ist ein Testanruf von Nova.", "reason": "Test",
                        "name": "Nova", "ts": int(time.time() * 1000), "from": "pc"}, t_ph)
        r = httpx.post(f"{URL}/{t_ph}", content=msg.encode(), timeout=20)
        print("Anruf gesendet:", r.status_code)
    elif cmd == "cmd":                                       # Handy-Befehl wie von Nova am PC
        action, args = sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        rid = "befehl" + str(int(time.time()))
        msg = box.seal({"t": "phone_cmd", "id": rid, "action": action, "args": args, "ts": int(time.time() * 1000), "from": "pc"}, t_ph)
        since = str(int(time.time()) - 2)
        httpx.post(f"{URL}/{t_ph}", content=msg.encode(), timeout=20)
        async def run():
            async with httpx.AsyncClient(timeout=httpx.Timeout(10, read=40)) as c:
                async with c.stream("GET", f"{URL}/{t_pc}/json", params={"since": since}) as r:
                    async for line in r.aiter_lines():
                        ev = json.loads(line)
                        if ev.get("event") != "message":
                            continue
                        obj = box.open(ev["message"], t_pc)
                        if obj.get("rid") == rid:
                            print(f"HANDY-BEFEHL {action}:", obj.get("ok"), obj.get("text"))
                            return
        try:
            asyncio.run(asyncio.wait_for(run(), 35))
        except Exception as e:
            print(f"HANDY-BEFEHL {action}: keine Antwort", repr(e))
    elif cmd == "wait":
        async def run():
            async with httpx.AsyncClient(timeout=httpx.Timeout(10, read=60)) as c:
                async with c.stream("GET", f"{URL}/{t_pc}/json", params={"since": "5m"}) as r:
                    async for line in r.aiter_lines():
                        ev = json.loads(line)
                        if ev.get("event") != "message":
                            continue
                        obj = box.open(ev["message"], t_pc)
                        print("ANTWORT VOM HANDY:", json.dumps(obj, ensure_ascii=False))
                        return
        try:
            asyncio.run(asyncio.wait_for(run(), 50))
        except Exception as e:
            print("Keine Antwort vom Handy:", repr(e))


if __name__ == "__main__":
    main()
