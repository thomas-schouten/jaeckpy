import os
import importlib
import sys
import pandas as pd

sys.path.append(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\JaeckPy\jaeckpy_qgis")

import functions
importlib.reload(functions)   # ← IMPORTANT

PROJ_DIR = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee"

standortblaetter = pd.read_excel(os.path.join(PROJ_DIR, "3 Untersuchungen", "Standortblaetter.xlsx"))

# Config general
scale = 2.5e3
width = 115
height = 115
visible_layers = [
    "Landeskarte 1:10'000 (farbig)",
    "DTM Relief 2022",
    ]

for _, row in standortblaetter.iterrows():
    # if row["Nummer"] != 5:
    #     continue
        
    # Config per location
    x, y = row["E"], row["N"]
    OUTPUT_PATH = os.path.join(PROJ_DIR, "3 Untersuchungen", "Standortblaetter_IMG", f"{row["Nummer"]}_{row["Gemeinde"]}.png")
    
    # Print screen
    functions.print_screen(
    x, y,
    scale, width, height, visible_layers,
    OUTPUT_PATH
    )
    
print("Finished!")