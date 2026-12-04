# Changelog

## 0.2.0 – Kameraerkennung auf dem nächsten Level

### Neu
- **Auto-Feinjustierung der Kalibrierung**: Nach dem Anklicken richtet DartVision das Board-Modell an mehreren hundert
  Ring- und Segmentkanten aus. Gleicht ungenaue Klicks aus (Board-Fehler typ. 0,1–0,2 mm statt 0,5–1 mm) und läuft
  automatisch beim Speichern; Button *Feinjustieren* zum Wiederholen.
- **Linsenverzeichnung** (radial, k1/k2) wird bestimmt und in der gesamten Erkennung korrigiert. Weitwinkel-Objektive
  sind damit nutzbar (vorher bis zu 6 mm systematischer Fehler).
- **Automatische Kamera-Nachführung**: Bei jedem leeren Board wird die Lage der Board-Kanten geprüft; kleine
  Kamerabewegungen (Stoß, Wärme) werden korrigiert und gespeichert, große gemeldet.
- **Lichtausgleich**: Belichtungs-, Weißabgleich- und Helligkeitsverläufe zwischen zwei Bildern werden herausgerechnet
  (vorher führten sie zu übersehenen Darts). Auch die Bewegungserkennung ignoriert globale Helligkeitssprünge.
- **Schattenunterdrückung** über Ebenen-Parallaxe zwischen den Kameras.
- **Bildqualität pro Kamera** (Helligkeit, Überbelichtung, Schärfe, gefundene Board-Kanten) mit Hinweisen im Tab *Kameras*.
- Neue Schalter unter *Einstellungen → Erkennung*: Lichtausgleich, Schatten ignorieren, Kameras automatisch nachführen.
- `tools/benchmark.py`: Genauigkeits-Benchmark unter realistischen Störungen; der Simulator rendert dafür
  Linsenverzeichnung, Schatten, Unschärfe, JPEG-Artefakte, Lichtverläufe und verschobene Kameras.

### Verbessert
- Die dünne Stahlspitze wurde bei der Trennung „neu/entfernt“ weg-erodiert; die Spitze lag dadurch systematisch
  ~0,4 mm daneben. Behoben (Median im Idealfall 0,95 → 0,55 mm).
- Benchmark (36 Würfe, alle Störungen kombiniert): 10/36 → 33/36 richtig erkannt, Median 21 mm → 0,7 mm.
  Details in der README.
- Analysezeit pro Wurf trotz zusätzlicher Schritte im Rahmen (schnellere Kanal-Operationen).

### Behoben
- Kalibrierseite blieb leer, wenn sie direkt über `#calibrate` geöffnet wurde.
