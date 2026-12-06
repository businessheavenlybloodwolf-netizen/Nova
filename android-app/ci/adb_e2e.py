"""Emulator-Test: ADB-Rechte übertragen (wie Nova ⚙ → Handy per ADB), Benachrichtigungen lesen, ADB-Werkzeug."""
import os, subprocess, sys, time
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", ".."))
import adb_ctl  # noqa: E402

adb_ctl.setup("/tmp/nova_adb")


def cmd(action, args="{}"):
    out = subprocess.run([sys.executable, os.path.join(HERE, "call_e2e.py"), "cmd", action, args],
                         capture_output=True, text=True, timeout=120)
    print(f"[{action}] {out.stdout.strip()} {out.stderr.strip()[-300:]}")
    return out.stdout


print("Status vorher:", adb_ctl.status())
ok, text = adb_ctl.grant_rights()
print("Rechte:", ok, "\n" + text)
st = adb_ctl.status()
print("Status nachher:", st)
print("ADBRECHTE:", "OK" if st.get("rights") else "FEHLT")
time.sleep(4)
cmd("rechte")
adb_ctl.shell("cmd notification post -S messaging --conversation Familie --message 'Mama:Kommst du heute zum Essen?' "
              "nova_test 'Neue Nachricht'")
time.sleep(4)
out = cmd("benachrichtigungen", '{"wert":"alle"}')
print("BENACHRICHTIGUNG:", "OK" if "Essen" in out else "FEHLT")
print("akku:", adb_ctl.tool("akku"))
print("helligkeit:", adb_ctl.tool("helligkeit", wert="40"))
print("wlan aus:", adb_ctl.tool("wlan", wert="aus"))
print("wlan an:", adb_ctl.tool("wlan", wert="an"))
print("app_starten:", adb_ctl.tool("app_starten", ziel="Nova"))
shot = adb_ctl.tool("screenshot")
print("screenshot:", "OK" if isinstance(shot, list) else shot)
cmd("adb_wlan", '{"wert":"an"}')
print("adb_wifi_enabled =", adb_ctl.shell("settings get global adb_wifi_enabled")[1])
# Selbstheilung: Bedienhilfe ausschalten -> App schaltet sie mit ADB-Rechten beim nächsten Start wieder an
adb_ctl.shell("settings put secure enabled_accessibility_services ''")
adb_ctl.shell("am start -n de.nova.assistent/.MainActivity")
time.sleep(12)
print("HEILUNG:", adb_ctl.shell("settings get secure enabled_accessibility_services")[1])
# Freie Hand: Symbol auf dem Startbildschirm verschieben
time.sleep(3)
cmd("taste", '{"wert":"home"}')
time.sleep(2)
cmd("bildschirm", '{"wert":"positionen"}')
import threading  # noqa: E402
def mid_shot():
    time.sleep(6)
    rc, png = adb_ctl.run(["exec-out", "screencap", "-p"], binary=True)
    print("MITTENDRINB64:" + __import__("base64").b64encode(png).decode())
threading.Thread(target=mid_shot).start()
adb_ctl.shell("logcat -c")
cmd("ziehen", '{"ziel":"Chrome","wert":"50%,35%"}')
time.sleep(2)
print("LOG:", adb_ctl.shell("logcat -d -s NovaAccess:* Launcher:* | tail -20")[1])
rc, png = adb_ctl.run(["exec-out", "screencap", "-p"], binary=True)
print("NACHZIEHENB64:" + __import__("base64").b64encode(png).decode())
cmd("taste", '{"wert":"home"}')
time.sleep(2)
cmd("aktion", '{"ziel":"Chrome"}')
# zum Vergleich per ADB: Kamera-Symbol ziehen
print("adb ziehen:", adb_ctl.shell("input draganddrop 276 482 160 300 1500"))
time.sleep(2)
rc, png = adb_ctl.run(["exec-out", "screencap", "-p"], binary=True)
print("ADBZIEHENB64:" + __import__("base64").b64encode(png).decode())
cmd("wischen", '{"wert":"oben"}')
time.sleep(2)
cmd("taste", '{"wert":"home"}')
cmd("tippen", '{"ziel":"50%,50%"}')
rc, png = adb_ctl.run(["exec-out", "screencap", "-p"], binary=True)
open("ziehen.png", "wb").write(png)
import base64  # noqa: E402
print("ZIEHENB64:" + base64.b64encode(png).decode())
