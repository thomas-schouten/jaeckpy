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
from tqdm import tqdm

# %%
# ----------------------------------------------------------------------
# 1. CONFIGURATION
# ----------------------------------------------------------------------

# Set the system to either "jaeckli" or "mac" depending on where the script is run
SYSTEM = "mac"

# Set the project to Greifensee or ZSR
PROJECT = "Greifensee"

# "suffix" is the filename suffix used for the swissALTI3D-derived
# rasters for this project (DTM_swissALTI3D_<suffix>.tif, and later
# DTM_swissALTI3D_<suffix>_slope.tif / _aspect.tif once those are
# derived) -- keep this in sync with the same field in the Hangmuren
# script's PROJECT_DIRS.
PROJECT_DIRS = {
    "Greifensee": {
        "name": "241023 Revision GK Greifensee",
        "mask_shapefile": "Untersuchungsperimeter/Syn_Perimeter.shp",
        "suffix": "Greifensee"},
    "ZSR": {
        "name": "260036 Revison GK rechtes Zürichseeufer",
        "mask_shapefile": "Untersuchungsperimeter/Peri_ZSR.shp",
        "suffix": "ZSR"}
}

_suffix = PROJECT_DIRS[PROJECT]["suffix"]

# Set paths for directories on Jaeckli system or personal Mac system
# Jaeckli
JAECKLI_DIR = rf"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\{PROJECT_DIRS[PROJECT]['name']}"
JAECKLI_LOCAL_TILE_DIR = r"C:\temp\swissalti3d_tiles"

# Mac
MAC_DIR = rf"/Users/thomas/Documents/_Jaeckli/{PROJECT_DIRS[PROJECT]['name']}"

# Make dictionary to switch between Jaeckli and Mac paths
PATHS = {
    "jaeckli": {
        "LOCAL_TILE_DIR": JAECKLI_LOCAL_TILE_DIR,
        "MASK_SHAPEFILE": os.path.join(JAECKLI_DIR, "G_GIS", "3_", "mask_polygon.shp"),
        "MOSAIC_OUTPUT": os.path.join(JAECKLI_LOCAL_TILE_DIR, "mosaic.tif"),
        "FINAL_OUTPUT": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{_suffix}.tif")
    },
    "mac": {
        "LOCAL_TILE_DIR": os.path.join(MAC_DIR, "swissalti3d_tiles"),
        "MASK_SHAPEFILE": os.path.join(MAC_DIR, PROJECT_DIRS[PROJECT]["mask_shapefile"]),
        "MOSAIC_OUTPUT": os.path.join(MAC_DIR, "mosaic", "mosaic.tif"),
        "FINAL_OUTPUT": os.path.join(MAC_DIR, "DTM_swissALTI3D", f"DTM_swissALTI3D_{_suffix}.tif"),
    },
}

GDAL_MERGE_CMD = "gdal_merge.py"   # adjust to full path if not on PATH, e.g. r"C:\OSGeo4W\bin\gdal_merge.py"
GDALWARP_CMD = "gdalwarp"          # adjust to full path if not on PATH, e.g. r"C:\OSGeo4W\bin\gdalwarp.exe"

print("Using system:", SYSTEM)
print("Project:", PROJECT)
print("Mask shapefile:", PATHS[SYSTEM]["MASK_SHAPEFILE"])
print("Local tile directory:", PATHS[SYSTEM]["LOCAL_TILE_DIR"])
print("Mosaic output:", PATHS[SYSTEM]["MOSAIC_OUTPUT"])
print("Final output:", PATHS[SYSTEM]["FINAL_OUTPUT"])

# %%
# ----------------------------------------------------------------------
# 2. Read the mask shapefile and get its bounding box in WGS84
# ----------------------------------------------------------------------

# Read mask shapefile
print("Reading mask shapefile:", PATHS[SYSTEM]["MASK_SHAPEFILE"])
mask_gdf = gpd.read_file(PATHS[SYSTEM]["MASK_SHAPEFILE"])

# Buffer shapefile by 50 meters to ensure coverage of tiles that may only partially intersect the mask
print("Buffering mask polygon by 50 meters to ensure coverage of intersecting tiles...")
mask_gdf = mask_gdf.buffer(50)

# Save mask to a temporary shapefile for use with gdalwarp
temp_mask_shapefile = os.path.join(PATHS[SYSTEM]["LOCAL_TILE_DIR"], "temp_mask.shp")
mask_gdf.to_file(temp_mask_shapefile)

# Print some information about the mask
print("Mask CRS:", mask_gdf.crs)
print("Mask feature count:", len(mask_gdf))

# Reproject to WGS84 (EPSG:4326) for the STAC bbox query
mask_wgs84 = mask_gdf.to_crs(epsg=4326)
minx, miny, maxx, maxy = mask_wgs84.total_bounds
bbox_str = f"{minx},{miny},{maxx},{maxy}"
print("Mask bbox in WGS84:", bbox_str)

# Get the EPSG code of the mask CRS for later use (e.g., in gdalwarp)
mask_crs_epsg = mask_gdf.crs.to_epsg()
print("Mask CRS EPSG code:", mask_crs_epsg)

# %%
# ----------------------------------------------------------------------
# 3. Query the STAC API for swissalti3d tiles intersecting the bbox
#    (follows pagination via the "next" link to get all results)
# ----------------------------------------------------------------------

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

os.makedirs(PATHS[SYSTEM]["LOCAL_TILE_DIR"], exist_ok=True)
local_files = []

for url in tqdm(download_urls, desc="Downloading tiles"):
    filename = os.path.basename(url)
    local_path = os.path.join(PATHS[SYSTEM]["LOCAL_TILE_DIR"], filename)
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

print("Downloaded", len(local_files), "tiles to", PATHS[SYSTEM]["LOCAL_TILE_DIR"])

# ----------------------------------------------------------------------
# 6. Mosaic the tiles using gdal_merge.py
# ----------------------------------------------------------------------

print("Merging tiles...")
if os.path.exists(PATHS[SYSTEM]["MOSAIC_OUTPUT"]):
    os.remove(PATHS[SYSTEM]["MOSAIC_OUTPUT"])

os.makedirs(os.path.dirname(PATHS[SYSTEM]["MOSAIC_OUTPUT"]), exist_ok=True)

merge_args = [
    "", "-o", PATHS[SYSTEM]["MOSAIC_OUTPUT"],
    "-ot", "Float32",
] + local_files

gdal_merge.main(merge_args)

print("Mosaic exists:", os.path.exists(PATHS[SYSTEM]["MOSAIC_OUTPUT"]))

# ----------------------------------------------------------------------
# 7. Clip the mosaic to the mask shapefile using gdalwarp (OPTIONAL)
# ----------------------------------------------------------------------

os.makedirs(os.path.dirname(PATHS[SYSTEM]["FINAL_OUTPUT"]), exist_ok=True)

warp_cmd = [
    GDALWARP_CMD,
    "-of", "GTiff",
    "-cutline", temp_mask_shapefile,
    "-crop_to_cutline",
    "-dstnodata", "nan",
    "-ot", "Float32",
    "-overwrite",
    PATHS[SYSTEM]["MOSAIC_OUTPUT"],
    PATHS[SYSTEM]["FINAL_OUTPUT"],
]

print("Running clip command:", " ".join(warp_cmd))
subprocess.run(warp_cmd, check=True)

print("Final output:", PATHS[SYSTEM]["FINAL_OUTPUT"])
print("Exists:", os.path.exists(PATHS[SYSTEM]["FINAL_OUTPUT"]))

# %%