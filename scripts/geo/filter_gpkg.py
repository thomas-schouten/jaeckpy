# %%    
# Import libraries
import geopandas as gpd
import os
from osgeo import gdal
import numpy as np
import matplotlib.pyplot as plt

# %%
# Open file
PATH = r"/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/swissTLM3d"
SOURCE_FILE = os.path.join(PATH, "SWISSTLM3D_2026_LV95_LN02.gpkg")
gdf = gpd.read_file(SOURCE_FILE, layer="tlm_bauten_gebaeude_footprint")
gdf["objektart"].unique()

# %%# %%
filtered_gdf = gdf[gdf["objektart"] == "Gehoelzflaeche"]
fig, ax = plt.subplots(figsize=(8, 8))
filtered_gdf.plot(ax=ax, color="blue")
ax.set_ylim([2707000, 2708000])
ax.set_xlim([1246000, 1247000])
# %%
# Filter by category
filter = ["Wald", "Wald offen", "Gebueschwald"]

# Filter features by attribute
gdf_filtered = gdf[gdf['objektart'].isin(filter)]

# %%
# Plot filtered features
gdf_filtered.plot()
plt.show()

# %%
gdf_filtered.head()

# %%
# Save filtered features to a new GeoPackage
OUTPUT_FILE = os.path.join(PATH, "waelder.shp")
gdf_filtered.to_file(OUTPUT_FILE, driver="ESRI Shapefile")

