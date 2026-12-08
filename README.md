# Robot Sorter · Würfel erkennen

Mit der UGREEN-Kamera fotografieren wir lose Würfel im Arbeitsbereich. **YOLOE-26n-seg** soll jeden Würfel mit einer eigenen Maske umranden und seine Farbe erkennen. Aufnahme, Beschriftung und Training laufen lokal unter Windows.

## Teststand vom USB-Stick

Den Projektordner inklusive `training/pilot-v3-warmlicht/weights/best.pt` auf den USB-Stick kopieren und auf dem Anlagen-PC **`Start-Teststand.cmd`** doppelklicken. Der Start funktioniert auch bei einem anderen Laufwerksbuchstaben oder einem Ordnernamen mit Leerzeichen. Eine `.venv` muss nicht mitkopiert werden: Das Skript nutzt Python 3.11 und legt die Umgebung einmalig unter `%LOCALAPPDATA%\RobotSorter\venv` an. Beim ersten Start werden die Pakete aus `requirements-robot.txt` heruntergeladen; danach wird die lokale Umgebung wiederverwendet.

Falls die Umgebung vom letzten Test noch auf dem Anlagen-PC liegt, lässt sich die Oberfläche auch ohne erneute Installation starten. Dazu vom Projektordner auf dem Stick in CMD ausführen:

```bat
"%USERPROFILE%\Models\robot_sorter\.venv\Scripts\python.exe" skripte\bench_ui.py
```

- **Würfelvorschau** zeigt das Kamerabild mit Masken. Index **1** war beim Test die richtige Kamera. Die Einstellung gilt nur für die Vorschau. Beenden mit **Stopp** oder `q` im Kamerafenster.
- **Datenbankmodus** wählt zwischen der bestehenden RoboSim-Datenbank (**PostgreSQL**, Standard) und **SQLite (lokal)** ohne Docker oder Datenbankdienst.
- **Datenbank prüfen** testet bei PostgreSQL Host, Port und Anmeldung und bei SQLite, ob die Datei und ihre Tabellen lesbar sind. Der Test ist schreibgeschützt und öffnet keine Geräte. Falls PostgreSQL die Verbindung zu `localhost:5431` ablehnt, in PowerShell mit `Get-Service *postgres*` den Dienststatus prüfen. Den tatsächlichen Host und Port der bestehenden RoboSim-Datenbank in der Oberfläche eintragen; mit `Test-NetConnection localhost -Port 5431` lässt sich der bisherige Endpunkt prüfen.
- **Steuerung starten** startet die vorhandene Anlagensteuerung nach Bestätigung. Sie bewegt die Arme beim Start. **Stopp** lässt einen begonnenen Auftrag fertiglaufen und beendet dann die Steuerung; er ersetzt den Not-Aus der Anlage nicht.
- Während die Steuerung läuft, zeigt das Teststand-Fenster drei Livebilder: den **Förderband**-Messbereich mit erkanntem Würfel, die **Zielbehälter** mit YOLO-Erkennungsrahmen und das **Spielfeld** mit Feldrahmen und erkannten Farben. Gelbe Zielbehälter-Rahmen dienen nur der Vorschau; grüne erfüllen die Konfidenz- und Größenfilter der Steuerung.

Der letzte Prüfstandslauf steht in [`cmd output.txt`](cmd%20output.txt). Python 3.11 und die Paketinstallation funktionierten. `yolo.exe` erkannte vier Farben auf dem Prüffoto und Würfel im Livebild von Kamera 1. Die `KeyboardInterrupt`-Meldungen kamen vom Abbruch mit Strg+C. Der ungenutzte `yaml`-Import wurde entfernt. Der letzte Start erreichte die Datenbankprüfung und brach dort ab, bevor die Arme initialisiert wurden.

### Anlagensteuerung einrichten

1. Die Steuerung benötigt ein **Zielbehälter-Modell** mit `container_*`-Klassen. Standard ist `D:\train4\weights\best.pt`. Bei einem anderen Speicherort den Pfad im Feld **Zielbehälter-Modell** eintragen oder `ROBOSIM_YOLO_WEIGHTS` setzen. Ein relativer Pfad beginnt im Projektordner. Die mitgelieferten `cube_*`-Pilotmodelle sind für die separate Würfelvorschau.
2. Für PostgreSQL gelten die Standardwerte `localhost:5431`, Datenbank `robosim`, Benutzer `postgres`, Passwort `password`. Falls nötig `PGDATABASE` und `PGUSER` vor dem Öffnen der Oberfläche setzen. Ein anderes Passwort kann über `PGPASSWORD` oder in `skripte/db_config.local.json` (hat Vorrang) hinterlegt werden. Aufträge wie gewohnt über die RoboSim-Oberfläche auslösen.
3. Im Geräte-Manager die Anschlüsse prüfen: Hauptarm mit Förderband `COM3`, Sortierarm `COM4`. Die Steuerung verwendet Index `0` fürs Band, `1` für die Zielbehälter und `2` fürs Spielfeld. Falls Windows die Geräte anders zuordnet, die Einträge in `skripte/main.py` vor dem Start anpassen.

