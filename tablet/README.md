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
| `python nova_tablet.py installieren` | App „Nova Tablet“ (NovaTablet.apk) von GitHub installieren |

Abschalten löscht nichts (`pm disable-user`). System, Tastatur, WebView sowie Google-Spracherkennung
und -Sprachausgabe sind geschützt, weil Nova sie braucht. Fehlt `adb`, lädt das Skript es von Google.

**Android Go** (wenig RAM) wird erkannt. `abspecken` kennt die Go-Apps, und was Spracherkennung,
Sprachausgabe oder WebView liefert, liest das Werkzeug vom Tablet und lässt es immer an.

`pruefen` sagt, ob das Tablet passt: ab Android 5 läuft die App „Nova Tablet“, Android 4.x braucht ein
neueres System (Custom-ROM, abhängig vom Modell).

## Tablet-Version von Nova (mit Train-Sim-World-Zugdaten)

Eine eigene Oberfläche nur fürs Tablet (`tablet/web/`), getrennt von Handy-App und Desktop.

**Per USB-Kabel (Standard):** Nova öffnet dafür einen eigenen Zugang auf `127.0.0.1:8771` und reicht ihn
mit `adb reverse` übers Kabel ans Tablet durch. Nova hält die Kabelverbindung selbst: Abziehen, Anstecken
oder ein Neustart des Tablets sind kein Problem. Braucht Android 5 oder neuer auf dem Tablet.

**Zusätzlich per WLAN (wahlweise):** `python nova_tablet.py einrichten --wlan` (einmal per Kabel) öffnet
einen zweiten Tablet-Zugang auf Port 8772. Dort gibt es nur die Tablet-Seiten und nur mit dem
Kopplungsschlüssel, PC-Einstellungen und Handy-Zugang sind darüber nicht erreichbar.
- Tablet und PC müssen im selben lokalen Netz sein (Heim-WLAN, Hotspot von PC/Tablet/Handy, Reise-Router,
  LAN-Adapter), Internet ist nicht nötig. Zusätzliche Programme braucht es nicht. Stolperfallen: Windows stuft
  neue Netze oft als „Öffentlich“ ein (dann auf „Privat“ stellen oder Nova für öffentliche Netze erlauben);
  Gäste-, Hotel- und öffentliche WLANs trennen die Geräte oft voneinander.
- Die App nimmt zuerst das USB-Kabel, sonst das WLAN. Reißt die Verbindung ab, verbindet sie sich von selbst
  neu. Hat der PC inzwischen eine andere IP, findet die App ihn per Rundruf im WLAN (UDP, Port 8772). Nova
  antwortet darauf nur mit dem Port, nie mit dem Schlüssel.
- Zurück zu nur USB: `einrichten --nur-usb`. Ein neuer Schlüssel (alte Kopplungen ungültig) entsteht über
  `POST /tablet/enable {"new_token": true}`.
- Windows fragt beim ersten Mal evtl. nach der Firewall: für Nova „Zugriff zulassen“ (private Netzwerke).

- **NOVA**: mit Nova reden (Text oder Mikrofon, falls der Browser es kann). Nova antwortet mit Stimme vom PC.
  Das Gespräch ist eigenständig, Handy und PC sind nicht betroffen.
- Fährt ein Zug, schaltet das Tablet automatisch auf ZUG, danach zurück zu Nova.
  Fragt man Nova während der Fahrt („Wie schnell darf ich hier?“), kennt Nova die Live-Daten.

- **Ankunftszeit im FAHRPLAN**: Bei jedem Halt steht die Soll-Ankunft. Sie wird festgelegt, sobald der Halt
  auftaucht, und ändert sich danach nicht mehr. TSW liefert die Fahrplanzeiten über seine Schnittstelle nicht,
  deshalb schätzt Nova sie aus Entfernung und erlaubtem Tempo. Rot „+1“, „+2“ … erscheint erst, wenn diese Zeit
  überschritten ist und der Zug noch nicht am Bahnsteig steht. Bei passierten Halten steht, wie viel zu spät (rot)
  oder zu früh (grün) der Zug ankam.
- **Demo-Fahrt im FAHRPLAN**: Kommen keine Zugdaten (TSW aus, im Menü) oder ist kein PC verbunden, fährt im Fahrplan
  eine simulierte Fahrt auf der echten Strecke Leipzig Hbf – Wurzen – Oschatz – Riesa (wie ein RE, Kilometer und
  Tempo vereinfacht), mit Halten, Durchfahrten, Signalen und einer Langsamfahrstelle. Unten steht dann gelb „DEMO“.
  Sobald echte Daten kommen, zeigt der Fahrplan sofort wieder die echte Fahrt. Ohne PC zeigt die App diese Demo aus
  ihrer eigenen Kopie der Seite (dafür einmal die neue NovaTablet.apk installieren).
