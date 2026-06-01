# Load packages
import sys
import importlib
sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy\jaeckpy_qgis")

import functions
importlib.reload(functions)   # ← IMPORTANT

# Get all rectangles
rectangles = functions.get_rectangles("Kartenblaetter")
# print(rectangles)

# Output path
output_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\3 Untersuchungen\Feldkartierung\Grundlagekarten KdP"

# Make maps
for rectangle in rectangles:
    if rectangle not in ["Bäretswil Nord"]:
        continue
        
    map = functions.make_map(
        rectangle_name = rectangle,
        layer_name = "Kartenblaetter",
        scale = 1e4,
        open_map = False,
        save_map = True,
        output_path = output_path
    )