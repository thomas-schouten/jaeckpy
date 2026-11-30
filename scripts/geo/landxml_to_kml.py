# %%
# LandXML (LV95) -> KML (WGS84), e.g. to check a surveyed DTM track in Google Earth.
from jaeckpy.geo.convert import landxml_to_kml

# --- Config ---
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\200022 MSZW A2 Tunnel\1 Berichte\1l PT240 GW-Überwachung\veraltetet\\"

landxml_to_kml(
    xml_path=path + "200022 MSZW_BST_Kombi.xml",
    kml_path=path + "output.kml",
    step=10,
    name="MSZW Kombi",
)