- **ZUG**: Zugdetails als Kacheln: Tempo, Traktion (Fahrschalter, Zugkraft), Bremse (Bremskraft), Druckluft,
  Signal, Strecke, Sifa/LZB/AFB, Antrieb (Strom bzw. Drehzahl), Richtung, Zug (Baureihe, Gewicht, Länge), Fahrt
  und Beifahrer-Punkte. Antippen öffnet Details, z. B. die nächsten Begrenzungen, Signale, Steigungen, Manometer
  oder die letzten Halte. Bei zu hoher Geschwindigkeit blinkt es rot (mit Beifahrer piept es zusätzlich am PC). Was ein Zug nicht liefert, steht als „–“ da. Gelenkt wird der Zug im Spiel oder per Sprachbefehl.
- **Sprachbefehle** (Mikrofon-Knopf, auch in ZUG): „Fahrschalter auf 50 Prozent“, „Gas auf siebzig“,
  „Bremse auf 30 Prozent“, „Bremse lösen“, „Notbremse“, „Richtung vorwärts/rückwärts/neutral“, „Fahrschalter weg“.
  Das geht sofort ohne KI. Alles andere beantwortet Nova wie gewohnt, mit den Live-Daten.
- **Beifahrer** (Knopf oben in ZUG, eigener Knopf in LKW): sagt rechtzeitig Geschwindigkeitswechsel an („In 450 Metern 60.
  Langsam bremsen.“), warnt bei zu hoher Geschwindigkeit und vergibt Punkte (Abzug für zu schnell und
  ruppiges Bremsen). An jedem Halt gibt es eine kurze Rückmeldung. „Neue Fahrt“ (in den Beifahrer-Details) setzt die
  Punkte zurück. Zug und Lkw werden getrennt an- und ausgeschaltet. **Ton nur am PC:** Ansagen und Warnton kommen aus
  den PC-Lautsprechern (direkt aus Nova bzw. über das Nova-Fenster), das Tablet blendet den Satz nur ein.

**Mit Nova am PC sprechen, das Tablet macht mit:** Ist das Tablet per USB verbunden, kannst du ganz normal
mit Nova am PC reden (PC-Mikrofon). Das Gespräch erscheint zusätzlich auf dem Tablet (als „PC: …“),
Zugbefehle wie „Bremse auf 30 Prozent“ werden im Spiel umgesetzt, und Nova kennt beim Antworten die
Live-Fahrdaten. Die Stimme bleibt am PC. Ohne angeschlossenes Tablet verhält sich Nova am PC wie immer.

**Alle Train-Sim-World-Teile:** Nova sucht die Datenschlüssel aller installierten Teile
(`Dokumente\My Games\TrainSimWorld*`, Steam und Epic) und nimmt den, den das laufende Spiel annimmt.
Für jeden Wert werden mehrere mögliche Datenpfade probiert. Teile, die die Schnittstelle nicht haben,
können keine Daten liefern; das Tablet zeigt dann, welche Teile gefunden wurden.

Einrichten: Nova am PC starten, Tablet per USB, dann `python nova_tablet.py einrichten`. Das installiert die
App **„Nova Tablet“** (NovaTablet.apk aus dem Release, eigene App-ID `de.nova.tablet`, ersetzt nicht die
Handy-App), koppelt sie und startet sie. Die App läuft im Vollbild ohne Browserleiste, hält den Bildschirm an,
spielt Novas Antworten ohne Antippen ab und nutzt die Spracherkennung von Android. Ohne PC zeigt sie
„Warte auf Nova am PC“ und verbindet sich von selbst, sobald Nova läuft. Über die Home-Taste lässt sie sich als
Startbildschirm wählen, dann startet sie nach jedem Einschalten von selbst. Die Oberfläche selbst kommt von
Nova am PC und passt deshalb immer zur PC-Version. Notlösung ohne App: `einrichten --browser`.
Train Sim World mit der Startoption `-HTTPAPI` starten (Steam/Epic → Eigenschaften → Startoptionen).

Alle Datenpunkte des laufenden Spiels in eine Textdatei schreiben (nur lesen, ohne Schlüssel und Profilname):
`python nova_tablet.py tsw-scan`, im Führerstand und während der Fahrt. `--strecke` zeichnet nur die Streckendaten auf, 90 s lang alle 5 s, am besten beim Zufahren auf einen Halt. `--fahrgast` sucht im Zug nach Fahrgast-Infos (Fahrziel, nächster Halt, Zugnummer) und liest sie 3 Minuten lang mehrmals, schreibt `tsw_fahrgast_DATUM.txt`. Aus dieser Datei wird der
Fahrplan-Bildschirm gebaut.

Liefert ein Zug andere Datenpfade: `/phone/tablet/tsw/scan` (am Tablet bzw. per adb, mit Schlüssel) zeigt,
was das Spiel anbietet. Eigene Pfade gehen in `%APPDATA%\Nova\tsw_paths.json`, z. B.
`{"speed": ["CurrentDrivableActor.Function.HUD_GetSpeed", "ms"]}`.
