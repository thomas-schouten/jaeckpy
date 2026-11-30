# Load packages
import sys
import importlib
sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy")   # repo root (contains the jaeckpy package)

import jaeckpy
jaeckpy.reload()                 # ← IMPORTANT: picks up changes to jaeckpy without restarting QGIS
from jaeckpy import QGis as functions

"""
Skript zum Darstellen von den Kartenblätter von der Karte der Phänomene

Dieses Skript kombiniert die folgende Skripten, die allen als Funktion in 'functions.py' abgelegt sind (jetzt in jaeckpy.QGis):
- 'build_KdP.py' zur Selektion von die 
- 'load_symbols_from_svg.py' zum Hochladen von Symbole
- 'generate_maps.py' zum Generieren von die Kartenblätter
"""

# --- Config ---
# Set source and target layers for points and polylines
POINT_SOURCE_LAYER_NAME = "Grundlage KpP Puenkte"
POINT_TARGET_LAYER_NAME = "KdP_Point"
POLYLINE_SOURCE_LAYER_NAME = "Grundlage KpP Linie"
POLYLINE_TARGET_LAYER_NAME = "KdP_Line"

# Set source and target layers for polygons
POLYGON_SOURCE_LAYER_NAME = "Grundlage KpP_IK_Feldaufzeichungen_20260430JF"    # Layer mit Polygonen und Information
POLYGON_TARGET_LAYER_NAME = "KdP_Polygon"   # Target Layer mit Polygonen
KATEGORIE_COL     = "Kategorie"     # Spalte mit Kategorie der Polygonen
COLOUR_COL        = "KdP colour"    # 
MAP_SHEETS        = "Kartenblaetter"    # Layer mit Kartenblätter

# Output path
output_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\3 Untersuchungen\KdP_20260907"

# Get layer with map sheets
rectangles = functions.get_rectangles("Kartenblaetter")

# Path to SVG symbols
svg_folder = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\J_Symbole"

# --- Build KdP ---
# Add points from source layer
functions.generate_kdp_points_polylines(
    POINT_SOURCE_LAYER_NAME,
    POINT_TARGET_LAYER_NAME,
)

# Add polylines from source layer
functions.generate_kdp_points_polylines(
    POLYLINE_SOURCE_LAYER_NAME,
    POLYLINE_TARGET_LAYER_NAME,
)

# Add polygons from source layer
functions.generate_kdp_polygons(
    POLYGON_SOURCE_LAYER_NAME,
    POLYGON_TARGET_LAYER_NAME,
    KATEGORIE_COL,
    COLOUR_COL,
)

# --- Set style ---
# Set layers that should be visible
visible_layers = {"KdP_Polygon", "KdP_Point", "KdP_Line", "geodienste.ch AV: Standard sw", "Hoehenlinien", "Syn_Perimeter"}
functions.set_visible_layers(visible_layers)

# Set correct style for KdP layers
for layer_name in ["Point", "Line", "Polygon"]:
    functions.set_kdp_style(
        QgsProject.instance().mapLayersByName(f"KdP_{layer_name}")[0],
        field_name="KdP colour" if layer_name == "Polygon" else "code",   # Spalte wo Name von den Symbolen definiert ist
        svg_folder=r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\J_Symbole"
    )

# --- Generate maps ---
# Subselect map sheets, if needed
select_rectangle = ["Bäretswil/Wetzikon", "Bäretswil Nord"]   # Name von gewünschte Kartenblatt eingeben, wenn Liste leer bleibt werden alle Kartenblätter generiert.

# Loop through rectangles and make a map for each
for rectangle in rectangles:
    # Filter maps, if needed
    if len(select_rectangle) > 0:
        if rectangle not in select_rectangle:     
            continue
    
    # Make map
    map = functions.make_map(
        rectangle_name = rectangle,
        type = "KdP",
        layer_name = "Kartenblaetter",
        title = "Karte der Phänomene",
        scale = 1e4,
        open_map = False,
        save_map = True,
        output_path = output_path
    )
    
print("Finished!")