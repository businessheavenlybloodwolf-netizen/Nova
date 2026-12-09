"""Nach 'cap add android': App-Symbol, Name und Versionsnummer setzen."""
import re, sys
from pathlib import Path
from PIL import Image
here = Path(__file__).parent
res = here / "android/app/src/main/res"
icon = Image.open(here.parent / "mobile/icon-512.png").convert("RGBA")
sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
for dens, px in sizes.items():
    d = res / f"mipmap-{dens}"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("ic_launcher.png", "ic_launcher_round.png"):
        icon.resize((px, px), Image.LANCZOS).save(d / name)
    # Vordergrund für adaptive Symbole: Symbol mit Rand (108dp-Raster, sichtbarer Kreis ~66dp)
    fg = Image.new("RGBA", (px * 108 // 48, px * 108 // 48), (0, 0, 0, 0))
    inner = int(fg.width * 0.62)
    fg.paste(icon.resize((inner, inner), Image.LANCZOS), ((fg.width - inner) // 2,) * 2)
    fg.save(d / "ic_launcher_foreground.png")
bgxml = res / "values/ic_launcher_background.xml"
bgxml.write_text('<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_background">#02030A</color>\n</resources>\n')
version = (sys.argv[1] if len(sys.argv) > 1 else "v1.0.0").lstrip("v")
nums = [int(x) for x in re.findall(r"\d+", version)[:3]] + [0, 0, 0]
code = nums[0] * 10000 + nums[1] * 100 + nums[2]
g = here / "android/app/build.gradle"
s = g.read_text()
s = re.sub(r"versionCode \d+", f"versionCode {max(code, 1)}", s)
s = re.sub(r'versionName "[^"]*"', f'versionName "{version}"', s)
# Verbindung zur Nova-Uhr-App (Wear OS Datenschicht)
if "play-services-wearable" not in s:
    s = s.replace("dependencies {", "dependencies {\n    implementation 'com.google.android.gms:play-services-wearable:19.0.0'", 1)
    assert "play-services-wearable" in s, "build.gradle unerwartet"
# Uhr-App zum ersten Mal installieren (ADB über WLAN, direkt vom Handy): libadb + TLS 1.3 + Zertifikat
if "libadb-android" not in s:
    s = s.replace("dependencies {", "dependencies {\n"
                  "    implementation 'com.github.MuntashirAkon:libadb-android:3.1.1'\n"
                  "    implementation 'org.conscrypt:conscrypt-android:2.5.3'\n"
                  "    implementation 'org.bouncycastle:bcpkix-jdk18on:1.78.1'", 1)
if "OSGI-INF/MANIFEST.MF" not in s:                    # Bouncy Castle bringt doppelte Metadaten mit
    s = s.replace("android {", "android {\n    packagingOptions {\n        resources {\n"
                  "            excludes += ['META-INF/versions/9/OSGI-INF/MANIFEST.MF']\n        }\n    }", 1)
g.write_text(s)
root = here / "android/build.gradle"                    # libadb kommt von JitPack
r = root.read_text()
if "jitpack.io" not in r:
    r2 = re.sub(r"(allprojects\s*\{\s*repositories\s*\{)", r"\1\n        maven { url 'https://jitpack.io' }", r, count=1)
    if r2 == r:
        sg = here / "android/settings.gradle"           # neuere Vorlagen: Repositories in settings.gradle
        t = sg.read_text()
        t2 = re.sub(r"(dependencyResolutionManagement\s*\{[^}]*?repositories\s*\{)", r"\1\n        maven { url 'https://jitpack.io' }", t, count=1)
        assert t2 != t, "keine Stelle für JitPack gefunden"
        sg.write_text(t2)
    else:
        root.write_text(r2)
# Eigener Baustein: App-Update herunterladen und installieren
java = here / "android/app/src/main/java/de/nova/assistent"
# Eigene Bausteine: App-Update, Anrufe von Nova (Hintergrunddienst), angepasste Hauptansicht
for f in (here / "native").glob("*.java"):
    (java / f.name).write_text(f.read_text())
raw = res / "raw"
raw.mkdir(exist_ok=True)
for f in (here / "native/res").glob("*.mp3"):            # z. B. der Nova-Klingelton
    (raw / f.name).write_bytes(f.read_bytes())
for sub in ("xml", "values"):                            # Bedienhilfe: Beschreibung + Einstellungen
    (res / sub).mkdir(exist_ok=True)
    for f in (here / "native/res" / sub).glob("*.xml"):
        (res / sub / f.name).write_bytes(f.read_bytes())
man = here / "android/app/src/main/AndroidManifest.xml"
x = man.read_text()
if "NovaCallService" not in x:
    perms = "\n".join(f'    <uses-permission android:name="android.permission.{p}" />' for p in (
        "REQUEST_INSTALL_PACKAGES", "FOREGROUND_SERVICE", "FOREGROUND_SERVICE_SPECIAL_USE", "POST_NOTIFICATIONS",
        "USE_FULL_SCREEN_INTENT", "RECEIVE_BOOT_COMPLETED", "WAKE_LOCK", "REQUEST_IGNORE_BATTERY_OPTIMIZATIONS", "VIBRATE",
        "READ_CONTACTS", "CALL_PHONE", "ACCESS_NOTIFICATION_POLICY"))
    perms += '\n    <uses-permission android:name="com.android.alarm.permission.SET_ALARM" />'
    # nur per ADB vergebbar (pm grant): Bedienhilfe/Benachrichtigungszugriff selbst halten, WLAN-Debugging nach Neustart
    perms += '\n    <uses-permission android:name="android.permission.WRITE_SECURE_SETTINGS" tools:ignore="ProtectedPermissions" />'
    # Welche Apps sich öffnen lassen (Android 11+ zeigt sonst nur wenige)
    perms += """
    <queries>
        <intent><action android:name="android.intent.action.MAIN" /><category android:name="android.intent.category.LAUNCHER" /></intent>
        <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="geo" /></intent>
        <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="google.navigation" /></intent>
        <intent><action android:name="android.intent.action.DIAL" /></intent>
        <intent><action android:name="android.intent.action.SENDTO" /><data android:scheme="smsto" /></intent>
        <intent><action android:name="android.intent.action.SET_ALARM" /></intent>
        <intent><action android:name="android.media.action.MEDIA_PLAY_FROM_SEARCH" /></intent>
        <intent><action android:name="android.intent.action.SEARCH" /></intent>
        <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="spotify" /></intent>
        <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="https" /></intent>
    </queries>"""
    x = x.replace('<uses-permission android:name="android.permission.INTERNET" />',
                  '<uses-permission android:name="android.permission.INTERNET" />\n' + perms, 1)
    comps = """
        <service android:name=".NovaCallService" android:exported="false" android:foregroundServiceType="specialUse">
            <property android:name="android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE" android:value="Eingehende Anrufe des persönlichen Assistenten Nova" />
        </service>
        <service android:name=".NovaAccessService" android:exported="true" android:label="Nova"
            android:permission="android.permission.BIND_ACCESSIBILITY_SERVICE">
            <intent-filter><action android:name="android.accessibilityservice.AccessibilityService" /></intent-filter>
            <meta-data android:name="android.accessibilityservice" android:resource="@xml/nova_access" />
        </service>
        <service android:name=".NovaNotifyService" android:exported="true" android:label="Nova"
            android:permission="android.permission.BIND_NOTIFICATION_LISTENER_SERVICE">
            <intent-filter><action android:name="android.service.notification.NotificationListenerService" /></intent-filter>
        </service>
        <service android:name=".NovaWearService" android:exported="true">
            <intent-filter>
                <action android:name="com.google.android.gms.wearable.MESSAGE_RECEIVED" />
                <data android:scheme="wear" android:host="*" android:pathPrefix="/nova" />
            </intent-filter>
        </service>
        <receiver android:name=".NovaCallReceiver" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.BOOT_COMPLETED" />
                <action android:name="android.intent.action.MY_PACKAGE_REPLACED" />
            </intent-filter>
        </receiver>
    </application>"""
    x = x.replace("    </application>", comps, 1)
    # Standard-Assistent: Taste lang drücken / Headset-Sprachtaste öffnet Nova als durchsichtiges Overlay
    assist = """
        <activity android:name=".AssistActivity" android:exported="true" android:theme="@style/NovaAssistTheme"
            android:launchMode="singleTask" android:taskAffinity="de.nova.assistent.assist" android:excludeFromRecents="true"
            android:windowSoftInputMode="adjustResize"
            android:configChanges="orientation|keyboardHidden|keyboard|screenSize|locale|smallestScreenSize|screenLayout|uiMode|navigation">
            <intent-filter>
                <action android:name="android.intent.action.ASSIST" />
                <category android:name="android.intent.category.DEFAULT" />
            </intent-filter>
            <intent-filter>
                <action android:name="android.intent.action.VOICE_COMMAND" />
                <category android:name="android.intent.category.DEFAULT" />
            </intent-filter>
            <meta-data android:name="com.android.systemui.action_assist_icon" android:resource="@mipmap/ic_launcher" />
        </activity>
    </application>"""
    x = x.replace("    </application>", assist, 1)
    if "xmlns:tools" not in x:
        x = x.replace("<manifest ", '<manifest xmlns:tools="http://schemas.android.com/tools" ', 1)
    assert "NovaCallService" in x and "POST_NOTIFICATIONS" in x, "Manifest unerwartet"
    man.write_text(x)
print("Android angepasst:", version, code)
