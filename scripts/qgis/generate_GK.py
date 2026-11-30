# Load packages
import sys
import importlib
sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy")   # repo root (contains the jaeckpy package)
import jaeckpy
jaeckpy.reload()                 # ← IMPORTANT: picks up changes to jaeckpy without restarting QGIS
from jaeckpy import QGis as functions
"""
Skript zum Darstellen von den Kartenblätter von den Gefahrenkarten der unterschiedliche Prozesse
Dieses Skript kombiniert die folgende Skripten, die allen als Funktion in 'functions.py' abgelegt sind (jetzt in jaeckpy.QGis):
- 'generate_maps.py' zum Generieren von die Kartenblätter
"""
# --- Config ------------------------------------------------
POLYGON_SOURCE_LAYER_NAME   = "Grundlage KpP_IK_Feldaufzeichungen_20260430JF"
POLYGON_TARGET_GROUP_NAME   = "GK"
KATEGORIE_COL     = "Kategorie"     # Spalte mit Kategorie der Polygonen
MAP_SHEETS          = "Kartenblaetter"    # Layer mit Kartenblätter

# Single source of truth: comment/uncomment a line to include/exclude a process
PROCESS_NAMES = {
    "Hm": "Hangmuren",
    # "Rp": "Permanente Rutschungen",
    # "Rs": "Spontane Rutschungen",
    # "St": "Steinschlag",
}
PROCESSES = list(PROCESS_NAMES.keys())

# Output path
output_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\3 Untersuchungen\Feldkartierung\GK_test"

# Get layer with map sheets
rectangles = functions.get_rectangles("Kartenblaetter")

# --- Build GK ---
functions.generate_gefahrenkarte(
    POLYGON_SOURCE_LAYER_NAME,
    KATEGORIE_COL,
    PROCESSES=PROCESSES,
    TARGET_LAYER_GROUP=POLYGON_TARGET_GROUP_NAME,
)

for PROCESS in PROCESSES:
    # One final hazard layer per process, no recurrence suffix
    gk_layer_name = f"{PROCESS}_gk"

    # Set layers that should be visible
    visible_layers = {
        "geodienste.ch AV: Standard sw",
        "Hoehenlinien",
        "Syn_Perimeter",
        gk_layer_name
    }
    functions.set_visible_layers(visible_layers)

    # Set style
    functions.set_gk_style(
        QgsProject.instance().mapLayersByName(gk_layer_name)[0],
        field_name="matrix_nr",
        kategorie=PROCESS,
    )

    # Subselect map sheets, if needed
    select_rectangle = ["Bäretswil/Wetzikon", "Bäretswil Nord"]
    for rectangle in rectangles:
        if select_rectangle and rectangle not in select_rectangle:
            continue
            
        map = functions.make_map(
            rectangle_name=rectangle,
            type=f"{PROCESS}_GK",
            layer_name="Kartenblaetter",
            title=f"Gefahrenkarte {PROCESS_NAMES[PROCESS]}",
            scale=1e4,
            open_map=False,
            save_map=True,
            output_path=output_path
        )

print("Finished!")