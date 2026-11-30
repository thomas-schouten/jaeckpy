# Load packages
import sys
import importlib
sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy")   # repo root (contains the jaeckpy package)

import jaeckpy
jaeckpy.reload()                 # ← IMPORTANT: picks up changes to jaeckpy without restarting QGIS
from jaeckpy import QGis as functions

"""
Skript zum Darstellen von den Kartenblätter von den Intensitätskarten der unterschiedliche Prozesse

Dieses Skript kombiniert die folgende Skripten, die allen als Funktion in 'functions.py' abgelegt sind (jetzt in jaeckpy.QGis):
- 'generate_maps.py' zum Generieren von die Kartenblätter
"""

# --- Config ------------------------------------------------
POLYGON_SOURCE_LAYER_NAME   = "Grundlage KpP_IK_Feldaufzeichungen_20260430JF"
POLYGON_TARGET_GROUP_NAME   = "IK"
KATEGORIE_COL     = "Kategorie"     # Spalte mit Kategorie der Polygonen
RECURRENCES         = [30, 100, 300, 1000]
MAP_SHEETS          = "Kartenblaetter"    # Layer mit Kartenblätter

# Single source of truth: comment/uncomment a line to include/exclude a process
PROCESS_NAMES = {
    "Hm": "Hangmuren",
    "Rp": "Permanente Rutschungen",
    "Rs": "Spontane Rutschungen",
    "St": "Steinschlag",
}
PROCESSES = list(PROCESS_NAMES.keys())

# Output path
output_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\3 Untersuchungen\IK_20260907"

# Get layer with map sheets
rectangles = functions.get_rectangles("Kartenblaetter")

# --- Build IK ---
# Add polygons from source layer
functions.generate_ik_polygons(
    POLYGON_SOURCE_LAYER_NAME,
    KATEGORIE_COL,
    PROCESSES,
    TARGET_LAYER_GROUP=POLYGON_TARGET_GROUP_NAME,
    RECURRENCES=RECURRENCES,
    DEBUG=False
)

for PROCESS in PROCESSES:
    PRO_RECS = [None] if PROCESS == "Rp" else RECURRENCES

    for RECURRENCE in PRO_RECS:
        # Determine layer name based on process type
        ik_layer_name = f"{PROCESS}_ik" if RECURRENCE is None else f"{PROCESS}_ik{RECURRENCE}"

        # Set layers that should be visible
        visible_layers = {
            "geodienste.ch AV: Standard sw",
            "Hoehenlinien",
            "Syn_Perimeter",
            ik_layer_name
        }
        functions.set_visible_layers(visible_layers)

        # Set style
        functions.set_ik_style(
            QgsProject.instance().mapLayersByName(ik_layer_name)[0],
            field_name="int" if PROCESS == "Rp" else f"int_{RECURRENCE}",
        )

        # Subselect map sheets, if needed
        select_rectangle = ["Bäretswil/Wetzikon", "Bäretswil Nord"]
        for rectangle in rectangles:
            if select_rectangle and rectangle not in select_rectangle:
                continue

            map = functions.make_map(
                rectangle_name=rectangle,
                type=f"{PROCESS}" if RECURRENCE is None else f"{PROCESS}_HQ{RECURRENCE}",
                layer_name="Kartenblaetter",
                title=f"Intensitätskarte {PROCESS_NAMES[PROCESS]}" if RECURRENCE is None else f"Intensitätskarte {PROCESS_NAMES[PROCESS]} HQ{RECURRENCE}",
                scale=1e4,
                open_map=False,
                save_map=True,
                output_path=output_path
            )
    
print("Finished!")