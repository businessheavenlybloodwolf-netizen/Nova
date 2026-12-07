"""Baut Nova.exe mit PyInstaller. Wird von build_exe.bat und von GitHub Actions benutzt."""
import os
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).parent
os.chdir(ROOT)
for name, default in (("version.txt", "dev"), ("update_repo.txt", "")):
    if not Path(name).exists():
        Path(name).write_text(default, encoding="utf-8")

sep = os.pathsep
PyInstaller.__main__.run([
    "--noconfirm", "--clean", "--onefile", "--noconsole",
    "--name", "Nova", "--icon", "nova.ico",
    "--add-data", f"static{sep}static",
    "--add-data", f"version.txt{sep}.",
    "--add-data", f"update_repo.txt{sep}.",
    "--add-data", f"personality_default.txt{sep}.",
    "--add-data", f"personality_kumpel.txt{sep}.",
    "--add-data", f"google_apps_script.gs{sep}.",
    "--add-data", f"nova.ico{sep}.",
    "--add-data", f"mobile{sep}mobile",                 # Handy-App (auch direkt vom PC abrufbar)
    "--add-data", f"tablet/web{sep}tablet/web",         # Tablet-Version (Nova-Terminal + Train-Sim-World-Fahrpult)
    "--collect-submodules", "uvicorn",
    "--collect-submodules", "websockets",
    "--collect-submodules", "openai",
    "--collect-all", "edge_tts",
    "--collect-all", "certifi",
    "--hidden-import", "anthropic",
    "--hidden-import", "tkinter",
    "--hidden-import", "pyautogui",
    "--hidden-import", "pyperclip",
    "--hidden-import", "pygetwindow",
    # eigenes Programmfenster (WebView2 über pythonnet)
    "--collect-all", "webview",
    "--collect-all", "pythonnet",
    "--collect-all", "clr_loader",
    "--hidden-import", "clr",
    # eigene Spracherkennung (Whisper)
    "--collect-all", "faster_whisper",
    "--collect-all", "ctranslate2",
    "--collect-binaries", "onnxruntime",
    "--collect-submodules", "onnxruntime.capi",
    "--collect-all", "av",
    "--collect-all", "tokenizers",
    "--collect-submodules", "huggingface_hub",
    # PC-Steuerung (Lautstärke über Windows-Audio, Papierkorb)
    "--collect-all", "pycaw",
    "--collect-submodules", "comtypes",
    "--hidden-import", "send2trash",
    "--hidden-import", "pc_control",
    "--hidden-import", "web_tools",
    "--hidden-import", "speech",
    "--hidden-import", "overlay",
    "--hidden-import", "audio_clean",
    "--hidden-import", "remote",
    "--hidden-import", "relay",
    "--hidden-import", "google_api",
    "--hidden-import", "voice_out",
    "--hidden-import", "media_ctl",
    "--hidden-import", "adb_ctl",
    "--hidden-import", "smarthome",
    "--hidden-import", "smarthome_test",
    "--collect-all", "uiautomation",                  # Videos/Musik im Browser per Bedienungshilfe anklicken
    "--collect-all", "winrt",                         # "Was läuft gerade" (Windows-Medienwiedergabe)
    "--collect-all", "sounddevice",                   # Stimme direkt abspielen (bringt PortAudio mit)
    "--hidden-import", "tsw",
    "--hidden-import", "ets2",
    "--collect-submodules", "cryptography",
    "--exclude-module", "torch",
    "--exclude-module", "matplotlib",
    "server.py",
])
print("\nFertig: dist/Nova.exe  (Version", Path("version.txt").read_text(encoding="utf-8-sig").strip() + ")")
