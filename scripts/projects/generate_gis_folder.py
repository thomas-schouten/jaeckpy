# %%
# Load libraries
import os

# %%
# Path to folder
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer"
folder = "G_GIS"
subfolders = ["Doku", "Grundlagen", "Geometrie", "Projekte", "Raster", "Datenabgabe"]

# %%
# Create main directory
main_dir = os.path.join(path, folder)
if not os.path.exists(main_dir):
    os.mkdir(main_dir)

# Create subdirectories
for i, subfolder in enumerate(subfolders):
    sub_dir = os.path.join(path, folder, f"{i}_{subfolder}")
    if not os.path.exists(sub_dir):
        os.mkdir(sub_dir)

# Create directory to hold temporary files
temp_dir = os.path.join(path, folder, "T_Temp")
if not os.path.exists(temp_dir):
    os.mkdir(temp_dir)

# %%