Für das separate Skript `robot_gleitschiene.py` wird zusätzlich `pymssql` benötigt.

### Sortieren mit SQLite

Im **Datenbankmodus** **SQLite (lokal)** auswählen. Das Dateifeld kann leer bleiben: Auf Windows landen die Daten in `%LOCALAPPDATA%\RobotSorter\robosim.sqlite3` und die Spielfeldbilder in `%LOCALAPPDATA%\RobotSorter\grid`. Ein eigener relativer Datenbankpfad beginnt im Projektordner. Die Datei wird durch **Auftrag einreihen** oder **Steuerung starten** angelegt; vorher meldet **Datenbank prüfen**, dass sie noch fehlt.

In der Teststand-Oberfläche `Feld_1` bis `Feld_12` auswählen und **Auftrag einreihen** klicken. Das geht vor dem Start oder während die Steuerung läuft. Offene Aufträge bleiben beim Beenden gespeichert und werden beim nächsten Start abgearbeitet. SQLite hat eine eigene Warteschlange: Die bisherige PostgreSQL-basierte RoboSim-Oberfläche, ihre Aufträge und ihre Daten sind nicht mit der lokalen Datei verbunden.

### Alternativ in CMD

Im Projektordner die nach `Start-Teststand.cmd` eingerichtete Umgebung verwenden:

```bat
set "ROBOT_PY=%LOCALAPPDATA%\RobotSorter\venv\Scripts\python.exe"
"%ROBOT_PY%" skripte\sorter_db.py
"%ROBOT_PY%" vision\preview.py --camera 1
```

Für einen Test ohne Kamera und ohne Anlagensteuerung:

```bat
"%LOCALAPPDATA%\RobotSorter\venv\Scripts\yolo.exe" predict model=training/pilot-v3-warmlicht/weights/best.pt source=datensatz/aufnahmen/val/zuhause-vier-farben imgsz=640 conf=0.40 device=cpu save=True
```

Für den direkten Start der Steuerung `"%ROBOT_PY%" skripte\main.py` verwenden. Wenn der Standardpfad der Anlagenoberfläche auf dem PC fehlt, lässt sich der Zielordner der Spielfeldbilder vor dem Start mit `set "ROBOSIM_GRID_IMAGE_DIR=runs\grid"` auf den Projektordner umstellen.

In CMD mit `set "ROBOSIM_DB_BACKEND=sqlite"` den Standard für die Datenbankprüfung, die Steuerung und die Teststand-Oberfläche auf SQLite umstellen. Optional mit `ROBOSIM_SQLITE_PATH` einen anderen Dateipfad angeben.

## Fotos machen und beschriften

Im Projektordner in PowerShell ausführen. Python 3.12, Tkinter, Pillow und FFmpeg werden gebraucht. FFmpeg muss im `PATH` liegen. Auf dem Aufnahme-PC sind die Voraussetzungen bereits vorhanden.

```powershell
python -m pip install Pillow
python vision/annotate.py --task segment --split train --session zuhause-pilot
```

1. **Foto aufnehmen** anklicken und warten, bis das Bild erscheint. Die Kamera wird über den Namen **UGREEN Camera 2K** gewählt. Nach 3,5 Sekunden für Fokus und Belichtung wählt das Programm aus drei Bildern den schärfsten Ausschnitt.
2. Farbe mit **1–4** wählen und die sichtbare Kontur eines Würfels Punkt für Punkt anklicken. **Enter** schließt das Polygon, **Rücktaste** entfernt den letzten Punkt und **Esc** bricht die laufende Kontur ab. Einen falschen Maskenvorschlag per Rechtsklick in die Maske entfernen und neu zeichnen.
3. **Labels speichern** anklicken. Bei einer leeren Kiste oder nur Figuren lässt sich ein Negativbild bestätigen. Entwürfe sind mit **Prüfung offen** markiert.
4. Würfel neu anordnen und weitere Fotos aufnehmen. **Foto aussortieren** verschiebt verwackelte Bilder oder Bilder mit falschem Ausschnitt samt Labels in den Unterordner `aussortiert` der Serie.

