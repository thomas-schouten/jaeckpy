"""
Python script to:
1. Read a mask polygon shapefile
2. Query swisstopo's STAC API for intersecting swissALTI3D DTM tiles
3. Download the 0.5m-resolution GeoTIFF tiles
4. Mosaic them into one raster
5. Clip the mosaic to the mask polygon
6. Save the final clipped DTM as GeoTIFF

Also requires GDAL command-line tools (gdal_merge.py / gdalwarp) to be
installed and available on PATH. These ship with QGIS (in the QGIS bin
folder) or can be installed standalone (e.g. via OSGeo4W, conda-forge,
or the GDAL installer for Windows).
"""

# %%
# ----------------------------------------------------------------------
# 0. IMPORT LIBRARIES
# ----------------------------------------------------------------------

import os
import subprocess
import requests
import geopandas as gpd
from osgeo_utils import gdal_merge
from tqdm import tdqm

# %%
# ----------------------------------------------------------------------
# 1. CONFIGURATION
# ----------------------------------------------------------------------

MASK_SHAPEFILE = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\1_Grundlagen\Peri_ZSR.shp"          # <-- set this to the actual path of your shapefile
LOCAL_TILE_DIR = r"C:\temp\swissalti3d_tiles"
MOSAIC_OUTPUT = os.path.join(LOCAL_TILE_DIR, "mosaic.tif")
FINAL_OUTPUT = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\4_Raster\DTM_swissALTI3D_ZSR.tif"

GDAL_MERGE_CMD = "gdal_merge.py"   # adjust to full path if not on PATH, e.g. r"C:\OSGeo4W\bin\gdal_merge.py"
GDALWARP_CMD = "gdalwarp"          # adjust to full path if not on PATH, e.g. r"C:\OSGeo4W\bin\gdalwarp.exe"

# %%
# ----------------------------------------------------------------------
# 2. Read the mask shapefile and get its bounding box in WGS84
# ----------------------------------------------------------------------

print("Reading mask shapefile:", MASK_SHAPEFILE)
mask_gdf = gpd.read_file(MASK_SHAPEFILE)
print("Mask CRS:", mask_gdf.crs)
print("Mask feature count:", len(mask_gdf))

# Reproject to WGS84 (EPSG:4326) for the STAC bbox query
mask_wgs84 = mask_gdf.to_crs(epsg=4326)
minx, miny, maxx, maxy = mask_wgs84.total_bounds
bbox_str = f"{minx},{miny},{maxx},{maxy}"
print("Mask bbox in WGS84:", bbox_str)

mask_crs_epsg = mask_gdf.crs.to_epsg()
print("Mask CRS EPSG code:", mask_crs_epsg)

# ----------------------------------------------------------------------
# 3. Query the STAC API for swissalti3d tiles intersecting the bbox
#    (follows pagination via the "next" link to get all results)
# ----------------------------------------------------------------------

# %%
stac_url = (
    "https://data.geo.admin.ch/api/stac/v1/collections/ch.swisstopo.swissalti3d/items"
    f"?bbox={bbox_str}&limit=100"
)

all_features = []
next_url = stac_url

while next_url:
    print("Fetching:", next_url)
    resp = requests.get(next_url)
    resp.raise_for_status()
    data = resp.json()

    all_features.extend(data.get("features", []))

    next_url = None
    for link in data.get("links", []):
        if link.get("rel") == "next":
            next_url = link.get("href")
            break

print("Total tiles found:", len(all_features))

# ----------------------------------------------------------------------
# 4. Collect download URLs for the 0.5m-resolution GeoTIFF asset
# ----------------------------------------------------------------------

download_urls = []
for feature in all_features:
    assets = feature.get("assets", {})
    for asset_name, asset in assets.items():
        href = asset.get("href", "")
        gsd = asset.get("gsd", None)
        if href.endswith(".tif") and gsd == 0.5:
            download_urls.append(href)
            break

print("Number of 0.5m GeoTIFF tiles to download:", len(download_urls))
for url in download_urls:
    print(" -", url)

if not download_urls:
    raise RuntimeError("No matching tiles found — check bbox or resolution filter.")

# ----------------------------------------------------------------------
# 5. Download each tile
# ----------------------------------------------------------------------

os.makedirs(LOCAL_TILE_DIR, exist_ok=True)
local_files = []

for url in tqdm(download_urls, desc="Downloading tiles"):
    filename = os.path.basename(url)
    local_path = os.path.join(LOCAL_TILE_DIR, filename)
    if not os.path.exists(local_path):
        # print("Downloading:", filename)
        r = requests.get(url, stream=True)
        r.raise_for_status()
        with open(local_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                f.write(chunk)
    # else:
        # print("Already downloaded:", filename)
    local_files.append(local_path)

print("Downloaded", len(local_files), "tiles to", LOCAL_TILE_DIR)

# ----------------------------------------------------------------------
# 6. Mosaic the tiles using gdal_merge.py
# ----------------------------------------------------------------------

print("Merging tiles...")
if os.path.exists(MOSAIC_OUTPUT):
    os.remove(MOSAIC_OUTPUT)

merge_args = [
    "", "-o", MOSAIC_OUTPUT,
    "-ot", "Float32",
] + local_files

gdal_merge.main(merge_args)

print("Mosaic exists:", os.path.exists(MOSAIC_OUTPUT))

# ----------------------------------------------------------------------
# 7. Clip the mosaic to the mask shapefile using gdalwarp (OPTIONAL)
# ----------------------------------------------------------------------

os.makedirs(os.path.dirname(FINAL_OUTPUT), exist_ok=True)

warp_cmd = [
    GDALWARP_CMD,
    "-of", "GTiff",
    "-cutline", MASK_SHAPEFILE,
    "-crop_to_cutline",
    "-dstnodata", "nan",
    "-ot", "Float32",
    "-overwrite",
    MOSAIC_OUTPUT,
    FINAL_OUTPUT,
]

print("Running clip command:", " ".join(warp_cmd))
subprocess.run(warp_cmd, check=True)

print("Final output:", FINAL_OUTPUT)
print("Exists:", os.path.exists(FINAL_OUTPUT))

# %%