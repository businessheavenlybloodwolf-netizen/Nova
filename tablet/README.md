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
