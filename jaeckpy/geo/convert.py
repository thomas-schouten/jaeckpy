"""
Coordinate and file-format conversions: LV95 <-> WGS84 (swisstopo approximate formulas),
LandXML -> KML.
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
    Function to convert LV95 coordinates to WGS84 with the swisstopo approximate formulas
    (accuracy about 1 m).

    :param e:       easting, e.g. 2695xxx
    :type e:        float
    :param n:       northing, e.g. 1257xxx
    :type n:        float

    :return:        latitude, longitude in degrees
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
    Function to convert WGS84 coordinates to LV95 with the swisstopo approximate formulas
    (accuracy about 1 m).

    :param lat:     latitude in degrees
    :type lat:      float
    :param lon:     longitude in degrees
    :type lon:      float

    :return:        easting, northing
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
    Function to convert the points (``<P>`` elements, "N E [H]") of a LandXML file in LV95 to a
    KML line in WGS84, e.g. to view a surveyed track in Google Earth. The file is read
    incrementally, so large files are fine.

    :param xml_path:    LandXML file
    :type xml_path:     str, pathlib.Path
    :param kml_path:    output KML file
    :type kml_path:     str, pathlib.Path
    :param step:        keep every `step`-th point (default: 10)
    :type step:         int
    :param name:        name of the line in the KML (default: "DTM Track")
    :type name:         str
    :param verbose:     whether to print progress (default: True)
    :type verbose:      bool

    :return:            path of the KML file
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
