# %%
# import libraries
import os
import geopandas as gpd
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

# %%
# Define path to project directory
PROJ_DIR = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS"

# Read data
reports = pd.read_excel(os.path.join(PROJ_DIR, "1_Grundlagen", "Berichte_2026-07-08.xlsx"))
risk_areas = pd.read_excel(os.path.join(PROJ_DIR, "1_Grundlagen", "Risikogebiete_2026-07-08.xlsx"))

# %%
# Inspect data
reports.head()

# %%
# Reorganise excel files as geodataframes
# Note that the coordinates are in CH1903+ / LV95 (EPSG:2056)
reports_gdf = gpd.GeoDataFrame(reports, geometry=gpd.points_from_xy(reports.E, reports.N))
reports_gdf.crs = "EPSG:2056"
risk_areas_gdf = gpd.GeoDataFrame(risk_areas, geometry=gpd.points_from_xy(risk_areas.E, risk_areas.N))
risk_areas_gdf.crs = "EPSG:2056"

# %%
# Plot data to check if the points are in the right place
plt.plot(risk_areas_gdf.geometry.x, risk_areas_gdf.geometry.y, 'ro', label='Risikogebiete (Stand 7.8.2026)')
plt.plot(reports_gdf.geometry.x, reports_gdf.geometry.y, 'bo', label='Berichte (Stand 7.8.2026)')
plt.xlabel('E')
plt.ylabel('N')
plt.legend()

# %%
# Export the geodataframes to geojson files
reports_gdf.to_file(os.path.join(PROJ_DIR, "1_Grundlagen", "reports.geojson"), driver="GeoJSON")
risk_areas_gdf.to_file(os.path.join(PROJ_DIR, "1_Grundlagen", "risk_areas.geojson"), driver="GeoJSON")

# %%