Die JPGs liegen unter `datensatz/aufnahmen/<split>/<serie>/`. Das Programm speichert nur den Ausschnitt des weißen Untergrunds. Für die ausgelegten Würfel ist der Ausschnitt 780 × 450 Pixel groß und beginnt im vollen Kamerabild bei `1010, 484`. Für die frühere Kistenposition war `--roi 1120 60 780 870` passend. Nach dem Verschieben der Kamera zuerst ein Probebild prüfen. Mit `--roi X Y BREITE HÖHE` lässt sich der Ausschnitt im 2560 × 1440 großen Kamerabild anpassen. Für eine einzelne Aufnahme ohne Fenster gibt es `python vision/camera.py --session zuhause-pilot`.

## Was in den Datensatz gehört

- Die Klassen sind **Rot, Gelb, Grün, Blau**. Das Polygon umfasst die sichtbaren Flächen eines eindeutig erkennbaren Würfels und folgt seiner Kontur. Bei Überlappungen endet die Maske an der Verdeckung. Figuren, Kistenkanten und Schatten bleiben Hintergrund.
- Fürs Heimtraining einzelne Würfel, gemischte Gruppen, teilweise verdeckte Würfel und leere Szenen aufnehmen. Rot in der roten Kiste und gelbe oder blaue Figuren sind gute schwierige Beispiele. Licht und Schatten bei echten Aufnahmen variieren.
- In der Uni zusätzlich mit der späteren Kameraposition und der tatsächlichen Ablagefläche aufnehmen. Für einen ersten Lauf mehrere Dutzend **verschiedene** Anordnungen sammeln, mit ähnlich vielen Beispielen pro Farbe.
- Eine Aufnahmeserie bleibt komplett in `train`, `val` oder `test`. Auch dieselbe Anordnung unter anderem Licht gehört in dieselbe Teilmenge. Für `val` und den optionalen `test` neue Anordnungen und einen eigenen Seriennamen verwenden. Die Pilotserie gehört zu `train`.

## Maskenvorschläge, Export und Training

