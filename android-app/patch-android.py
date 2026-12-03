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
g.write_text(s)
# Eigener Baustein: App-Update herunterladen und installieren
java = here / "android/app/src/main/java/de/nova/assistent"
(java / "NovaUpdaterPlugin.java").write_text((here / "native/NovaUpdaterPlugin.java").read_text())
ma = java / "MainActivity.java"
m = ma.read_text()
if "NovaUpdaterPlugin" not in m:
    m = m.replace("super.onCreate(savedInstanceState);", "registerPlugin(NovaUpdaterPlugin.class);\n        super.onCreate(savedInstanceState);", 1)
    assert "registerPlugin(NovaUpdaterPlugin.class)" in m, "MainActivity unerwartet"
    ma.write_text(m)
man = here / "android/app/src/main/AndroidManifest.xml"
x = man.read_text()
if "REQUEST_INSTALL_PACKAGES" not in x:
    x = x.replace('<uses-permission android:name="android.permission.INTERNET" />',
                  '<uses-permission android:name="android.permission.INTERNET" />\n    <uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES" />', 1)
    assert "REQUEST_INSTALL_PACKAGES" in x, "Manifest unerwartet"
    man.write_text(x)
print("Android angepasst:", version, code)
