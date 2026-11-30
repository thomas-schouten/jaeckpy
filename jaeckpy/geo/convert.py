"""
Koordinaten- und Formatumrechnung: LV95 <-> WGS84 (Näherungsformeln swisstopo), LandXML -> KML.
"""

# Standard libraries
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Tuple, Union

# Type aliases
PathLike = Union[str, Path]


def lv95_to_wgs84(
        e: float,
        n: float,
    ) -> Tuple[float, float]:
    """
    Rechnet LV95 in WGS84 um (Näherungsformeln swisstopo, Genauigkeit ca. 1 m).

    :param e:       Ostwert, z.B. 2695xxx
    :type e:        float
    :param n:       Nordwert, z.B. 1257xxx
    :type n:        float

    :return:        Breite, Länge in Grad
    :rtype:         tuple of float
    """
    y_ = (e - 2600000) / 1000000
    x_ = (n - 1200000) / 1000000

    lon = (2.6779094
           + 4.728982 * y_
           + 0.791484 * y_ * x_
           + 0.1306   * y_ * x_**2
           - 0.0436   * y_**3) / 0.36

    lat = (16.9023892
           + 3.238272 * x_
           - 0.270978 * y_**2
           - 0.002528 * x_**2
           - 0.0447   * y_**2 * x_
           - 0.0140   * x_**3) / 0.36

    return lat, lon


def wgs84_to_lv95(
        lat: float,
        lon: float,
    ) -> Tuple[float, float]:
    """
    Rechnet WGS84 in LV95 um (Näherungsformeln swisstopo, Genauigkeit ca. 1 m).

    :param lat:     Breite in Grad
    :type lat:      float
    :param lon:     Länge in Grad
    :type lon:      float

    :return:        Ostwert, Nordwert
    :rtype:         tuple of float
    """
    phi = (lat * 3600 - 169028.66) / 10000
    lam = (lon * 3600 - 26782.5) / 10000

    e = (2600072.37
         + 211455.93 * lam
         - 10938.51 * lam * phi
         - 0.36 * lam * phi**2
         - 44.54 * lam**3)
    n = (1200147.07
         + 308807.95 * phi
         + 3745.25 * lam**2
         + 76.63 * phi**2
         - 194.56 * lam**2 * phi
         + 119.79 * phi**3)

    return e, n


def landxml_to_kml(
        xml_path: PathLike,
        kml_path: PathLike,
        step: int = 10,
        name: str = "DTM Track",
        verbose: bool = True,
    ) -> Path:
    """
    Wandelt die Punkte (``<P>``, "N E [H]") einer LandXML-Datei in LV95 in eine KML-Linie in
    WGS84 um, z.B. um eine vermessene Linie in Google Earth zu prüfen. Grosse Dateien werden
    schrittweise gelesen.

    :param xml_path:    LandXML-Datei
    :type xml_path:     str, pathlib.Path
    :param kml_path:    KML-Datei
    :type kml_path:     str, pathlib.Path
    :param step:        nur jeden `step`-ten Punkt verwenden (Standard: 10)
    :type step:         int
    :param name:        Name der Linie (Standard: "DTM Track")
    :type name:         str
    :param verbose:     Fortschritt ausgeben (Standard: True)
    :type verbose:      bool

    :return:            Pfad der KML-Datei
    :rtype:             pathlib.Path
    """
    i = 0
    points: List[Tuple[float, float]] = []

    if verbose:
        print("Reading XML...")
    for _event, elem in ET.iterparse(str(xml_path), events=("end",)):
        tag = elem.tag.split("}")[-1]
        if tag == "P":
            i += 1
            if i % step == 0:
                try:
                    parts = (elem.text or "").strip().split()
                    # In LandXML: parts[0] = N (1257xxx), parts[1] = E (2695xxx)
                    n, e = float(parts[0]), float(parts[1])
                    lat, lon = lv95_to_wgs84(e, n)
                    points.append((lon, lat))
                except (ValueError, IndexError):
                    pass
            elem.clear()

    if verbose:
        print(f"Total <P> elements: {i}")
        print(f"Points kept (1 in {step}): {len(points)}")

    coords = "\n          ".join(f"{lon:.8f},{lat:.8f}" for lon, lat in points)
    kml = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>{name}</name>
    <Placemark>
      <name>{name}</name>
      <LineString>
        <coordinates>
          {coords}
        </coordinates>
      </LineString>
    </Placemark>
  </Document>
</kml>"""

    kml_path = Path(kml_path)
    kml_path.write_text(kml, encoding="utf-8")
    if verbose:
        print(f"Done. KML saved to: {kml_path}")

    return kml_path
