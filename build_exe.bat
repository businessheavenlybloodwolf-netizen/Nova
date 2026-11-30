@echo off
chcp 65001 >nul
title Nova.exe bauen
cd /d "%~dp0"
echo.
echo  ==========================================
echo    NOVA  -  baue Nova.exe  (dauert 2-5 Min)
echo  ==========================================
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo  [FEHLER] Python wurde nicht gefunden.
  echo  Installiere Python 3.12 von https://www.python.org/downloads/
  echo  und setze beim Installieren den Haken bei "Add python.exe to PATH".
  echo  Oder lass GitHub die exe bauen - siehe ANLEITUNG.txt.
  pause & exit /b 1
)
if not exist .buildenv (
  echo  [1/3] Erstelle Build-Umgebung...
  python -m venv .buildenv || (pause & exit /b 1)
)
echo  [2/3] Installiere Pakete...
.buildenv\Scripts\python -m pip install --upgrade pip >nul
.buildenv\Scripts\pip install -r requirements.txt "pyinstaller>=6.10" || (pause & exit /b 1)
echo  [3/3] Baue Nova.exe...
.buildenv\Scripts\python build.py || (pause & exit /b 1)
copy /y dist\Nova.exe Nova.exe >nul
echo.
echo  FERTIG!  Nova.exe liegt jetzt in diesem Ordner.
echo.
pause
