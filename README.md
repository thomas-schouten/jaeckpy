# JaeckPy

Python-Werkzeuge für Geologie, Hydrogeologie und GIS bei der Dr. Heinrich Jäckli AG.

```python
import jaeckpy as jp

gw = jp.GWData.GroundwaterData("241049 GWSP Messungen.xlsx")
gw.load_loggers("Logger/Rohdaten", gw.well_names())
gw.correct_depth("21.05.2026 15:30")
map_plot, surface = gw.plot_isohypsen_map("21.05.2026 15:30", method="rbf", save="isohypsen.pdf")
```

## Aufbau

```
jaeckpy/            das Paket (wiederverwendbare Funktionen)
scripts/            Skripte für Projekte und QGIS; verwenden jaeckpy
notebooks/          Jupyter-Notebooks mit Erklärungen (Deutsch)
archive/            alter, ersetzter Code (nur zum Nachschlagen)
docs/notes/         Notizen und Pseudocode
```

| Name | Modul | Inhalt | Braucht | Stand |
|---|---|---|---|---|
| `jp.GWData` | `jaeckpy/gwdata` | Handmessungen, Logger, Eichung, Pumpversuche, Grafiken | – | ✔ |
| `jp.Maps` | `jaeckpy/maps` | Isohypsen (Ebene/Spline), massstäbliche Karten, WMS-Hintergründe, Geocodierung | – | ✔ |
| `jp.Geo` | `jaeckpy/geo` | Raster/Vektor, Neigung/Exposition, Wege hangabwärts, LV95 ↔ WGS84, LandXML → KML | GDAL | ✔ |
| `jp.QGis` | `jaeckpy/qgis_tools` | Ebenen, Layouts/Kartenblätter, KdP/IK/GK, Darstellung | QGIS | ✔ |
| `jp.PDF` | `jaeckpy/pdf` | PDFs zusammenfügen und verkleinern | pypdf, pikepdf | ✔ |
| `jp.func` | `jaeckpy/func` | Verschiedenes (z.B. GIS-Ordnervorlage) | – | ✔ |
| `jp.Reports` | `jaeckpy/reports` | Bohrprofile (PDF) → Word, Baugrundwerte, Sondierprotokolle | pdfplumber | 🚧 in Arbeit |

Die Unterpakete werden erst beim ersten Gebrauch geladen. `import jaeckpy` funktioniert also
auch ohne GDAL oder QGIS, solange man diese Teile nicht verwendet.

| Ordner | Inhalt |
|---|---|
| `scripts/projects/` | projektbezogene Auswertungen (z.B. 241049) |
| `scripts/qgis/` | Skripte für die QGIS-Python-Konsole (KdP, IK, GK, Layouts, ...) |
| `scripts/hangmuren/` | Abgrenzung und Klassierung von Hangmuren (GDAL) |
| `scripts/geo/` | Raster-/Vektor-Hilfsskripte (Neigung, Downloads, Umwandlungen) |
| `scripts/gw/`, `scripts/pdf/`, `scripts/offline/` | Grundwasser, PDF, Kartenausdrucke |

## Installation

Mit conda (empfohlen, wegen GDAL), im Ordner des Repos:

```bash
conda env create -f environment.yml
conda activate jaeckli_env
```

Oder in eine bestehende Umgebung (Teile nach Bedarf):

```bash
pip install -e .            # Grundpaket
pip install -e ".[geo,pdf]" # mit GIS- und PDF-Teil
```

`-e` (editierbar) bedeutet: Änderungen am Code gelten sofort, ohne neu zu installieren.

### In QGIS

In der QGIS-Python-Konsole oder am Anfang eines QGIS-Skripts:

```python
import sys
sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy")   # Ordner des Repos

import jaeckpy
jaeckpy.reload()                 # Änderungen am Code übernehmen, ohne QGIS neu zu starten
from jaeckpy import QGis as functions
```

## Konventionen

- **Code, Kommentare und Fehlermeldungen auf Englisch; Dokumentation auf Deutsch**
  (Docstrings von Modulen, Klassen und Funktionen, Notebooks, Beschriftungen).
- Docstrings im Sphinx-Format, kurz und für Geologinnen und Geologen verständlich:

  ```python
  def make_gis_folder(
          project_path: PathLike,
          folder: str = "G_GIS",
      ) -> Path:
      """
      Erstellt den GIS-Ordner eines Projekts.

      :param project_path:    Projektordner
      :type project_path:     str, pathlib.Path
      :param folder:          Name des GIS-Ordners (Standard: "G_GIS")
      :type folder:           str

      :return:                Pfad des GIS-Ordners
      :rtype:                 pathlib.Path
      """
  ```

- Typangaben (`typing`) bei allen Funktionen.
- Wiederverwendbares gehört ins Paket, Projektpfade und Einstellungen in die Skripte.
- Koordinaten in LV95 (EPSG:2056), Koten in m ü.M.
