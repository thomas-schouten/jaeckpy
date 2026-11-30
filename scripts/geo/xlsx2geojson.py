# %%
# import libraries
import os
import geopandas as gpd
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

# %%
# Define path to project directory
PROJ_DIR = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer"

# Read data
# reports = pd.read_excel(os.path.join(PROJ_DIR, "G_GIS", "1_Grundlagen", "Berichte_2026-07-08.xlsx"))
# risk_areas = pd.read_excel(os.path.join(PROJ_DIR, "G_GIS", "1_Grundlagen", "Risikogebiete_2026-07-08.xlsx"))
damages = pd.read_excel(os.path.join(PROJ_DIR, "5 Grundlagen extern", "Unterlagen GVZ", "Datenlieferung_GVZ_Zurichsee_rechts.xlsx"))

# %%
# Inspect data
damages.head()

# %%
# Filter for relevant columns
damages = damages[damages["Schadenursache"].str.contains("Rutsch")]

# %%
# Reorganise excel files as geodataframes
# Note that the coordinates are in CH1903+ / LV95 (EPSG:2056)
# reports_gdf = gpd.GeoDataFrame(reports, geometry=gpd.points_from_xy(reports.E, reports.N))
# reports_gdf.crs = "EPSG:2056"
# risk_areas_gdf = gpd.GeoDataFrame(risk_areas, geometry=gpd.points_from_xy(risk_areas.E, risk_areas.N))
# risk_areas_gdf.crs = "EPSG:2056"
damages_gdf = gpd.GeoDataFrame(damages, geometry=gpd.points_from_xy(damages.Ekoord_lv95, damages.Nkoord_lv95))
damages_gdf.crs = "EPSG:2056"

# %%
# Plot data to check if the points are in the right place
plt.plot(damages_gdf.geometry.x, damages_gdf.geometry.y, 'ro', label='Schäden (Stand 7.8.2026)')
plt.xlabel('E')
plt.ylabel('N')
plt.legend()

# %%
# Export the geodataframes to geojson files
# reports_gdf.to_file(os.path.join(PROJ_DIR, "G_GIS", "1_Grundlagen", "reports.geojson"), driver="GeoJSON")
# risk_areas_gdf.to_file(os.path.join(PROJ_DIR, "G_GIS", "1_Grundlagen", "risk_areas.geojson"), driver="GeoJSON")
damages_gdf.to_file(os.path.join(PROJ_DIR, "G_GIS", "1_Grundlagen", "damages.geojson"), driver="GeoJSON")

# %%