Auf dem Aufnahme-PC ist die virtuelle Umgebung `.venv` mit Ultralytics und CUDA-PyTorch vorbereitet. Für einen anderen Windows-PC zuerst in einer eigenen Umgebung CUDA-PyTorch installieren und dann `ultralytics==8.4.217`. Beim ersten Modellaufruf lädt Ultralytics bei Bedarf das Startgewicht und den Textencoder in `datensatz/modelle/`. [PyTorch-Installation](https://pytorch.org/get-started/locally/) · [YOLOE-Training](https://docs.ultralytics.com/models/yoloe#train-usage)

```powershell
.venv/Scripts/python.exe vision/yoloe.py vorschlagen --device 0
python vision/annotate.py --task segment --split train --session zuhause-pilot
python vision/dataset.py --task segment
python vision/dataset.py --task segment --export datensatz/yolo-seg-v1
```

Der erste Befehl erstellt Maskenvorschläge für neue Bilder. Die Pilotbilder zeigen, dass YOLOE Farben verwechseln, Figuren erkennen und Würfel übersehen kann. Deshalb jeden Vorschlag ansehen, korrigieren und über **Labels speichern** bestätigen. Bestätigte Masken liegen neben den Originalbildern als `.seg`. Der Export schreibt sie als YOLO-Polygonlabels (`.txt`) und legt `data.yaml` an. Dafür müssen alle Bilder geprüft sein und `train` und `val` jede Farbe enthalten. Die vorhandenen Boxen lassen sich mit `--task detect` weiter öffnen und exportieren. [Ultralytics-Polygonformat](https://docs.ultralytics.com/datasets/segment/)

Sobald der Export bereit ist, startet dieser Befehl das Feintraining mit `YOLOEPESegTrainer` und dem vortrainierten YOLOE-26n-seg:

```powershell
.venv/Scripts/python.exe vision/yoloe.py trainieren datensatz/yolo-seg-v1/data.yaml --device 0
```

Das neue Gewicht liegt anschließend unter `training/wuerfel-yoloe26n/weights/best.pt`. Beim Training werden Bilder und Masken gemeinsam um bis zu 25° gedreht, skaliert und gespiegelt. Die Helligkeit und Sättigung der Bilder variiert. Die Farbtonverschiebung ist ausgeschaltet, weil die Farben die Sortierklassen bestimmen. Die Augmentierung betrifft die Trainingsbilder, während die Prüfbilder in ihrer aufgenommenen Form in die Auswertung gehen. [Ultralytics-Datenaugmentierung](https://docs.ultralytics.com/guides/yolo-data-augmentation/)

Der Export unter `datensatz/yolo-seg-pilot` umfasst drei Trainingsfotos und ein separates Prüffoto von zu Hause mit insgesamt 25 Masken. Der Pilotlauf durchlief 12 Epochen auf der RTX 4070. Das Gewicht und die Bildvergleiche liegen unter `training/pilot-augmentiert-12e`. Bei der direkten Vorhersage auf dem Prüffoto mit einer Konfidenzschwelle von 0,15 ordnete das Basismodell drei der vier Würfel korrekt zu. Das feintrainierte Pilotmodell ordnete zwei korrekt zu und lieferte zusätzliche Fehlalarme.

Der zweite Pilotlauf nutzte `datensatz/yolo-seg-v2` mit elf Trainingsfotos, darunter zwei Negativbilder, und zwei Prüffotos. Bei gleicher Konfidenzschwelle und mindestens 50 % Maskenüberlappung wurden acht von acht Würfeln mit richtiger Farbe gefunden. Das Basismodell kam auf sieben richtige Farben. Der zweite Pilot meldete auf jedem Prüffoto zusätzlich einen vermeintlich gelben Würfel auf der gelben Figur. [Auswertung pro Bild](training/pilot-v2/vergleich.csv)

Ein späteres Testfoto zeigt nur die beiden Figuren übereinander. Die falsche Meldung auf diesem Foto hatte eine Konfidenz von 0,094. Bei einer Schwelle von 0,40 blieben alle acht korrekten Würfelerkennungen auf den zwei Prüffotos erhalten und auf den drei Bildern erschien keine zusätzliche Maske. Die Schwelle von 0,40 ist ein Startwert für weitere Tests. [Vergleich der Konfidenzschwellen](training/pilot-v2/konfidenzvergleich.csv)

Auf einem weiteren Testfoto lagen die Würfel bei warmem, dunklerem Licht dicht beieinander und waren teilweise verdeckt. Bei 0,40 erkannte das Modell nur Rot. Bei 0,15 erkannte es zusätzlich Gelb und Blau, übersah weiterhin Grün und meldete einen gelben Würfel auf der Figur. Für diesen Aufbau reicht die Schwellenwahl allein nicht aus. [Auswertung für warmes Licht](training/pilot-v2/test-warmes-licht.csv)

Das folgende Testfoto mit freien Konturen ergab bei 0,40 vier richtige Farben und keine zusätzlichen Masken. Die weiße Unterlage erschien im Kamerabild zugleich deutlich weniger orange als im vorigen Bild. Der Vergleich kann daher den Einfluss von Verdeckung und Farbstich nicht einzeln bestimmen. [Auswertung für freie Konturen](training/pilot-v2/test-freie-konturen.csv)

Dieselbe getrennte Anordnung ergab bei weniger Licht erneut vier richtige Farben und keine zusätzliche Maske. Im neuen Kamerabild war der Orangestich schwächer. In einem Zusatztest mit digital nachgestelltem Orangestich auf dem ersten Bild mit freien Konturen fiel Gelb bei 0,40 aus. Die Variante diente der Diagnose. [Auswertung der dunkleren Aufnahme](training/pilot-v2/test-weniger-licht.csv)

Für den Vergleich an der Anlage braucht ihr neue, zurückgehaltene Fotos aus der Uni. Pro Farbe prüfen, welche Würfel fehlen, welche Masken falsch liegen und welche Figuren fälschlich erkannt werden.

### Warmes Licht digital ergänzen

```powershell
python vision/dataset.py --task segment --warmlicht --export datensatz/yolo-seg-warmlicht
.venv/Scripts/python.exe vision/yoloe.py trainieren datensatz/yolo-seg-warmlicht/data.yaml --device 0
```

Der Export erstellt aus jedem Trainingsfoto eine leicht warme und eine stärker orangefarbene Variante. Dazu verstärkt er den Rotkanal und schwächt den Blaukanal. Die Masken behalten ihre Koordinaten. Aus den zwei Negativfotos entstehen auf dieselbe Weise vier zusätzliche Negativbeispiele. Der Export übernimmt die Prüf- und Testaufnahmen im Original.

Der Pilotlauf mit Warmlicht nutzte 11 Originale und 22 Varianten. Bei der festgelegten Schwelle von 0,40 erkannte er auf der schwierigen orangefarbenen Aufnahme alle vier Würfel korrekt. Der vorige Pilot hatte dort nur Rot erkannt. Über die vier bekannten Testbilder stieg die Zahl der richtig erkannten Würfel von 9 auf 12. Beide Modelle lieferten dabei keine zusätzliche Maske. Auf den zwei Prüfbildern blieben alle acht Würfel korrekt. [Modellvergleich](training/pilot-v3-warmlicht/vergleich-konf040.csv)

## Anschluss an die Uni-Anlage

In [main.py](skripte/main.py) erkennt YOLO die **Zielbehälter** für den Sortierarm. Die vorhandenen Würfelpfade nutzen HSV-Farbschwellen am Band und im festen 3×4-Spielfeld. Das neue Modell liefert Klassen `cube_red`, `cube_yellow`, `cube_green` und `cube_blue` samt Masken in Bildkoordinaten. Es ist noch nicht mit der Greifsteuerung für lose Würfel verbunden.

Für die Integration zunächst Kamerabild, Erkennungen und berechnete Greifpunkte ohne Armbewegung vergleichen. Für die Umrechnung in Roboterkoordinaten die Kamera in ihrer endgültigen Position kalibrieren. Wird auf dem zugeschnittenen Bild erkannt und auf dem vollen Bild kalibriert, muss der Versatz des Ausschnitts vor der Umrechnung addiert werden. Die Maske umfasst auch sichtbare Seitenflächen. Ein Greifpunkt für den Sauger muss auf einer freien, ebenen Oberseite liegen und an der Uni-Anlage geprüft werden.

An der Anlage greift der Arm aus roten, grünen und blauen Boxen. Für jede Box sind Aufnahmen mit gemischten Würfeln, Würfeln in Boxfarbe und leeren Boxen sinnvoll. Ein Trainingsbild mit nur der gelben Figur in der Box gibt dem Modell ein Negativbeispiel für diese Situation. Boxboden und Boxwände zählen bei der Beschriftung zum Hintergrund. Für die Greifplanung je Box einen Innenbereich im Kamerabild festlegen. So lässt sich ein korrekt erkannter Würfel neben der Box aus der Greifauswahl ausschließen.

Das separat aufgenommene Testbild der roten Box ergab bei `imgsz=640` und bei 0,40 acht richtige Würfelerkennungen, darunter alle vier roten. Das Modell übersah einen teilverdeckten gelben und einen stark verdeckten grünen Würfel. Es meldete zusätzliche Würfel auf der gelben Figur und auf einer Stelle am roten Boxboden. Die grüne und die blaue Box stehen als Praxisfälle noch aus. [Auswertung der roten Box](training/pilot-v3-warmlicht/test-rote-box.csv)

Ein weiterer Lauf mit sechs zusätzlichen Fotos der roten Box nutzte 17 Originale und 34 Warmlichtvarianten. Auf dem vollen Boxfoto verschwand der falsche rote Treffer am Boden. Der falsche gelbe Treffer auf der Figur trat erneut auf, und ein weiterer blauer Würfel wurde übersehen. Über alle fünf Testbilder fand dieser Lauf 18 von 22 Würfeln mit der richtigen Farbe. Der vorige Pilot fand 20 von 22. Beide Modelle lieferten über diese fünf Bilder je zwei zusätzliche Masken. Für die nächste Aufnahme verwenden wir den Warmlicht-Piloten als Referenz. [Vergleich bei 0,40](training/pilot-v4-box/vergleich-konf040.csv)

Auf einem weiteren Testfoto der roten Box fanden beide Modelle bei 0,40 alle vier Würfel mit der richtigen Farbe. Der Warmlicht-Pilot meldete drei zusätzliche Würfel, der Box-Pilot zwei. Die gelbe Figur und der rote Boxboden lösten bei beiden Modellen Fehlalarme aus. [Vergleich der zweiten Boxanordnung](training/pilot-v4-box/test-rote-box-vier-farben.csv)

Die Anschlüsse, Kameranummern und lokalen Datenbankparameter der Uni-Anlage sind in den bestehenden Skripten konfiguriert. Die Zugangsdaten stehen in `skripte/db_config.local.json`, die Git ignoriert:

```json
{
  "postgres_password": "<lokales PostgreSQL-Passwort>",
  "external_db": {
    "server": "<SQL-Server>",
    "user": "<Benutzername>",
    "password": "<Passwort>"
  }
}
```

`external_db` wird nur für die externe Datenbank in `robot_gleitschiene.py` benötigt. Für die Dataset-Werkzeuge wird die Uni-Steuerung nicht gestartet.

Die Aufnahmebilder, bestätigten Labels und die besten Gewichte der vier Würfel-Pilotläufe (`training/*/weights/best.pt`) sind im Repository. Virtuelle Umgebung, heruntergeladene Startgewichte, `last.pt` und generierte YOLO-Exporte bleiben lokal. Neue Exporte lassen sich mit `vision/dataset.py` erstellen.
