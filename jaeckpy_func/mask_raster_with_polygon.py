# %%
import os
import numpy as np
import geopandas as gpd
import matplotlib.pyplot as plt
from osgeo import gdal

# ---------------------------------------------------------------------
# Input / output
# ---------------------------------------------------------------------

raster_path ="/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/downslope_strip_scratch/resampled_dtm.tif"

shp_path = "/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Hangmuren_mask_buffered.shp"

output_raster = os.path.join(
    "/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/",
    "Greifensee_elevation_v3.tif"
)

# ---------------------------------------------------------------------
# Read raster and get its CRS
# ---------------------------------------------------------------------

src_ds = gdal.Open(raster_path)

if src_ds is None:
    raise RuntimeError(f"Could not open raster: {raster_path}")

raster_wkt = src_ds.GetProjection()

if not raster_wkt:
    raise RuntimeError("Raster has no CRS.")

# ---------------------------------------------------------------------
# Read polygon and reproject it to the raster CRS
# ---------------------------------------------------------------------

gdf = gpd.read_file(shp_path)

if gdf.crs is None:
    raise RuntimeError("Shapefile has no CRS.")

# Convert polygon to exactly the same CRS as the raster
gdf = gdf.to_crs(raster_wkt)

# Temporary shapefile in raster CRS
tmp_shp = os.path.join(paths["base"], "_test_area_lv95.shp")

# Remove previous temporary shapefile if it exists
for ext in [".shp", ".shx", ".dbf", ".prj", ".cpg"]:
    f = os.path.splitext(tmp_shp)[0] + ext
    if os.path.exists(f):
        os.remove(f)

gdf.to_file(tmp_shp)

# ---------------------------------------------------------------------
# Mask raster
# ---------------------------------------------------------------------

result = gdal.Warp(
    output_raster,
    src_ds,
    format="GTiff",
    cutlineDSName=tmp_shp,
    cropToCutline=True,
    outputType=gdal.GDT_Float32,
    dstNodata=np.nan,
    creationOptions=[
        "COMPRESS=LZW"
    ]
)

if result is None:
    raise RuntimeError("gdal.Warp() failed.")

result.FlushCache()
result = None
src_ds = None

print(f"Created: {output_raster}")

# ---------------------------------------------------------------------
# Check result
# ---------------------------------------------------------------------

ds = gdal.Open(output_raster)
band = ds.GetRasterBand(1)
arr = band.ReadAsArray()

print("Shape:", arr.shape)
print("Data type:", arr.dtype)
print("NoData:", band.GetNoDataValue())
print("Valid pixels:", np.isfinite(arr).sum())
print("NaN pixels:", np.isnan(arr).sum())

# ---------------------------------------------------------------------
# Plot
# ---------------------------------------------------------------------

gt = ds.GetGeoTransform()

xmin = gt[0]
xmax = xmin + gt[1] * ds.RasterXSize
ymax = gt[3]
ymin = ymax + gt[5] * ds.RasterYSize

fig, ax = plt.subplots(figsize=(10, 8))

im = ax.imshow(
    arr,
    extent=[xmin, xmax, ymin, ymax],
    origin="upper",
    cmap="terrain"
)

gdf.boundary.plot(
    ax=ax,
    color="red",
    linewidth=2
)

plt.colorbar(im, ax=ax, label="Elevation [m]")
ax.set_aspect("equal")
ax.set_xlabel("Easting [m]")
ax.set_ylabel("Northing [m]")

plt.show()
# %%
