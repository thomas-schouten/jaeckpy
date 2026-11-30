# %%
import geopandas as gpd

# %%
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Shape\Grundlage KpP_IK_Feldaufzeichungen_20260430JF.shp"

# %%
data = gpd.read_file(path)

data
# %%
data.to_csv(r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Shape\Grundlage KpP_IK_Feldaufzeichungen.csv")