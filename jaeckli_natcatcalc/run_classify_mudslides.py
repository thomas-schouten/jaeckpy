"""
run_classify_mudslides.py -- entry point for the mudslide classifier. Build the
classifier from the digitise_mudslides output plus the ancillary layers, then
either run everything or drive each step yourself.
"""

# %%
import os
import logging
import platform

from classify_mudslides import MudslideClassifier

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s  %(levelname)-7s  %(message)s",
                    datefmt="%H:%M:%S")

# %%
# Select machine and project
PROJECT_DIRS = {
    "Greifensee": {"name": "241023 Revision GK Greifensee", "suffix": "Greifensee"},
    "ZSR": {"name": "260036 Revison GK rechtes Zuerichseeufer", "suffix": "ZSR"},
}
SYSTEM = "jaeckli" if platform.system() == "Windows" else "mac"
PROJECT = "Greifensee"

# Output language for the category field/values: False -> English
# (Release Area / Runout Strip), True -> German (Ausloesungsgebiet /
# Auslaufstreifen). See CATEGORY_LABELS in pipeline.py.
OUTPUT_IN_GERMAN = False


def resolve_paths(system, project):
    name = PROJECT_DIRS[project]["name"]
    suffix = PROJECT_DIRS[project]["suffix"]
    if system == "jaeckli":
        base = rf"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\{name}"
        return {
            "geometry_file": os.path.join(base, "G_GIS", "3_Geometrie", f"Hangmuren_geometrie_{suffix}.gpkg"),
            "forest_file": os.path.join(base, "G_GIS", "3_Geometrie", f"Waelder_{suffix}.gpkg"),
            "streams_file": os.path.join(base, "G_GIS", "3_Geometrie", f"Fluesse_{suffix}.gpkg"),
            "points_file": os.path.join(base, "G_GIS", "3_Geometrie", f"KdP_{suffix}.gpkg"),
            "points_layer": "KdP_Point",
            "dtm_file": os.path.join(base, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{suffix}.tif"),
            "scratch_dir": r"C:\Temp\downslope_strip_scratch",
            "base": base,
            "output_file": os.path.join(base, f"Hangmuren_{suffix}", f"Hangmuren_klassifiziert_{suffix}.gpkg"),
        }
    base = rf"/Users/thomas/Documents/_Jaeckli/{name}"
    peri = "Peri_ZSR.shp" if project == "ZSR" else "Syn_Perimeter.shp"
    return {
        "geometry_file": os.path.join(base, f"Hangmuren_Greifensee", f"Hangmuren_Greifensee.gpkg"), #"Mudslide_geometries.gpkg"),#
        "forest_file": os.path.join(base, "swissTLM3d", f"waelder.shp"),
        "streams_file": os.path.join(base, "Fluesse", f"ZH_Oeffentliche_Fliesgewaesser_2023.tif"),
        "points_file": os.path.join(base, "Phaenomene", f"KdP.gpkg"),
        "points_layer": "KdP_Point",
        "elevation_file": os.path.join(base, "downslope_strip_scratch", "resampled_slope.tif"),
        "slope_file": os.path.join(base, "downslope_strip_scratch", "resampled_slope.tif"),
        "aspect_file": os.path.join(base, "downslope_strip_scratch", "resampled_aspect.tif"),
        "scratch_dir": os.path.join(base, "downslope_strip_scratch"),
        "elevation_file_resampled": os.path.join(base, "downslope_strip_scratch", f"resampled_dtm.tif"),
        "base": base,
        "test_area": os.path.join(base, "test_area_raster.tif"),
        "output_file": os.path.join(base, f"Hangmuren_Greifensee", f"Hangmuren_klassifiziert_Greifensee.gpkg"),
    }


paths = resolve_paths(SYSTEM, PROJECT)

# %%
# Set up object
clf = MudslideClassifier(
    source_file  = paths["geometry_file"],
    streams_file = paths["streams_file"],
    forest_file  = paths["forest_file"],
    points_file  = paths["points_file"],
    points_layer = paths["points_layer"],
    elevation_file     = paths["elevation_file"],
    slope_file     = paths["slope_file"],
    aspect_file  = paths["aspect_file"],
    output_file  = paths["output_file"],
    # output_in_german = True,
    parent_id_col = "poly_id",
    category_field = "Kategorie",
    release_label  = "Ausloesungsgebiet",
    runout_label   = "Auslaufstreifen",
    enable_plots   = True,
)

# %%
# --- option A: run everything -----------------------------------------
clf.run_all()

# %%
# --- option B: drive the steps yourself (comment out run_all above) ---
# clf.read_inputs()
# clf.split_on_forest()
# clf.flag_points()
# clf.trace_streams()
# clf.classify()

# %%
import geopandas as gpd
# Inspect data
release_area = gpd.read_file(paths["output_file"], layer="release_area")
runout_strip = gpd.read_file(paths["output_file"], layer="runout_strip")

# %%
print(clf.runout.geometry.iloc[0], clf.release.geometry.iloc[0])
srow = clf.runout.iloc[0]  # a strip
parts = ra_by_parent[srow[pid]]     # its release parts
for _, prow in parts.iterrows():
    e = _shared_edge(force_2d(make_valid(srow.geometry)),
                     force_2d(prow.geometry), snap=0.0)
    print(prow["ra_uid"], "edge length:", e.length,
          "| overlap area:", srow.geometry.intersection(prow.geometry).area)

# %%
clf.read_inputs()
pid = clf.parent_id_col
print("pid:", pid, "| on runout:", pid in clf.runout.columns)
print("release ids:", sorted(clf.release[pid].unique())[:10])
print("runout  ids:", sorted(clf.runout[pid].unique())[:10])
print("shared values:", len(set(clf.release[pid]) & set(clf.runout[pid])))

# find the column that IS actually shared:
for c in clf.release.columns:
    if c in clf.runout.columns and c != clf.release.geometry.name:
        n = len(set(clf.release[c]) & set(clf.runout[c]))
        if n:
            print("candidate key:", c, "->", n, "shared values")

# %%
release_area.head()