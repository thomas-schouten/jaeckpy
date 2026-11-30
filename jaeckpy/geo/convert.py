import xml.etree.ElementTree as ET


def lv95_to_wgs84(e, n):
    """E = easting (2695xxx), N = northing (1257xxx)"""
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


def landxml_to_kml(xml_path, kml_path, step=10):
    i = 0
    points = []

    print("Reading XML...")
    for event, elem in ET.iterparse(xml_path, events=("end",)):
        tag = elem.tag.split("}")[-1]
        if tag == "P":
            i += 1
            if i % step == 0:
                try:
                    parts = elem.text.strip().split()
                    # In LandXML: parts[0]=N (1257xxx), parts[1]=E (2695xxx)
                    n, e = float(parts[0]), float(parts[1])
                    lat, lon = lv95_to_wgs84(e, n)
                    points.append((lon, lat))
                except (ValueError, AttributeError):
                    pass
            elem.clear()

    print(f"Total <P> elements: {i}")
    print(f"Points kept (1 in {step}): {len(points)}")

    print("Writing KML...")
    coords = "\n          ".join(f"{lon:.8f},{lat:.8f}" for lon, lat in points)

    kml = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>MSZW Kombi</name>
    <Placemark>
      <name>DTM Track</name>
      <LineString>
        <coordinates>
          {coords}
        </coordinates>
      </LineString>
    </Placemark>
  </Document>
</kml>"""

    with open(kml_path, "w", encoding="utf-8") as f:
        f.write(kml)

    print(f"Done. KML saved to: {kml_path}")


# --- Config ---
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\200022 MSZW A2 Tunnel\1 Berichte\1l PT240 GW-Überwachung\veraltetet\\"

landxml_to_kml(
    xml_path=path + "200022 MSZW_BST_Kombi.xml",
    kml_path=path + "output.kml",
    step=10,
)