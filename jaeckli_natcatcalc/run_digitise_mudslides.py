"""
run_digitise_mudslides.py -- entry point. Resolve the machine/project paths, build the
delineator, and either run everything or drive the steps yourself.
"""

# %%
# Import libraries
import os
import platform
import logging
import numpy as np

from shapely.geometry.multipolygon import MultiPolygon
from shapely.geometry.polygon import Polygon

from digitise_mudslides import MudslideDigitiser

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
            "elevation_file": os.path.join(base, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{suffix}.tif"),
            "elevation_file_resampled": os.path.join(base, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{suffix}_resampled.tif"),
            "perimeter_file": os.path.join(base, "G_GIS", "3_Geometrie", f"Perimeter_{suffix}.gpkg"),
            "output_vector": os.path.join(base, "G_GIS", "4_Raster", f"Hangmuren_{suffix}.gpkg"),
            "scratch_dir": r"C:\Temp\downslope_strip_scratch",
            "base": base,
        }
    base = rf"/Users/thomas/Documents/_Jaeckli/{name}"
    peri = "Peri_ZSR.shp" if project == "ZSR" else "Syn_Perimeter.shp"
    return {
        "elevation_file": os.path.join(base, "DTM_swissALTI3D", f"DTM_swissALTI3D_{suffix}.tif"),
        "perimeter_file": os.path.join(base, "Untersuchungsperimeter", peri),
        "output_vector": os.path.join(base, f"Hangmuren_{suffix}", f"Hangmuren_{suffix}.gpkg"),
        "scratch_dir": os.path.join(base, "downslope_strip_scratch"),
        "elevation_file_resampled": os.path.join(base, "downslope_strip_scratch", f"resampled_dtm.tif"),
        "base": base,
        "test_area": os.path.join(base, "test_area_raster.tif"),
    }


paths = resolve_paths(SYSTEM, PROJECT)

# %%
# Set up upbject
delin = MudslideDigitiser(
    elevation_file=paths["elevation_file"],
    # slope_file="/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/downslope_strip_scratch/resampled_slope.tif",
    # aspect_file="/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/downslope_strip_scratch/resampled_aspect.tif",
    # recompute_slope=False,                 # False -> use slope_file, True -> recompute from DTM
    # recompute_aspect=False,               # False -> use aspect_file, True -> recompute from DTM
    # resample_dtm=False,                   # False -> use elevation_file, True -> resample
    perimeter_file=None,                 # None -> derive from DTM footprint
    output_vector=paths["output_vector"],
    scratch_dir=paths["scratch_dir"],
    output_in_german=OUTPUT_IN_GERMAN,   # category labels: English vs German
    target_resolution_m=2.0,
    enable_plots=False,
)

# Perform individual steps
delin.threshold_slope()
delin.polygonize_steep()
delin.close_polygon_gaps(distance_m=2.0).remove_polygon_holes().filter_area()
delin.simplify(tolerance_m=10.0, spike_min_width=0.0).dissolve().split_into_parts()   # edit steep_geoms — still the live set
delin.filter_geometries()                                        # NOW freeze steep_geoms -> release_geoms + attrs
delin.compute_strip_lengths().grow_strip().finalize_strip(simplify_tolerance_m=10.0, spike_min_width=0.0, SMOOTH=False)
delin.write_output(output_in_german=True)   # or override per call

# %%