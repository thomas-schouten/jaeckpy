# Load packages
import sys
import importlib
sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy")   # repo root (contains the jaeckpy package)

import jaeckpy
jaeckpy.reload()                 # ← IMPORTANT: picks up changes to jaeckpy without restarting QGIS
from jaeckpy import QGis as functions

# Get all rectangles
rectangles = functions.get_rectangles("Kartenblaetter")
# print(rectangles)

# Output path
output_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\3 Untersuchungen\20260803_Kartenblaetter_Grundlagen"

# Make maps
for rectangle in rectangles:
    # if rectangle not in ["Zollikon West"]:
    #     continue
        
    map = functions.make_map(
        rectangle_name = rectangle,
        layer_name = "Kartenblaetter",
        scale = 1e4,
        title = "Kartierungsgrundlage",
        dpi = 200,
        open_map = False,
        save_map = True,
        output_path = output_path
    )