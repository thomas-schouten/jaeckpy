"""
NOTE: DOESN'T WORK, RESTORTED TO NORMAL DOWNLOAD AT https://www.swisstopo.admin.ch/de/landschaftsmodell-swisstlm3d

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
import pandas as pd
import geopandas as gpd
from osgeo_utils import gdal_merge
from tqdm import tqdm

# %%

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

COLLECTION = "ch.swisstopo.swisstlm3d"     # CONFIRM against /collections
FOREST_LAYER = "tlm_bb_bodenbedeckung"     # CONFIRM by listing layers after download
FOREST_TYPE_COLUMN = "objektart"           # CONFIRM by listing columns
FOREST_TYPE_VALUES = ["Wald", "Wald offen", "Gebueschwald"]
FINAL_FOREST = os.path.join(MAC_DIR, "waelder.gpkg")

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
mask_gdf["geometry"] = mask_gdf.buffer(50)   # keep it a GeoDataFrame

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

stac_url = (f"https://data.geo.admin.ch/api/stac/v1/collections/{COLLECTION}/items"
            f"?bbox={bbox_str}&limit=100")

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

for feature in all_features[:2]:
    print("ITEM:", feature.get("id"))
    for name, asset in feature.get("assets", {}).items():
        print(f"   {name}")
        print(f"      href:  {asset.get('href')}")
        print(f"      type:  {asset.get('type')}")
# %%
# ----------------------------------------------------------------------
# 4. Collect download URLs for the 0.5m-resolution GeoTIFF asset
# ----------------------------------------------------------------------

# --- pick format and release ---
ASSET_EXT = ".gdb.zip"          # File Geodatabase: full layer/field names preserved

# each item id ends in its release, e.g. "swisstlm3d_2021-04"; keep only the newest
def item_release(feature):
    return feature.get("id", "").split("_")[-1]     # "2021-04"

latest = max(item_release(f) for f in all_features)
print("Releases present:", sorted({item_release(f) for f in all_features}), "-> using", latest)

download_urls = []
for feature in all_features:
    if item_release(feature) != latest:
        continue
    for asset in feature.get("assets", {}).values():
        href = asset.get("href", "")
        if href.endswith(ASSET_EXT):
            download_urls.append(href)
            break

print(f"{len(download_urls)} tiles to download (release {latest})")

# %%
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
# 6. Join the forest polygons from the swissALTI3D tiles and clip to the mask
# ----------------------------------------------------------------------

m"""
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
import pandas as pd
import geopandas as gpd
from osgeo_utils import gdal_merge
from tqdm import tqdm

# %%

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

COLLECTION = "ch.swisstopo.swisstlm3d"     # CONFIRM against /collections
FOREST_LAYER = "tlm_bb_bodenbedeckung"     # CONFIRM by listing layers after download
FOREST_TYPE_COLUMN = "objektart"           # CONFIRM by listing columns
FOREST_TYPE_VALUES = ["Wald", "Wald offen", "Gebueschwald"]
FINAL_FOREST = os.path.join(MAC_DIR, "waelder.gpkg")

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
mask_gdf["geometry"] = mask_gdf.buffer(50)   # keep it a GeoDataFrame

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

stac_url = (f"https://data.geo.admin.ch/api/stac/v1/collections/{COLLECTION}/items"
            f"?bbox={bbox_str}&limit=100")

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

for feature in all_features[:2]:
    print("ITEM:", feature.get("id"))
    for name, asset in feature.get("assets", {}).items():
        print(f"   {name}")
        print(f"      href:  {asset.get('href')}")
        print(f"      type:  {asset.get('type')}")
# %%
# ----------------------------------------------------------------------
# 4. Collect download URLs for the 0.5m-resolution GeoTIFF asset
# ----------------------------------------------------------------------

# --- pick format and release ---
ASSET_EXT = ".gdb.zip"          # File Geodatabase: full layer/field names preserved

# each item id ends in its release, e.g. "swisstlm3d_2021-04"; keep only the newest
def item_release(feature):
    return feature.get("id", "").split("_")[-1]     # "2021-04"

latest = max(item_release(f) for f in all_features)
print("Releases present:", sorted({item_release(f) for f in all_features}), "-> using", latest)

download_urls = []
for feature in all_features:
    if item_release(feature) != latest:
        continue
    for asset in feature.get("assets", {}).values():
        href = asset.get("href", "")
        if href.endswith(ASSET_EXT):
            download_urls.append(href)
            break

print(f"{len(download_urls)} tiles to download (release {latest})")

# %%
# ----------------------------------------------------------------------
# 5. Download each tile
# ----------------------------------------------------------------------

os.makedirs(PATHS[SYSTEM]["LOCAL_TILE_DIR"], exist_ok=True)
local_files = []

for url in tqdm(download_urls, desc="Downloading tiles"):
    filename = os.path.basename(url)
    local_path = os.path.join(PATHS[SYSTEM]["LOCAL_TILE_DIR"], filename)
    print("Downloading:", filename)
    r = requests.get(url, stream=True)
    r.raise_for_status()
    with open(local_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=8192):
            f.write(chunk)
    # else:
        # print("Already downloaded:", filename)
    local_files.append(local_path)

print("Downloaded", len(local_files), "tiles to", PATHS[SYSTEM]["LOCAL_TILE_DIR"])

# %%
# ----------------------------------------------------------------------
# 6. Join the forest polygons from the swissALTI3D tiles and clip to the mask
# ----------------------------------------------------------------------

mask_union = mask_gdf.unary_union  # union of all mask polygons for intersection test
parts = []
for path in tqdm(local_files, desc="Reading TLM tiles"):
    g = gpd.read_file(path, layer=FOREST_LAYER)
    g = g[g[FOREST_TYPE_COLUMN].isin(FOREST_TYPE_VALUES)]
    g = g[g.intersects(mask_union)]
    if len(g):
        parts.append(g.to_crs(mask_gdf.crs))

forest = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=mask_gdf.crs)
forest = gpd.clip(forest, mask_gdf)          # trim to the perimeter
forest.to_file(FINAL_FOREST, driver="GPKG")
print("Wrote", FINAL_FOREST, "-", len(forest), "forest polygons")

# %%
print(FOREST_LAYER)