# %%
# Create the standard G_GIS folder (0_Doku, 1_Grundlagen, ..., T_Temp) in a project folder.
import jaeckpy as jp

# %%
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer"

gis_dir = jp.func.make_gis_folder(path)
print("Created:", gis_dir)
