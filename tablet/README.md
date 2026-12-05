# Nova-Tablet

Macht aus einem (alten) Android-Tablet ein reines Nova-Terminal. Das Gehirn bleibt Nova am PC,
das Tablet ist Bildschirm, Mikrofon und Lautsprecher.

1. Tablet: Einstellungen → Über das Tablet → 7× auf „Build-Nummer“ tippen →
   Entwickleroptionen → „USB-Debugging“ an. Per USB an den PC, Abfrage am Tablet erlauben.
2. Am PC in diesem Ordner:

| Befehl | Was passiert |
|---|---|
| `python nova_tablet.py pruefen` | nur lesen: Modell, Android-Version, RAM, Apps → Bericht |
| `python nova_tablet.py abspecken` | zeigt, was abgeschaltet würde (ändert nichts) |
| `python nova_tablet.py abspecken --ja` | schaltet Ballast-Apps ab, Animationen kürzer |
| `python nova_tablet.py zurueck` | schaltet alles wieder ein |
| `python nova_tablet.py installieren` | neueste Nova.apk von GitHub installieren und starten |

Abschalten löscht nichts (`pm disable-user`). System, Tastatur, WebView sowie Google-Spracherkennung
und -Sprachausgabe sind geschützt, weil Nova sie braucht. Fehlt `adb`, lädt das Skript es von Google.

Welche Nova-Fassung passt, sagt `pruefen`: Android 7+ → normale App; Android 5/6 → leichte Tablet-App;
Android 4.x → sehr schlanke Oberfläche oder neues System (Custom-ROM, abhängig vom Modell).

## Tablet-Version von Nova (mit Train-Sim-World-Fahrpult)

Eine eigene Oberfläche nur fürs Tablet (`tablet/web/`), getrennt von Handy-App und Desktop:

- **NOVA**: mit Nova reden (Text oder Mikrofon, falls der Browser es kann). Nova antwortet mit Stimme vom PC.
  Das Gespräch ist eigenständig, Handy und PC sind nicht betroffen.
- **FAHRPULT**: Live-Daten aus Train Sim World: Geschwindigkeit, erlaubte und nächste Begrenzung,
  Fahrschalter, Bremse, Richtung, Signal, Steigung, Uhrzeit. Bei zu hoher Geschwindigkeit blinkt es rot und piept.
- Fährt ein Zug, schaltet das Tablet automatisch aufs Fahrpult, danach zurück zu Nova.
  Fragt man Nova während der Fahrt („Wie schnell darf ich hier?“), kennt Nova die Live-Daten.

Einrichten: Nova am PC starten, Tablet per USB, dann `python nova_tablet.py einrichten`.
Train Sim World muss mit der Startoption `-HTTPAPI` laufen (Steam → Eigenschaften → Startoptionen).

Liefert ein Zug andere Datenpfade, zeigt `http://<PC>:8770/phone/tablet/tsw/scan` (mit Kopplungsschlüssel)
was das Spiel anbietet. Eigene Pfade gehen in `%APPDATA%\Nova\tsw_paths.json`, z. B.
`{"speed": ["CurrentDrivableActor.Function.HUD_GetSpeed", "ms"]}`.
