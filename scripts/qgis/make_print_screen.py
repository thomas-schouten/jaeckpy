import os
import importlib
import sys
import geopandas as gpd
import pandas as pd

sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy")   # repo root (contains the jaeckpy package)

import jaeckpy
jaeckpy.reload()                 # ← IMPORTANT: picks up changes to jaeckpy without restarting QGIS
from jaeckpy import QGis as functions

# PROJ_DIR = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee"
# standortblaetter = pd.read_excel(os.path.join(PROJ_DIR, "3 Untersuchungen", "Standortblaetter.xlsx"))

PROJ_DIR = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer"
kartenblaetter = gpd.read_file(os.path.join(PROJ_DIR, "G_GIS", "1_Grundlagen", "Kartenblaetter.geojson"))
OUTPUT_PATH = os.path.join(PROJ_DIR, "3 Untersuchungen", "20260803_Kartenblaetter_Grundlagen", "ZSR_Uebersichtskarte.pdf")
# # Config general
# scale = 2.5e3
# width = 115
# height = 115
# visible_layers = [
#     "Landeskarte 1:10'000 (farbig)",
#     "DTM Relief 2022",
#     ]

# Config general
x, y, = 2694600, 1236000
scale = 7.5e4
width = 297
height = 210
visible_layers = [
    "Kartenblaetter",
    "Peri_ZSR",
    "Landeskarte 1:200'000 | LK200",
    ]

functions.print_screen(
    x, y, scale, width, height, OUTPUT_PATH
)

# for _, row in standortblaetter.iterrows():
#     # if row["Nummer"] != 5:
#     #     continue
        
#     # Config per location
#     x, y = row["E"], row["N"]
#     OUTPUT_PATH = os.path.join(PROJ_DIR, "3 Untersuchungen", "Standortblaetter_IMG", f"{row["Nummer"]}_{row["Gemeinde"]}.png")
    
#     # Print screen
#     functions.print_screen(
#     x, y,
#     scale, width, height, visible_layers,
#     OUTPUT_PATH
#     )
    
print("Finished!")