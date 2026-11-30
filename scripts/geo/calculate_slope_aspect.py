"""
Compute slope (degrees) and aspect (slope direction, degrees) from the
clipped DTM, using GDAL's DEMProcessing utility. GDAL processes the raster
in blocks internally, so this does not load the full array into memory
even for large rasters.
"""

# %%
# ----------------------------------------------------------------------
# 0. IMPORT LIBRARIES
# ----------------------------------------------------------------------
import os
from osgeo import gdal

# %%
# ----------------------------------------------------------------------
# 1. CONFIGURATION
# ----------------------------------------------------------------------
INPUT_FILE = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\4_Raster\DTM_swissALTI3D_ZSR.tif"

output_dir = os.path.dirname(INPUT_FILE)
slope_output = os.path.join(output_dir, "DTM_swissALTI3D_ZSR_slope.tif")
aspect_output = os.path.join(output_dir, "DTM_swissALTI3D_ZSR_aspect.tif")

# %%
# ----------------------------------------------------------------------
# 2. Calculate slope in degrees
# ----------------------------------------------------------------------
print("Computing slope...")
gdal.DEMProcessing(
    slope_output,
    INPUT_FILE,
    "slope",
    slopeFormat="degree",   # "degree" or "percent"
    format="GTiff",
)
print("Slope written to:", slope_output)
print("Exists:", os.path.exists(slope_output))

# %%
# ----------------------------------------------------------------------
# 3. Calculate aspect in degrees
# ----------------------------------------------------------------------
print("Computing aspect...")
gdal.DEMProcessing(
    aspect_output,
    INPUT_FILE,
    "aspect",
    format="GTiff",
)
print("Aspect written to:", aspect_output)
print("Exists:", os.path.exists(aspect_output))

print("Done.")
# %%
