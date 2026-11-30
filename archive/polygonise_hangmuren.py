"""
Downslope-hazard delineation pipeline (Auslösungsgebiet + Auslaufstreifen).

1. Optionally resample the DTM and recompute slope/aspect from it (this
   folds terrace-like riser+tread pairs into one cumulative slope value
   per coarse cell, and keeps memory use tractable on large rasters).
2. Threshold slope into a steep-area mask, optionally bridging small
   downslope gaps (terrace treads) before polygonizing.
3. Polygonize -> dissolve -> simplify -> close gaps -> drop holes ->
   filter by area and elevation range. Simplifying right after dissolve
   (gdal.Polygonize output has ~1 vertex per boundary pixel-step) is
   what keeps the gap-close buffer(d).buffer(-d) affordable; gap-closing
   itself has to happen before the strip length in step 4 is computed,
   since it depends on the *final* polygon shape, not the raw
   pre-dissolve fragments.
4. For each surviving polygon, derive a downslope strip length
   (ratio * downslope extent, capped at MAX_STRIP_DISTANCE_M) and walk
   outward from the polygon boundary along its local aspect direction,
   never stepping uphill, to build the Auslaufstreifen strip mask.
5. Polygonize/dissolve/hole-drop/area-filter the strip mask the same
   way, then write both categories into one output vector file.

Every step below has its own ENABLE_* flag. Disabling a step always
bypasses the checkpoint shortcut for that step -- even if
SKIP_EXISTING_STEPS=True and a checkpoint already exists -- and, where
a pass-through makes sense, quietly carries the previous stage's
result forward unchanged. A few steps have no meaningful pass-through
(thresholding, polygonizing the steep mask, writing the final output);
disabling one of those stops the script early instead.

Checkpointing: every vector-producing step writes a small GeoPackage to
LOCAL_SCRATCH_DIR; raster steps write a GeoTIFF. With
SKIP_EXISTING_STEPS = True, a step whose checkpoint already exists is
loaded from disk instead of recomputed. Use --clean <step> [<step> ...]
(or --clean all) to force specific steps -- and everything downstream
of them -- back to a clean state before running.

Machine/project selection: SYSTEM is auto-detected from the OS
(Windows -> "jaeckli", anything else -> "mac") so the same script runs
unmodified on the remote machine and your laptop; override with
--system/--project if needed. This uses argparse's parse_known_args(),
so running the script cell-by-cell in a notebook/interactive window
(where sys.argv holds the kernel's own arguments) still works and just
falls back to auto-detection.

Terrace note: two independent mechanisms reconnect terrace-broken
slopes -- (a) recomputing slope/aspect from a coarsened DTM (see
ENABLE_RESAMPLE_DTM/ENABLE_RECOMPUTE_SLOPE), and (b) directional
bridging (ENABLE_BRIDGING). Toggle them independently to A/B test.

Memory note: only the DTM is resampled directly; slope/aspect are
recomputed from it. Neighbour lookups use cheap array shifts
(shift_array) instead of full-tile index arrays, to avoid MemoryErrors
on large rasters -- lower TILE_ROWS further if you still hit one.

Requirements:
    conda install -c conda-forge gdal numpy scipy tqdm geopandas shapely pandas
"""

# %%
# ----------------------------------------------------------------------
# 0. IMPORT LIBRARIES
# ----------------------------------------------------------------------

import os
import sys
import glob
import json
import shutil
import logging
import platform
import argparse
import numpy as np
import pandas as pd
import geopandas as gpd
import matplotlib.pyplot as plt
import cmcrameri as cmc
from itertools import islice
from osgeo import gdal, ogr, osr
from scipy.ndimage import binary_erosion
from shapely import wkb as shapely_wkb
from shapely.geometry import Polygon, MultiPolygon
from shapely.ops import unary_union
from tqdm import tqdm

try:
    from shapely.validation import make_valid as _shapely_make_valid
except ImportError:  # shapely < 2.0
    def _shapely_make_valid(geom):
        return geom.buffer(0)

gdal.UseExceptions()
ogr.UseExceptions()

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-7s  %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("downslope_strip")

# %%
# ----------------------------------------------------------------------
# 1. CONFIGURATION
# ----------------------------------------------------------------------

PROJECT_DIRS = {
    "Greifensee": {"name": "241023 Revision GK Greifensee", "suffix": "Greifensee"},
    "ZSR": {"name": "260036 Revison GK rechtes Zürichseeufer", "suffix": "ZSR"},
}

# Every checkpoint file, in pipeline order, keyed by the step name used
# with --clean. Cleaning a step also cleans everything after it, since
# downstream checkpoints would otherwise be stale.
def _step_order(paths):
    return [
        ("resample_dtm", [paths["RESAMPLED_DTM_TIF"]]),
        ("recompute_slope", [paths["RESAMPLED_SLOPE_TIF"]]),
        ("recompute_aspect", [paths["RESAMPLED_ASPECT_TIF"]]),
        ("threshold", [paths["STEEP_MASK_RAW_TIF"]]),
        ("bridge", [paths["STEEP_MASK_BRIDGED_TIF"], paths["BRIDGE_LENGTH_TIF"]]),
        ("polygonize_steep", [paths["CKPT_STEEP_RAW"]]),
        ("dissolve_steep", [paths["CKPT_STEEP_DISSOLVED"]]),
        ("simplify_steep", [paths["CKPT_STEEP_SIMPLIFIED"]]),
        ("gap_close", [paths["CKPT_STEEP_GAP_CLOSED"]]),
        ("remove_holes_steep", [paths["CKPT_STEEP_NO_HOLES"]]),
        ("area_filter", [paths["CKPT_STEEP_AREA_FILTERED"]]),
        ("elev_filter", [paths["CKPT_FINAL_AUSLOSUNG"]]),
        ("strip_length", [paths["CKPT_STRIP_LENGTHS"], paths["FILTERED_STEEP_LABEL_TIF"]]),
        ("strip_growth", [paths["STRIP_MASK_TIF"]]),
        ("polygonize_strip", [paths["CKPT_STRIP_RAW"]]),
        ("dissolve_strip", [paths["CKPT_STRIP_DISSOLVED"]]),
        ("remove_holes_strip", [paths["CKPT_STRIP_NO_HOLES"]]),
        ("strip_area_filter", [paths["CKPT_STRIP_FINAL"]]),
    ]


def _parse_cli_args():
    auto_system = "jaeckli" if platform.system() == "Windows" else "mac"
    parser = argparse.ArgumentParser(description="Downslope-hazard delineation pipeline")
    parser.add_argument("--system", choices=["jaeckli", "mac"], default=auto_system,
                         help="Which machine's paths to use (default: auto-detected from OS)")
    parser.add_argument("--project", choices=list(PROJECT_DIRS.keys()), default="ZSR",
                         help="Which project to run (default: ZSR)")
    step_names = [name for name, _ in _step_order({k: "" for k in [
        "RESAMPLED_DTM_TIF", "RESAMPLED_SLOPE_TIF", "RESAMPLED_ASPECT_TIF", "STEEP_MASK_RAW_TIF",
        "STEEP_MASK_BRIDGED_TIF", "BRIDGE_LENGTH_TIF", "CKPT_STEEP_RAW", "CKPT_STEEP_DISSOLVED",
        "CKPT_STEEP_SIMPLIFIED", "CKPT_STEEP_GAP_CLOSED", "CKPT_STEEP_NO_HOLES", "CKPT_STEEP_AREA_FILTERED",
        "CKPT_FINAL_AUSLOSUNG", "CKPT_STRIP_LENGTHS", "FILTERED_STEEP_LABEL_TIF", "STRIP_MASK_TIF",
        "CKPT_STRIP_RAW", "CKPT_STRIP_DISSOLVED", "CKPT_STRIP_NO_HOLES", "CKPT_STRIP_FINAL",
    ]})]
    parser.add_argument("--clean", nargs="*", choices=step_names + ["all"], default=[],
                         help="Delete these steps' checkpoints (and everything downstream of "
                              "them) before running, forcing a clean recompute.")
    args, _unknown = parser.parse_known_args()
    return args, auto_system

_cli_args, _auto_system = _parse_cli_args()
SYSTEM = _cli_args.system
PROJECT = _cli_args.project
log.info("SYSTEM=%s (auto-detected: %s), PROJECT=%s", SYSTEM, _auto_system, PROJECT)

_project_name = PROJECT_DIRS[PROJECT]["name"]
_suffix = PROJECT_DIRS[PROJECT]["suffix"]

JAECKLI_DIR = rf"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\{_project_name}"
MAC_DIR = rf"/Users/thomas/Documents/_Jaeckli/{_project_name}"

JAECKLI_LOCAL_SCRATCH_DIR = r"C:\Temp\downslope_strip_scratch"
MAC_LOCAL_SCRATCH_DIR = os.path.join(MAC_DIR, "downslope_strip_scratch")

# Toggle test mode
ENABLE_TEST_MODE = True
TEST_SUFFIX = "_TEST" if ENABLE_TEST_MODE else ""

PATHS = {
    "jaeckli": {
        "SLOPE_FILE": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{_suffix}_slope.tif"),
        "ASPECT_FILE": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{_suffix}_aspect.tif"),
        "ELEVATION_FILE": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{_suffix}.tif"),
        "OUTPUT_DIR": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster"),
        "TEST_SHAPEFILE": os.path.join(JAECKLI_DIR, "G_GIS", "3_Geometrie", "Test", "Test.shp"),
        "LOCAL_SCRATCH_DIR": JAECKLI_LOCAL_SCRATCH_DIR,
    },
    "mac": {
        "SLOPE_FILE": os.path.join(MAC_DIR, f"DTM_swissALTI3D_{_suffix}", f"DTM_swissALTI3D_{_suffix}_slope.tif"),
        "ASPECT_FILE": os.path.join(MAC_DIR, f"DTM_swissALTI3D_{_suffix}", f"DTM_swissALTI3D_{_suffix}_aspect.tif"),
        "ELEVATION_FILE": os.path.join(MAC_DIR, f"DTM_swissALTI3D_{_suffix}", f"DTM_swissALTI3D_{_suffix}.tif"),
        "OUTPUT_DIR": os.path.join(MAC_DIR, f"Hangmuren_{_suffix}"),
        "TEST_SHAPEFILE": os.path.join(MAC_DIR, "Test", "Test.shp"),
        "LOCAL_SCRATCH_DIR": MAC_LOCAL_SCRATCH_DIR,
    },
}

SLOPE_FILE = PATHS[SYSTEM]["SLOPE_FILE"]
ASPECT_FILE = PATHS[SYSTEM]["ASPECT_FILE"]
ELEVATION_FILE = PATHS[SYSTEM]["ELEVATION_FILE"]

OUTPUT_TYPE = "gpkg"   # "gpkg" (recommended) or "shp"
output_dir = PATHS[SYSTEM]["OUTPUT_DIR"]
OUTPUT_VECTOR = os.path.join(output_dir, f"Hangmuren_{_suffix}.{OUTPUT_TYPE}")

LOCAL_SCRATCH_DIR = PATHS[SYSTEM]["LOCAL_SCRATCH_DIR"]
LOCAL_OUTPUT_VECTOR = os.path.join(LOCAL_SCRATCH_DIR, f"Hangmuren_{_suffix}.{OUTPUT_TYPE}")

CKPT_PATHS = {
    "RESAMPLED_DTM_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"resampled_dtm{TEST_SUFFIX}.tif"),
    "RESAMPLED_SLOPE_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"resampled_slope{TEST_SUFFIX}.tif"),
    "RESAMPLED_ASPECT_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"resampled_aspect{TEST_SUFFIX}.tif"),
    "STEEP_MASK_RAW_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"steep_mask_raw{TEST_SUFFIX}.tif"),
    "STEEP_MASK_BRIDGED_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"steep_mask_bridged{TEST_SUFFIX}.tif"),
    "BRIDGE_LENGTH_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"steep_bridge_length_m{TEST_SUFFIX}.tif"),
    "CKPT_STEEP_RAW": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_01_raw{TEST_SUFFIX}.gpkg"),
    "CKPT_STEEP_DISSOLVED": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_02_dissolved{TEST_SUFFIX}.gpkg"),
    "CKPT_STEEP_SIMPLIFIED": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_02b_simplified{TEST_SUFFIX}.gpkg"),
    "CKPT_STEEP_GAP_CLOSED": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_03_gap_closed{TEST_SUFFIX}.gpkg"),
    "CKPT_STEEP_NO_HOLES": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_04_no_holes{TEST_SUFFIX}.gpkg"),
    "CKPT_STEEP_AREA_FILTERED": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_05_area_filtered{TEST_SUFFIX}.gpkg"),
    "CKPT_FINAL_AUSLOSUNG": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_06_final_auslosung{TEST_SUFFIX}.gpkg"),
    "FILTERED_STEEP_LABEL_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"steep_label_filtered{TEST_SUFFIX}.tif"),
    "CKPT_STRIP_LENGTHS": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_00_lengths{TEST_SUFFIX}.gpkg"),
    "STRIP_MASK_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"strip_mask{TEST_SUFFIX}.tif"),
    "CKPT_STRIP_RAW": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_01_raw{TEST_SUFFIX}.gpkg"),
    "CKPT_STRIP_DISSOLVED": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_02_dissolved{TEST_SUFFIX}.gpkg"),
    "CKPT_STRIP_NO_HOLES": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_03_no_holes{TEST_SUFFIX}.gpkg"),
    "CKPT_STRIP_FINAL": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_04_final{TEST_SUFFIX}.gpkg"),
}
globals().update(CKPT_PATHS)  # also expose as plain module-level names, e.g. STEEP_MASK_RAW_TIF

RUN_MANIFEST_JSON = os.path.join(LOCAL_SCRATCH_DIR, f"run_manifest{TEST_SUFFIX}.json")

os.makedirs(LOCAL_SCRATCH_DIR, exist_ok=True)

# --- global switches, set the same way as any other toggle below ------
# With SKIP_EXISTING_STEPS off, every step recomputes from scratch,
# ignoring any checkpoint files sitting in LOCAL_SCRATCH_DIR. Per-step
# ENABLE_* flags always take priority over this switch.
SKIP_EXISTING_STEPS = False

# Force these steps -- and everything downstream of them -- back to a
# clean state before running, e.g. CLEAN_STEPS = ["threshold"] or
# CLEAN_STEPS = ["all"]. This is read (and acted on) every run, so set
# it back to [] once you're done, the same way you'd flip any other
# toggle off again. Running from the command line, --clean does the
# same thing and is merged in on top of whatever's set here.
CLEAN_STEPS = []

_valid_step_names = [name for name, _ in _step_order(CKPT_PATHS)] + ["all"]
_unknown_clean_steps = [s for s in CLEAN_STEPS if s not in _valid_step_names]
if _unknown_clean_steps:
    sys.exit(f"CLEAN_STEPS contains unknown step name(s): {_unknown_clean_steps}. "
              f"Valid names: {_valid_step_names}")

_steps_to_clean = sorted(set(CLEAN_STEPS) | set(_cli_args.clean))
if _steps_to_clean:
    ordered_steps = _step_order(CKPT_PATHS)
    step_index = {name: i for i, (name, _) in enumerate(ordered_steps)}
    to_clean_from = 0 if "all" in _steps_to_clean else min(step_index[s] for s in _steps_to_clean)
    removed = []
    for name, paths in ordered_steps[to_clean_from:]:
        for p in paths:
            if os.path.exists(p):
                os.remove(p)
                removed.append(p)
    log.info("Cleaning requested (%s) -> removed %d checkpoint file(s) from step '%s' onward: %s",
             _steps_to_clean, len(removed), ordered_steps[to_clean_from][0], removed)

# --- pipeline step toggles --------------------------------------------
# Disabling a step always skips its own computation, regardless of
# SKIP_EXISTING_STEPS or whether a checkpoint for it exists. Most
# toggles then pass the previous stage's result straight through.
# Steps marked "required" have no sensible pass-through and stop the
# script if turned off.
ENABLE_RESAMPLE_DTM = True        # resample DTM to TARGET_RESOLUTION_M
ENABLE_RECOMPUTE_SLOPE = True     # recompute slope from the active DTM
ENABLE_RECOMPUTE_ASPECT = True    # recompute aspect from the active DTM
ENABLE_THRESHOLD = True           # required -- slope > SLOPE_THRESHOLD_DEG mask
ENABLE_BRIDGING = False           # bridge small downslope gaps (terraces)
ENABLE_POLYGONIZE_STEEP = True    # required -- polygonize the steep mask
ENABLE_DISSOLVE_STEEP = True      # dissolve steep polygons together
ENABLE_GAP_CLOSE = True           # close small gaps between steep polygons
ENABLE_REMOVE_HOLES_STEEP = True  # drop interior rings from steep polygons
ENABLE_AREA_FILTER = True         # drop polygons smaller than MIN_POLYGON_AREA_M2
ENABLE_ELEV_FILTER = True         # drop polygons flatter than MIN_ELEV_DIFF_M
ENABLE_STRIP_LENGTH = True        # per-polygon strip length (else: everyone gets MAX_STRIP_DISTANCE_M)
ENABLE_STRIP_GROWTH = True        # grow the downslope Auslaufstreifen mask
ENABLE_POLYGONIZE_STRIP = True    # polygonize the strip mask
ENABLE_DISSOLVE_STRIP = True      # dissolve strip polygons together
ENABLE_REMOVE_HOLES_STRIP = True  # drop interior rings from strip polygons
ENABLE_STRIP_AREA_FILTER = True   # drop tiny strip fragments
ENABLE_COMBINE_OUTPUT = True      # required -- write the combined output vector
ENABLE_MOVE_TO_OUTPUT = True      # move scratch output to OUTPUT_VECTOR
ENABLE_SIMPLIFY_STEEP = True      # simplify dissolved steep polygons before gap-closing

# --- parameters ---------------------------------------------------------
TARGET_RESOLUTION_M = 2.0
SLOPE_THRESHOLD_DEG = 25.0

# BRIDGE_SEARCH_DISTANCE_M is the max distance searched. A single search
# at this distance is a superset of any shorter search, so per bridge we
# just record how far it actually had to reach (BRIDGE_LENGTH_TIF) rather
# than running multiple fixed distances. BRIDGE_CONFIDENT_DISTANCE_M is
# only a QA/visualization split for that length raster.
BRIDGE_SEARCH_DISTANCE_M = 6.0
BRIDGE_CONFIDENT_DISTANCE_M = 3.0

MIN_POLYGON_AREA_M2 = 500.0
MIN_ELEV_DIFF_M = 5.0

# Simplification tolerance (map units) applied to dissolved steep
# polygons before gap-closing -- gdal.Polygonize output has ~1 vertex
# per boundary pixel-step, and buffer(d).buffer(-d) (gap-closing) scales
# with vertex count, so this is what actually keeps gap-closing cheap.
# Placed after dissolve (not before) so there's only one boundary per
# merged blob to simplify, rather than risking slivers between
# independently-simplified raw polygons that used to share an edge.
SIMPLIFY_TOLERANCE_M = 5.0

# Symmetric buffer-close distance for gaps between steep polygons (any
# direction) -- a general safety net, independent of BRIDGE_SEARCH_DISTANCE_M.
GAP_CLOSE_DISTANCE_M = 5.0

# Auslaufstreifen length = min(STRIP_LENGTH_RATIO * downslope_extent_m, MAX_STRIP_DISTANCE_M)
STRIP_LENGTH_RATIO = 0.5
MAX_STRIP_DISTANCE_M = 20.0

TILE_ROWS = 1024   # tile height in pixels; memory per tile scales ~ TILE_ROWS * x_size

_config_for_manifest = {}
log.info("Configuration:")
for var in [
    "SYSTEM", "PROJECT", "SLOPE_FILE", "ASPECT_FILE", "ELEVATION_FILE",
    "OUTPUT_VECTOR", "LOCAL_SCRATCH_DIR", "SKIP_EXISTING_STEPS",
    "ENABLE_RESAMPLE_DTM", "ENABLE_RECOMPUTE_SLOPE", "ENABLE_RECOMPUTE_ASPECT",
    "ENABLE_THRESHOLD", "ENABLE_BRIDGING", "ENABLE_POLYGONIZE_STEEP",
    "ENABLE_DISSOLVE_STEEP", "ENABLE_SIMPLIFY_STEEP", "ENABLE_GAP_CLOSE", "ENABLE_REMOVE_HOLES_STEEP",
    "ENABLE_AREA_FILTER", "ENABLE_ELEV_FILTER", "ENABLE_STRIP_LENGTH",
    "ENABLE_STRIP_GROWTH", "ENABLE_POLYGONIZE_STRIP", "ENABLE_DISSOLVE_STRIP",
    "ENABLE_REMOVE_HOLES_STRIP", "ENABLE_STRIP_AREA_FILTER",
    "ENABLE_COMBINE_OUTPUT", "ENABLE_MOVE_TO_OUTPUT",
    "TARGET_RESOLUTION_M", "SLOPE_THRESHOLD_DEG", "BRIDGE_SEARCH_DISTANCE_M",
    "MIN_POLYGON_AREA_M2", "MIN_ELEV_DIFF_M", "SIMPLIFY_TOLERANCE_M", "GAP_CLOSE_DISTANCE_M",
    "STRIP_LENGTH_RATIO", "MAX_STRIP_DISTANCE_M", "TILE_ROWS",
]:
    value = globals()[var]
    log.info("  %s = %s", var, value)
    _config_for_manifest[var] = value

# In-memory record of what each step produced, written to
# RUN_MANIFEST_JSON at the very end for reproducibility/diagnostics.
run_manifest = {"config": _config_for_manifest, "steps": {}}


def record(step_name, **kwargs):
    run_manifest["steps"][step_name] = kwargs


# %%
# ----------------------------------------------------------------------
# 2. CHECKPOINT INFRASTRUCTURE (shared by every step below)
# ----------------------------------------------------------------------

def step_done(enabled, *paths):
    """True only if this step is enabled AND SKIP_EXISTING_STEPS is on
    AND every one of its checkpoint paths already exists -- i.e. it's
    safe to load the cached result instead of recomputing. A disabled
    step always returns False here, which is what makes the ENABLE_*
    flag override the checkpoint system: the step then falls through to
    its own pass-through/compute branch instead of being loaded as-is."""
    return enabled and SKIP_EXISTING_STEPS and all(os.path.exists(p) for p in paths)


def require_step(enabled, step_name):
    """Some steps have no sensible pass-through. Stop the script early
    rather than continuing with an empty/undefined result."""
    if not enabled:
        sys.exit(f"{step_name} is disabled but has no pass-through -- enable it to continue.")


def ogr_to_shapely(ogr_geom):
    return shapely_wkb.loads(bytes(ogr_geom.ExportToWkb()))


def shapely_to_ogr(geom):
    return ogr.CreateGeometryFromWkb(geom.wkb)


def save_vector_checkpoint(path, geoms, attrs_list=None):
    """Save shapely geometries (+ optional per-feature attribute dicts)
    to a single-layer GeoPackage at path, always overwriting."""
    if os.path.exists(path):
        os.remove(path)
    if not geoms:
        # geopandas needs at least a schema; write an empty layer via OGR.
        driver = ogr.GetDriverByName("GPKG")
        ds = driver.CreateDataSource(path)
        ds.CreateLayer("data", srs=srs, geom_type=ogr.wkbMultiPolygon)
        ds = None
        log.info("  Saved checkpoint: %s (0 features)", path)
        return
    df = pd.DataFrame(attrs_list) if attrs_list else pd.DataFrame(index=range(len(geoms)))
    gdf = gpd.GeoDataFrame(df, geometry=list(geoms), crs=projection)
    gdf.to_file(path, driver="GPKG")
    log.info("  Saved checkpoint: %s (%d features)", path, len(geoms))


def load_vector_checkpoint(path):
    """Load shapely geometries + attributes from a GeoPackage checkpoint.
    Returns (geoms, attrs_list); attrs_list holds a dict per feature."""
    gdf = gpd.read_file(path)
    geoms = list(gdf.geometry)
    attrs_list = gdf.drop(columns="geometry").to_dict("records")
    log.info("  Loaded checkpoint: %s (%d features)", path, len(geoms))
    return geoms, attrs_list

def visualize_result(raster_path, vector_path, title=None):
    ds = gdal.Open(raster_path)
    arr = ds.GetRasterBand(1).ReadAsArray()

    # Compute raster extent from geotransform
    gt = ds.GetGeoTransform()
    extent = (
        gt[0],
        gt[0] + ds.RasterXSize * gt[1],
        gt[3] + ds.RasterYSize * gt[5],
        gt[3]
    )

    fig, ax = plt.subplots(figsize=(8, 6))

    # Plot raster in real-world coordinates
    ax.imshow(arr, cmap="Blues", extent=extent)

    # Plot polygons
    if vector_path:
        if not isinstance(vector_path, list):
            vector_path = [vector_path]

        colours = plt.get_cmap("cmc.batlow")(np.linspace(0, 1, len(vector_path)))

        for colour, path in zip(colours, vector_path):
            if os.path.exists(path):
                gdf = gpd.read_file(path)
                gdf.plot(ax=ax, edgecolor=colour, facecolor="none", linewidth=1.5)

    if title:
        plt.title(title)

    plt.show()

# %%
# ----------------------------------------------------------------------
# 3. STEPS 1-3 -- resample the DTM and recompute slope/aspect from it.
#    Each of the three has its own toggle; disabling one just falls
#    back to the corresponding native input raster.
# ----------------------------------------------------------------------

def resample_raster(src_path, out_path, resample_alg, target_res_m):
    if os.path.exists(out_path):
        os.remove(out_path)
    warp_options = gdal.WarpOptions(
        xRes=target_res_m, yRes=target_res_m, resampleAlg=resample_alg,
        format="GTiff", creationOptions=["COMPRESS=LZW", "TILED=YES"],
    )
    ds = gdal.Warp(out_path, src_path, options=warp_options)
    if ds is None:
        raise RuntimeError(f"gdal.Warp failed for {src_path} -> {out_path}")
    ds = None


def derive_from_dtm(dtm_path, out_path, processing, computeEdges=False):
    if os.path.exists(out_path):
        os.remove(out_path)
    ds = gdal.DEMProcessing(out_path, dtm_path, processing, computeEdges=computeEdges)
    if ds is None:
        raise RuntimeError(f"gdal.DEMProcessing('{processing}') failed for {dtm_path} -> {out_path}")
    ds = None


# STEP 1: resample DTM
if not ENABLE_RESAMPLE_DTM:
    log.info("STEP 1: disabled -- using native DTM.")
    active_dtm_path = ELEVATION_FILE
elif step_done(True, RESAMPLED_DTM_TIF):
    log.info("STEP 1: checkpoint found -- reusing resampled DTM.")
    active_dtm_path = RESAMPLED_DTM_TIF
else:
    log.info("STEP 1: resampling DTM to %s m (bilinear)...", TARGET_RESOLUTION_M)

    if ENABLE_TEST_MODE:
        # Mask raster to the test polygon first, so resampling is fast and memory-cheap
        test_gdf = gpd.read_file(PATHS[SYSTEM]["TEST_SHAPEFILE"])
        gdal.Warp(
            ELEVATION_FILE.replace(".tif", "_TEST.tif"),
            ELEVATION_FILE,
            cutlineDSName=PATHS[SYSTEM]["TEST_SHAPEFILE"],
            cropToCutline=True,
            dstAlpha=True
        )
        ELEVATION_FILE = ELEVATION_FILE.replace(".tif", "_TEST.tif")

    resample_raster(ELEVATION_FILE, RESAMPLED_DTM_TIF, gdal.GRA_Bilinear, TARGET_RESOLUTION_M)
    active_dtm_path = RESAMPLED_DTM_TIF

    if ENABLE_TEST_MODE:
        # Quick visual check of the resampled slope raster in a notebook/interactive window
        visualize_result(active_dtm_path, None, title="Recomputed Slope Raster")

# STEP 2: recompute slope from the active DTM
if not ENABLE_RECOMPUTE_SLOPE:
    log.info("STEP 2: disabled -- using native slope raster.")
    active_slope_path = SLOPE_FILE
elif step_done(True, RESAMPLED_SLOPE_TIF):
    log.info("STEP 2: checkpoint found -- reusing recomputed slope.")
    active_slope_path = RESAMPLED_SLOPE_TIF
else:
    log.info("STEP 2: recomputing slope from the active DTM...")
    derive_from_dtm(active_dtm_path, RESAMPLED_SLOPE_TIF, "slope")
    active_slope_path = RESAMPLED_SLOPE_TIF

    if ENABLE_TEST_MODE:
        # Quick visual check of the resampled slope raster in a notebook/interactive window
        visualize_result(active_slope_path, None, title="Recomputed Slope Raster")

# STEP 3: recompute aspect from the active DTM
if not ENABLE_RECOMPUTE_ASPECT:
    log.info("STEP 3: disabled -- using native aspect raster.")
    active_aspect_path = ASPECT_FILE
elif step_done(True, RESAMPLED_ASPECT_TIF):
    log.info("STEP 3: checkpoint found -- reusing recomputed aspect.")
    active_aspect_path = RESAMPLED_ASPECT_TIF
else:
    log.info("STEP 3: recomputing aspect from the active DTM...")
    derive_from_dtm(active_dtm_path, RESAMPLED_ASPECT_TIF, "aspect")
    active_aspect_path = RESAMPLED_ASPECT_TIF

    if ENABLE_TEST_MODE:
        # Quick visual check of the resampled slope raster in a notebook/interactive window
        visualize_result(active_aspect_path, None, title="Recomputed Aspect Raster")

dtm_ds = gdal.Open(active_dtm_path)
slope_ds = gdal.Open(active_slope_path)
aspect_ds = gdal.Open(active_aspect_path)

def assert_rasters_aligned(datasets, tolerance=1e-6):
    """Guard against silently mixing rasters on different grids (e.g.
    native slope/aspect alongside a resampled DTM with recompute
    disabled) -- a misalignment here would otherwise just produce
    subtly wrong zonal stats and strip walks with no error at all."""
    names = list(datasets.keys())
    ref_ds = datasets[names[0]]
    ref_size = (ref_ds.RasterXSize, ref_ds.RasterYSize)
    ref_gt = ref_ds.GetGeoTransform()
    for name in names[1:]:
        ds = datasets[name]
        size = (ds.RasterXSize, ds.RasterYSize)
        if size != ref_size:
            raise RuntimeError(f"Raster size mismatch: {names[0]}={ref_size} vs {name}={size}")
        gt = ds.GetGeoTransform()
        if any(abs(a - b) > tolerance for a, b in zip(gt, ref_gt)):
            raise RuntimeError(f"Raster geotransform mismatch: {names[0]}={ref_gt} vs {name}={gt}")
    log.info("Raster alignment check passed for: %s", ", ".join(names))


assert_rasters_aligned({"dtm": dtm_ds, "slope": slope_ds, "aspect": aspect_ds})

geotransform = slope_ds.GetGeoTransform()
projection = slope_ds.GetProjection()
pixel_size_x = geotransform[1]
pixel_size_y = abs(geotransform[5])
log.info("Pixel size (x, y): %s, %s", pixel_size_x, pixel_size_y)

x_size = slope_ds.RasterXSize
y_size = slope_ds.RasterYSize
log.info("Raster size: %s x %s", x_size, y_size)

slope_band = slope_ds.GetRasterBand(1)
aspect_band = aspect_ds.GetRasterBand(1)
dtm_band = dtm_ds.GetRasterBand(1)
dtm_nodata = dtm_band.GetNoDataValue()
aspect_nodata = aspect_band.GetNoDataValue()
slope_nodata = slope_band.GetNoDataValue()

avg_pixel_size = (pixel_size_x + pixel_size_y) / 2.0
GLOBAL_MAX_STEPS = int(np.ceil(MAX_STRIP_DISTANCE_M / avg_pixel_size))
MARGIN = GLOBAL_MAX_STEPS + 1
log.info("Global max steps: %d (%.2f m/pixel) -> margin: %d px", GLOBAL_MAX_STEPS, avg_pixel_size, MARGIN)

srs = osr.SpatialReference()
srs.ImportFromWkt(projection)

tile_starts = list(range(0, y_size, TILE_ROWS))

# %%
# ----------------------------------------------------------------------
# 4. Shared directional walker used by both the bridging step and the
#    strip-growth step -- both step outward one pixel at a time in the
#    local aspect direction, stop on out-of-bounds/uphill/nodata, and
#    otherwise differ only in what happens at each successful step.
# ----------------------------------------------------------------------

DIRECTIONS = {
    0: (-1, 0), 1: (-1, 1), 2: (0, 1), 3: (1, 1),
    4: (1, 0), 5: (1, -1), 6: (0, -1), 7: (-1, -1),
}
DIR_ROW = np.array([DIRECTIONS[i][0] for i in range(8)], dtype=np.int8)
DIR_COL = np.array([DIRECTIONS[i][1] for i in range(8)], dtype=np.int8)

gtiff_driver = gdal.GetDriverByName("GTiff")


def create_mask_raster(path, x_size, y_size, geotransform, projection, dtype=gdal.GDT_Byte):
    if os.path.exists(path):
        os.remove(path)
    ds = gtiff_driver.Create(path, x_size, y_size, 1, dtype, options=["COMPRESS=LZW", "TILED=YES"])
    ds.SetGeoTransform(geotransform)
    ds.SetProjection(projection)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(0)
    band.Fill(0)
    ds.FlushCache()
    return ds


def aspect_to_direction_index(aspect_deg_array):
    return (np.round(aspect_deg_array / 45.0).astype(np.int32) % 8).astype(np.int8)


def shift_array(arr, d_row, d_col, fill_value=False):
    """arr shifted by (d_row, d_col) via slicing only -- no index arrays,
    so this stays cheap regardless of tile size."""
    out = np.full_like(arr, fill_value)
    src_row_start, src_row_end = max(0, -d_row), arr.shape[0] - max(0, d_row)
    dst_row_start, dst_row_end = max(0, d_row), arr.shape[0] - max(0, -d_row)
    src_col_start, src_col_end = max(0, -d_col), arr.shape[1] - max(0, d_col)
    dst_col_start, dst_col_end = max(0, d_col), arr.shape[1] - max(0, -d_col)
    if src_row_end <= src_row_start or src_col_end <= src_col_start:
        return out
    out[dst_row_start:dst_row_end, dst_col_start:dst_col_end] = \
        arr[src_row_start:src_row_end, src_col_start:src_col_end]
    return out


def neighbour_in_own_direction(value_mask, direction_indices):
    """value_mask looked up at each pixel's own downslope neighbour, via
    8 cheap boolean-array shifts instead of full-tile index arrays."""
    result = np.zeros(value_mask.shape, dtype=bool)
    for d in range(8):
        shifted = shift_array(value_mask, int(DIR_ROW[d]), int(DIR_COL[d]), fill_value=False)
        dmask = direction_indices == d
        if np.any(dmask):
            result[dmask] = shifted[dmask]
    return result


def walk_downslope(start_rows, start_cols, direction_indices, dtm_tile, tile_y_size, x_size,
                    max_steps, on_advance, initial_active=None):
    """Step outward from (start_rows, start_cols) one pixel at a time
    along each walk's own direction_indices, for up to max_steps steps.
    A walk stops on its own once it would leave the tile or step uphill
    (or onto nodata elevation).

    on_advance(step, idx, next_rows, next_cols, next_elev) is called
    once per step with the walks that successfully advanced this step
    (idx are positions into the original start_rows/start_cols arrays).
    It should apply its own side effects (write to an output mask,
    record history, etc.) and return a boolean mask, aligned with idx,
    marking which of those walks should stop *after* this step (e.g.
    reached a target, exhausted a per-walk step budget). Return None if
    nothing should stop early beyond the generic bounds/uphill checks.
    """
    current_rows = start_rows.copy()
    current_cols = start_cols.copy()
    current_elev = dtm_tile[current_rows, current_cols].copy()
    active = np.ones(len(start_rows), dtype=bool) if initial_active is None else initial_active.copy()

    for step in range(max_steps):
        if not np.any(active):
            break
        idx_active = np.where(active)[0]

        d_rows = DIR_ROW[direction_indices[idx_active]].astype(np.int32)
        d_cols = DIR_COL[direction_indices[idx_active]].astype(np.int32)
        next_rows = current_rows[idx_active] + d_rows
        next_cols = current_cols[idx_active] + d_cols

        in_bounds = (next_rows >= 0) & (next_rows < tile_y_size) & (next_cols >= 0) & (next_cols < x_size)
        active[idx_active[~in_bounds]] = False

        valid_idx = idx_active[in_bounds]
        valid_next_rows = next_rows[in_bounds]
        valid_next_cols = next_cols[in_bounds]

        next_elev = dtm_tile[valid_next_rows, valid_next_cols]
        prev_elev = current_elev[valid_idx]
        going_uphill_or_nodata = (next_elev > prev_elev) | np.isnan(next_elev)
        active[valid_idx[going_uphill_or_nodata]] = False

        ok_mask = ~going_uphill_or_nodata
        ok_idx = valid_idx[ok_mask]
        ok_next_rows = valid_next_rows[ok_mask]
        ok_next_cols = valid_next_cols[ok_mask]
        ok_next_elev = next_elev[ok_mask]

        stop_now_mask = on_advance(step, ok_idx, ok_next_rows, ok_next_cols, ok_next_elev)

        current_rows[ok_idx] = ok_next_rows
        current_cols[ok_idx] = ok_next_cols
        current_elev[ok_idx] = ok_next_elev
        if stop_now_mask is not None and np.any(stop_now_mask):
            active[ok_idx[stop_now_mask]] = False

# %%
# ----------------------------------------------------------------------
# 5. STEP 4 -- threshold slope into the raw steep mask (required).
#    Checkpoint: STEEP_MASK_RAW_TIF.
# ----------------------------------------------------------------------

require_step(ENABLE_THRESHOLD, "STEP 4 (threshold)")

if step_done(True, STEEP_MASK_RAW_TIF):
    log.info("STEP 4: checkpoint found -- reusing raw steep mask.")
else:
    log.info("STEP 4: thresholding slope > %s deg...", SLOPE_THRESHOLD_DEG)
    mask_ds = create_mask_raster(STEEP_MASK_RAW_TIF, x_size, y_size, geotransform, projection)
    mask_band = mask_ds.GetRasterBand(1)
    total_steep = 0
    for tile_start in tqdm(tile_starts, desc="Thresholding"):
        core_rows = min(TILE_ROWS, y_size - tile_start)
        slope_tile = slope_band.ReadAsArray(0, tile_start, x_size, core_rows).astype(np.float32)
        steep_tile = slope_tile > SLOPE_THRESHOLD_DEG
        mask_band.WriteArray(steep_tile.astype(np.uint8), 0, tile_start)
        total_steep += int(np.sum(steep_tile))
    mask_band.FlushCache()
    mask_ds = None
    log.info("Total steep pixels: %d", total_steep)
    record("threshold", steep_pixels=total_steep)

    if ENABLE_TEST_MODE:
        # Quick visual check of the raw steep mask in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, None, title="Raw Steep Mask")

# %%
# ----------------------------------------------------------------------
# 6. STEP 5 -- bridge small downslope gaps (terrace treads) in the raw
#    steep mask. Checkpoint: STEEP_MASK_BRIDGED_TIF (+ BRIDGE_LENGTH_TIF).
# ----------------------------------------------------------------------

def bridge_steep_mask(input_mask_path, output_mask_path, length_tif_path, bridge_distance_m):
    """Read a binary steep mask and, from every steep pixel whose
    downslope neighbour isn't steep, walk downslope up to
    bridge_distance_m; a steep pixel reached again within that distance
    gets every crossed pixel added as a bridge. Returns
    (total_steep, total_bridge)."""
    bridge_max_steps = int(np.ceil(bridge_distance_m / avg_pixel_size))
    bridge_margin = bridge_max_steps + 1
    log.info("  bridge distance = %s m -> %d steps, margin = %d px", bridge_distance_m, bridge_max_steps, bridge_margin)

    in_ds = gdal.Open(input_mask_path)
    in_band = in_ds.GetRasterBand(1)
    out_ds = create_mask_raster(output_mask_path, x_size, y_size, geotransform, projection)
    out_band = out_ds.GetRasterBand(1)
    length_ds = create_mask_raster(length_tif_path, x_size, y_size, geotransform, projection, dtype=gdal.GDT_Float32)
    length_band = length_ds.GetRasterBand(1)

    total_steep = 0
    total_bridge = 0

    for tile_start in tqdm(tile_starts, desc="Bridging"):
        core_rows = min(TILE_ROWS, y_size - tile_start)
        read_row_start = max(0, tile_start - bridge_margin)
        read_row_end = min(y_size, tile_start + core_rows + bridge_margin)
        read_row_count = read_row_end - read_row_start
        core_offset = tile_start - read_row_start
        tile_y_size = read_row_count

        steep_tile_mask = in_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(bool)
        bridge_tile_mask = np.zeros_like(steep_tile_mask, dtype=bool)
        bridge_length_tile = np.zeros(steep_tile_mask.shape, dtype=np.float32)

        if np.any(steep_tile_mask):
            aspect_tile = aspect_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
            dtm_tile = dtm_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)

            direction_indices_full = aspect_to_direction_index(aspect_tile)
            del aspect_tile
            next_is_steep_full = neighbour_in_own_direction(steep_tile_mask, direction_indices_full)

            edge_candidate_mask = steep_tile_mask & (~next_is_steep_full)
            del next_is_steep_full
            boundary_rows, boundary_cols = np.where(edge_candidate_mask)
            del edge_candidate_mask
            boundary_rows = boundary_rows.astype(np.int32)
            boundary_cols = boundary_cols.astype(np.int32)

            if len(boundary_rows) > 0:
                direction_indices_at_start = direction_indices_full[boundary_rows, boundary_cols]

                n_starts = len(boundary_rows)
                history_rows = -np.ones((bridge_max_steps, n_starts), dtype=np.int32)
                history_cols = -np.ones((bridge_max_steps, n_starts), dtype=np.int32)

                def on_advance(step, idx, next_rows, next_cols, next_elev):
                    next_is_steep_now = steep_tile_mask[next_rows, next_cols]

                    success_idx = idx[next_is_steep_now]
                    if len(success_idx) > 0:
                        reach_m = (step + 1) * avg_pixel_size
                        for s in range(step):
                            rr = history_rows[s, success_idx]
                            cc = history_cols[s, success_idx]
                            has_hist = rr >= 0
                            if np.any(has_hist):
                                bridge_tile_mask[rr[has_hist], cc[has_hist]] = True
                                bridge_length_tile[rr[has_hist], cc[has_hist]] = np.maximum(
                                    bridge_length_tile[rr[has_hist], cc[has_hist]], reach_m
                                )

                    continue_mask = ~next_is_steep_now
                    continue_idx = idx[continue_mask]
                    history_rows[step, continue_idx] = next_rows[continue_mask]
                    history_cols[step, continue_idx] = next_cols[continue_mask]

                    return next_is_steep_now  # stop walks that just reconnected

                walk_downslope(
                    boundary_rows, boundary_cols, direction_indices_at_start,
                    dtm_tile, tile_y_size, x_size, bridge_max_steps, on_advance,
                )

            del dtm_tile, direction_indices_full

        bridged_tile_mask = steep_tile_mask | bridge_tile_mask
        core_steep = bridged_tile_mask[core_offset:core_offset + core_rows, :]
        core_bridge_only = bridge_tile_mask[core_offset:core_offset + core_rows, :]
        core_length = bridge_length_tile[core_offset:core_offset + core_rows, :]

        out_band.WriteArray(core_steep.astype(np.uint8), 0, tile_start)
        length_band.WriteArray(core_length, 0, tile_start)
        total_steep += int(np.sum(core_steep))
        total_bridge += int(np.sum(core_bridge_only))

    out_band.FlushCache()
    length_band.FlushCache()
    out_ds = None
    length_ds = None
    in_ds = None
    return total_steep, total_bridge


if not ENABLE_BRIDGING:
    log.info("STEP 5: disabled -- steep mask carried forward without bridging.")
    steep_mask_path = STEEP_MASK_RAW_TIF
elif step_done(True, STEEP_MASK_BRIDGED_TIF, BRIDGE_LENGTH_TIF):
    log.info("STEP 5: checkpoint found -- reusing bridged steep mask.")
    steep_mask_path = STEEP_MASK_BRIDGED_TIF
else:
    log.info("STEP 5: bridging small downslope gaps...")
    total_steep, total_bridge = bridge_steep_mask(
        STEEP_MASK_RAW_TIF, STEEP_MASK_BRIDGED_TIF, BRIDGE_LENGTH_TIF, BRIDGE_SEARCH_DISTANCE_M
    )
    log.info("Total steep pixels after bridging: %d | bridge-fill pixels: %d", total_steep, total_bridge)
    log.info("Bridge length raster: %s (classify at %s m to see confident vs. long-reach bridges).",
             BRIDGE_LENGTH_TIF, BRIDGE_CONFIDENT_DISTANCE_M)
    record("bridge", steep_pixels=total_steep, bridge_pixels=total_bridge)
    steep_mask_path = STEEP_MASK_BRIDGED_TIF

# %%
# ----------------------------------------------------------------------
# 7. Vector helpers shared by the steep-area and strip polygon
#    pipelines. Geometric algebra (dissolve/buffer/holes/split) uses
#    shapely; anything that needs a raster (polygonize, zonal reads,
#    burning ids) still goes through GDAL/OGR.
# ----------------------------------------------------------------------

def polygonize_mask_to_geoms(mask_tif_path):
    """Polygonize a binary mask (gdal.Polygonize) and return shapely
    geometries for the value==1 features (dropping the background)."""
    mask_ds = gdal.Open(mask_tif_path)
    mask_band = mask_ds.GetRasterBand(1)

    mem_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp")
    mem_layer = mem_ds.CreateLayer("temp", srs=srs, geom_type=ogr.wkbMultiPolygon)
    mem_layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))

    log.info("  Running gdal.Polygonize on %s...", os.path.basename(mask_tif_path))
    gdal.Polygonize(mask_band, mask_band, mem_layer, 0, [], callback=None)
    log.info("  Raw feature count: %d", mem_layer.GetFeatureCount())

    mem_layer.SetAttributeFilter("value = 1")
    geoms = [ogr_to_shapely(feat.GetGeometryRef()) for feat in mem_layer]
    mem_layer.SetAttributeFilter(None)

    mem_ds = None
    mask_ds = None
    return geoms


def dissolve_geoms(geoms):
    """Union any mix of Polygon/MultiPolygon shapely geometries."""
    return unary_union(geoms)


def make_valid(geom):
    return geom if geom.is_valid else _shapely_make_valid(geom)


def remove_holes(geom):
    """Drop all interior rings from a Polygon or MultiPolygon."""
    if geom.geom_type == "Polygon":
        return Polygon(geom.exterior)
    elif geom.geom_type == "MultiPolygon":
        return MultiPolygon([Polygon(p.exterior) for p in geom.geoms])
    return geom


def split_into_parts(geom):
    """Split a (Multi)Polygon into a list of Polygon geometries."""
    if geom.is_empty:
        return []
    if geom.geom_type == "MultiPolygon":
        return list(geom.geoms)
    if geom.geom_type == "Polygon":
        return [geom]
    return [geom]


def dissolve_and_split(geoms):
    return split_into_parts(make_valid(dissolve_geoms(geoms)))


def collect_vertices(geom):
    """Flatten all vertex coordinates out of a Polygon/MultiPolygon."""
    coords = []
    if geom.geom_type == "Polygon":
        coords.extend(geom.exterior.coords)
        for interior in geom.interiors:
            coords.extend(interior.coords)
    elif geom.geom_type == "MultiPolygon":
        for part in geom.geoms:
            coords.extend(collect_vertices(part))
    return coords

# %%
# ----------------------------------------------------------------------
# 8. STEP 6 -- polygonize the steep mask (required). Checkpoint: CKPT_STEEP_RAW.
# ----------------------------------------------------------------------

require_step(ENABLE_POLYGONIZE_STEEP, "STEP 6 (polygonize steep mask)")

if step_done(True, CKPT_STEEP_RAW):
    log.info("STEP 6: checkpoint found -- loading raw steep polygons.")
    steep_geoms_raw, _ = load_vector_checkpoint(CKPT_STEEP_RAW)
else:
    log.info("STEP 6: polygonizing steep areas (Auslösungsgebiet candidates)...")
    steep_geoms_raw = polygonize_mask_to_geoms(steep_mask_path)
    log.info("Candidate polygons: %d", len(steep_geoms_raw))
    save_vector_checkpoint(CKPT_STEEP_RAW, steep_geoms_raw)
    record("polygonize_steep", count=len(steep_geoms_raw))

    if ENABLE_TEST_MODE:
        # Quick visual check of the raw steep mask in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_RAW, title="Raw Steep Mask")
        # fig, ax = plt.subplots(figsize=(8, 6))
        # gdf = gpd.read_file(CKPT_STEEP_RAW)
        # gdf.plot(ax=ax, edgecolor="red", facecolor="none")
        # # plt.title("Raw Steep Polygons")
        # plt.show()
# %%
# ----------------------------------------------------------------------
# 9. STEP 7 -- dissolve steep polygons together. Checkpoint: CKPT_STEEP_DISSOLVED.
# ----------------------------------------------------------------------

if step_done(ENABLE_DISSOLVE_STEEP, CKPT_STEEP_DISSOLVED):
    log.info("STEP 7: checkpoint found -- loading dissolved steep polygons.")
    steep_geoms_dissolved, _ = load_vector_checkpoint(CKPT_STEEP_DISSOLVED)
else:
    if ENABLE_DISSOLVE_STEEP:
        log.info("STEP 7: dissolving steep polygons...")
        steep_geoms_dissolved = dissolve_and_split(steep_geoms_raw)
    else:
        log.info("STEP 7: disabled -- polygons carried forward unmerged.")
        steep_geoms_dissolved = steep_geoms_raw
    log.info("Polygon count: %d", len(steep_geoms_dissolved))
    save_vector_checkpoint(CKPT_STEEP_DISSOLVED, steep_geoms_dissolved)
    record("dissolve_steep", count=len(steep_geoms_dissolved))

    if ENABLE_TEST_MODE:
        # Quick visual check of the dissolved steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_DISSOLVED, title="Dissolved Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 9b. STEP 7B -- simplify the dissolved steep polygons. Placed after
#     dissolve (not before) so there's only one boundary per merged
#     blob to simplify -- simplifying the raw per-pixel polygons
#     independently, then dissolving, risks tiny slivers at seams that
#     used to be exactly-shared edges. This is what actually keeps
#     gap-closing (next step) cheap: gdal.Polygonize output has ~1
#     vertex per boundary pixel-step, and buffer(d).buffer(-d) scales
#     with vertex count. Checkpoint: CKPT_STEEP_SIMPLIFIED.
# ----------------------------------------------------------------------

if step_done(ENABLE_SIMPLIFY_STEEP, CKPT_STEEP_SIMPLIFIED):
    log.info("STEP 7B: checkpoint found -- loading simplified steep polygons.")
    steep_geoms_simplified, _ = load_vector_checkpoint(CKPT_STEEP_SIMPLIFIED)
else:
    if ENABLE_SIMPLIFY_STEEP:
        log.info("STEP 7B: simplifying with tolerance %s m...", SIMPLIFY_TOLERANCE_M)
        before_vertices = sum(len(collect_vertices(g)) for g in steep_geoms_dissolved)
        steep_geoms_simplified = [
            make_valid(g.simplify(SIMPLIFY_TOLERANCE_M, preserve_topology=True)) for g in steep_geoms_dissolved
        ]
        steep_geoms_simplified = [gg for g in steep_geoms_simplified for gg in split_into_parts(g)]
        after_vertices = sum(len(collect_vertices(g)) for g in steep_geoms_simplified)
        log.info("Vertices: %d -> %d (%.0f%% reduction)", before_vertices, after_vertices,
                 100 * (1 - after_vertices / max(before_vertices, 1)))
    else:
        log.info("STEP 7B: disabled -- polygons carried forward unsimplified.")
        steep_geoms_simplified = steep_geoms_dissolved
        before_vertices = after_vertices = sum(len(collect_vertices(g)) for g in steep_geoms_simplified)
    save_vector_checkpoint(CKPT_STEEP_SIMPLIFIED, steep_geoms_simplified)
    record("simplify_steep", count=len(steep_geoms_simplified), vertices_before=before_vertices, vertices_after=after_vertices)

    if ENABLE_TEST_MODE:
        # Quick visual check of the simplified steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_SIMPLIFIED, title="Simplified Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 10. STEP 8 -- close small gaps between steep polygons (symmetric
#     buffer-close). Checkpoint: CKPT_STEEP_GAP_CLOSED.
# ----------------------------------------------------------------------

if step_done(ENABLE_GAP_CLOSE, CKPT_STEEP_GAP_CLOSED):
    log.info("STEP 8: checkpoint found -- loading gap-closed steep polygons.")
    steep_geoms_gap_closed, _ = load_vector_checkpoint(CKPT_STEEP_GAP_CLOSED)
else:
    if ENABLE_GAP_CLOSE:
        log.info("STEP 8: closing gaps <= %s m...", GAP_CLOSE_DISTANCE_M)
        union = dissolve_geoms(steep_geoms_simplified)  # re-union regardless of step 7/7B's toggles
        d = GAP_CLOSE_DISTANCE_M / 2.0
        buffered = make_valid(union.buffer(d).buffer(-d))
        steep_geoms_gap_closed = split_into_parts(buffered)
    else:
        log.info("STEP 8: disabled -- polygons carried forward unchanged.")
        steep_geoms_gap_closed = steep_geoms_simplified
    log.info("Polygon count: %d", len(steep_geoms_gap_closed))
    save_vector_checkpoint(CKPT_STEEP_GAP_CLOSED, steep_geoms_gap_closed)
    record("gap_close", count=len(steep_geoms_gap_closed))

    if ENABLE_TEST_MODE:
        # Quick visual check of the gap-closed steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_GAP_CLOSED, title="Gap-Closed Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 11. STEP 9 -- drop interior rings (holes). Has to happen before the
#     strip-length calculation (step 12), since that depends on the
#     *final* polygon shape. Checkpoint: CKPT_STEEP_NO_HOLES.
# ----------------------------------------------------------------------

if step_done(ENABLE_REMOVE_HOLES_STEEP, CKPT_STEEP_NO_HOLES):
    log.info("STEP 9: checkpoint found -- loading hole-free steep polygons.")
    steep_geoms_final_shape, _ = load_vector_checkpoint(CKPT_STEEP_NO_HOLES)
else:
    if ENABLE_REMOVE_HOLES_STEEP:
        log.info("STEP 9: removing holes...")
        steep_geoms_final_shape = [remove_holes(g) for g in steep_geoms_gap_closed]
    else:
        log.info("STEP 9: disabled -- holes left as-is.")
        steep_geoms_final_shape = steep_geoms_gap_closed
    save_vector_checkpoint(CKPT_STEEP_NO_HOLES, steep_geoms_final_shape)
    record("remove_holes_steep", count=len(steep_geoms_final_shape))

    if ENABLE_TEST_MODE:
        # Quick visual check of the hole-free steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_NO_HOLES, title="Hole-Free Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 12. STEP 10 -- filter by minimum area. Checkpoint: CKPT_STEEP_AREA_FILTERED.
# ----------------------------------------------------------------------

if step_done(ENABLE_AREA_FILTER, CKPT_STEEP_AREA_FILTERED):
    log.info("STEP 10: checkpoint found -- loading area-filtered polygons.")
    area_survivors, _ = load_vector_checkpoint(CKPT_STEEP_AREA_FILTERED)
else:
    if ENABLE_AREA_FILTER:
        area_survivors = [p for p in steep_geoms_final_shape if p.area >= MIN_POLYGON_AREA_M2]
        log.info("STEP 10: removed %d polygons smaller than %s m^2",
                 len(steep_geoms_final_shape) - len(area_survivors), MIN_POLYGON_AREA_M2)
    else:
        log.info("STEP 10: disabled -- no area filtering applied.")
        area_survivors = steep_geoms_final_shape
    log.info("Remaining: %d", len(area_survivors))
    save_vector_checkpoint(CKPT_STEEP_AREA_FILTERED, area_survivors)
    record("area_filter", count=len(area_survivors))

    if ENABLE_TEST_MODE:
        # Quick visual check of the area-filtered steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_AREA_FILTERED, title="Area-Filtered Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 13. STEP 11 -- filter by minimum elevation range and assign poly_id
#     (ids are assigned either way; only the filtering is optional).
#     Checkpoint: CKPT_FINAL_AUSLOSUNG (field: poly_id).
# ----------------------------------------------------------------------

def polygon_pixel_window(geom, ds_x_size, ds_y_size, geotransform, pad=1):
    """Bounding pixel window (+pad) of geom's envelope, clipped to the
    raster extent, plus that sub-window's own geotransform."""
    minx, miny, maxx, maxy = geom.bounds
    origin_x, pixel_w, _, origin_y, _, pixel_h = geotransform

    col_min = max(int(np.floor((minx - origin_x) / pixel_w)) - pad, 0)
    row_min = max(int(np.floor((maxy - origin_y) / pixel_h)) - pad, 0)
    col_max = min(int(np.ceil((maxx - origin_x) / pixel_w)) + pad, ds_x_size)
    row_max = min(int(np.ceil((miny - origin_y) / pixel_h)) + pad, ds_y_size)

    width, height = col_max - col_min, row_max - row_min
    if width <= 0 or height <= 0:
        return None

    sub_geotransform = (origin_x + col_min * pixel_w, pixel_w, 0, origin_y + row_min * pixel_h, 0, pixel_h)
    return col_min, row_min, width, height, sub_geotransform


def rasterize_polygon_mask(geom, width, height, sub_geotransform):
    mask_ds = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(sub_geotransform)
    mask_ds.SetProjection(projection)

    mem_vec_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp_poly")
    mem_vec_layer = mem_vec_ds.CreateLayer("temp_poly", srs=srs, geom_type=ogr.wkbMultiPolygon)
    feat = ogr.Feature(mem_vec_layer.GetLayerDefn())
    feat.SetGeometry(shapely_to_ogr(geom))
    mem_vec_layer.CreateFeature(feat)

    gdal.RasterizeLayer(mask_ds, [1], mem_vec_layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    mask_arr = mask_ds.GetRasterBand(1).ReadAsArray()
    mask_ds = None
    mem_vec_ds = None
    return mask_arr


def polygon_zonal_values(geom, band, x_size, y_size, geotransform, nodata):
    """Pixel values of band covered by geom, read from a small
    bounding-box window (not the full raster)."""
    window = polygon_pixel_window(geom, x_size, y_size, geotransform)
    if window is None:
        return None
    col_min, row_min, width, height, sub_geotransform = window
    mask_arr = rasterize_polygon_mask(geom, width, height, sub_geotransform)
    sub = band.ReadAsArray(col_min, row_min, width, height).astype(np.float32)

    valid = mask_arr == 1
    if nodata is not None:
        valid &= sub != nodata
    valid &= ~np.isnan(sub)
    if not np.any(valid):
        return None
    return sub[valid]


if step_done(True, CKPT_FINAL_AUSLOSUNG):
    log.info("STEP 11: checkpoint found -- loading final Auslösungsgebiet polygons.")
    final_auslosung_geoms, final_auslosung_attrs = load_vector_checkpoint(CKPT_FINAL_AUSLOSUNG)
else:
    log.info("STEP 11: assigning poly_id%s...", " and filtering by elevation range" if ENABLE_ELEV_FILTER else "")
    final_auslosung_geoms, final_auslosung_attrs = [], []
    next_poly_id = 1
    removed_flat = 0
    for part in tqdm(area_survivors, desc="Elevation range"):
        if ENABLE_ELEV_FILTER:
            vals = polygon_zonal_values(part, dtm_band, x_size, y_size, geotransform, dtm_nodata)
            elev_range = None if vals is None else float(np.max(vals) - np.min(vals))
            if elev_range is None or elev_range < MIN_ELEV_DIFF_M:
                removed_flat += 1
                continue
        final_auslosung_geoms.append(part)
        final_auslosung_attrs.append({"poly_id": next_poly_id})
        next_poly_id += 1

    if ENABLE_ELEV_FILTER:
        log.info("Removed %d polygons with elevation range < %s m", removed_flat, MIN_ELEV_DIFF_M)
    log.info("Final Auslösungsgebiet polygons: %d", len(final_auslosung_geoms))
    save_vector_checkpoint(CKPT_FINAL_AUSLOSUNG, final_auslosung_geoms, final_auslosung_attrs)
    record("elev_filter", count=len(final_auslosung_geoms), removed=removed_flat)

    if ENABLE_TEST_MODE:
        # Quick visual check of the final Auslösungsgebiet polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_FINAL_AUSLOSUNG, title="Final Auslösungsgebiet Polygons")
# %%
# ----------------------------------------------------------------------
# 14. STEP 12 -- per polygon: downslope extent -> strip length -> walk
#     step budget, and a label raster (poly_id per pixel) for step 13.
#     If ENABLE_STRIP_LENGTH is off, every polygon gets the full
#     MAX_STRIP_DISTANCE_M budget instead of its own downslope-extent-
#     based length. Checkpoint: CKPT_STRIP_LENGTHS (+ FILTERED_STEEP_LABEL_TIF).
# ----------------------------------------------------------------------

def polygon_downslope_length_m(geom, aspect_band, x_size, y_size, geotransform, nodata):
    """Circular-mean aspect of geom's pixels, and how far geom's own
    vertices span when projected onto that direction."""
    vals = polygon_zonal_values(geom, aspect_band, x_size, y_size, geotransform, nodata)
    if vals is None:
        return None
    aspect_rad = np.radians(vals)
    mean_aspect_rad = np.arctan2(np.mean(np.sin(aspect_rad)), np.mean(np.cos(aspect_rad)))
    ux, uy = np.sin(mean_aspect_rad), np.cos(mean_aspect_rad)  # 0=N, 90=E

    coords = collect_vertices(geom)
    if not coords:
        return None
    xs = np.array([c[0] for c in coords])
    ys = np.array([c[1] for c in coords])
    proj = xs * ux + ys * uy
    return float(proj.max() - proj.min())


def rasterize_polygons_with_ids(geoms, poly_ids, path):
    """Rasterize polygons, burning each one's poly_id into an Int32
    raster -- the label raster step 13's walk uses to look up each
    boundary pixel's own step budget."""
    label_ds = create_mask_raster(path, x_size, y_size, geotransform, projection, dtype=gdal.GDT_Int32)
    mem_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp_label")
    mem_layer = mem_ds.CreateLayer("temp_label", srs=srs, geom_type=ogr.wkbMultiPolygon)
    mem_layer.CreateField(ogr.FieldDefn("poly_id", ogr.OFTInteger))
    for geom, pid in zip(geoms, poly_ids):
        feat = ogr.Feature(mem_layer.GetLayerDefn())
        feat.SetGeometry(shapely_to_ogr(geom))
        feat.SetField("poly_id", int(pid))
        mem_layer.CreateFeature(feat)
        feat = None
    gdal.RasterizeLayer(label_ds, [1], mem_layer, options=["ATTRIBUTE=poly_id"])
    label_ds.GetRasterBand(1).FlushCache()
    label_ds = None
    mem_ds = None


if not ENABLE_STRIP_GROWTH:
    log.info("STEP 12: skipped -- strip growth (step 13) is disabled, no strip length needed.")
    max_steps_by_poly_id = {}
elif step_done(True, CKPT_STRIP_LENGTHS, FILTERED_STEEP_LABEL_TIF):
    log.info("STEP 12: checkpoint found -- loading per-polygon strip lengths.")
    _, strip_length_attrs = load_vector_checkpoint(CKPT_STRIP_LENGTHS)
    max_steps_by_poly_id = {a["poly_id"]: a["strip_steps"] for a in strip_length_attrs}
else:
    log.info("STEP 12: computing per-polygon strip length%s...",
              "" if ENABLE_STRIP_LENGTH else " (disabled -- using MAX_STRIP_DISTANCE_M for everyone)")
    strip_length_attrs = []
    max_steps_by_poly_id = {}

    for geom, attrs in tqdm(list(zip(final_auslosung_geoms, final_auslosung_attrs)), desc="Strip length"):
        poly_id = attrs["poly_id"]
        if ENABLE_STRIP_LENGTH:
            downslope_len_m = polygon_downslope_length_m(geom, aspect_band, x_size, y_size, geotransform, aspect_nodata)
            slope_vals = polygon_zonal_values(geom, slope_band, x_size, y_size, geotransform, slope_nodata)
            mean_slope = float(np.mean(slope_vals)) if slope_vals is not None else None
            strip_len_m = 0.0 if downslope_len_m is None else min(STRIP_LENGTH_RATIO * downslope_len_m, MAX_STRIP_DISTANCE_M)
        else:
            mean_slope = None
            strip_len_m = MAX_STRIP_DISTANCE_M

        steps = min(int(np.ceil(strip_len_m / avg_pixel_size)), GLOBAL_MAX_STEPS)
        max_steps_by_poly_id[poly_id] = steps
        strip_length_attrs.append({
            "poly_id": poly_id,
            "slope_avg": mean_slope if mean_slope is not None else -1.0,
            "strip_steps": steps,
        })

    log.info("Strip step counts -- min: %d, max: %d",
             min(max_steps_by_poly_id.values(), default=0), max(max_steps_by_poly_id.values(), default=0))
    save_vector_checkpoint(CKPT_STRIP_LENGTHS, final_auslosung_geoms, strip_length_attrs)
    poly_ids = [a["poly_id"] for a in final_auslosung_attrs]
    rasterize_polygons_with_ids(final_auslosung_geoms, poly_ids, FILTERED_STEEP_LABEL_TIF)
    record("strip_length", count=len(strip_length_attrs))

max_poly_id = max(max_steps_by_poly_id.keys()) if max_steps_by_poly_id else 0
max_steps_lookup = np.zeros(max_poly_id + 1, dtype=np.int32)
for pid, steps in max_steps_by_poly_id.items():
    max_steps_lookup[pid] = steps

# %%
# ----------------------------------------------------------------------
# 15. STEP 13 -- walk outward from the steep mask boundary to grow the
#     downslope strip mask (Auslaufstreifen), respecting each boundary
#     pixel's own per-polygon step budget. Checkpoint: STRIP_MASK_TIF.
# ----------------------------------------------------------------------

strip_mask_available = False

if not ENABLE_STRIP_GROWTH:
    log.info("STEP 13: disabled -- no Auslaufstreifen will be generated.")
elif step_done(True, STRIP_MASK_TIF):
    log.info("STEP 13: checkpoint found -- reusing strip mask.")
    strip_mask_available = True
else:
    log.info("STEP 13: growing the downslope strip mask...")
    label_ds = gdal.Open(FILTERED_STEEP_LABEL_TIF)
    label_band = label_ds.GetRasterBand(1)

    strip_mask_ds = create_mask_raster(STRIP_MASK_TIF, x_size, y_size, geotransform, projection)
    strip_mask_band = strip_mask_ds.GetRasterBand(1)
    total_strip = 0

    for tile_start in tqdm(tile_starts, desc="Growing downslope strip"):
        core_rows = min(TILE_ROWS, y_size - tile_start)
        read_row_start = max(0, tile_start - MARGIN)
        read_row_end = min(y_size, tile_start + core_rows + MARGIN)
        read_row_count = read_row_end - read_row_start
        core_offset = tile_start - read_row_start
        tile_y_size = read_row_count

        aspect_tile = aspect_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
        dtm_tile = dtm_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
        label_tile = label_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.int32)

        filtered_steep_tile = label_tile > 0
        strip_tile_mask = np.zeros_like(filtered_steep_tile, dtype=bool)

        if np.any(filtered_steep_tile):
            eroded = binary_erosion(filtered_steep_tile, structure=np.ones((3, 3)))
            boundary_mask = filtered_steep_tile & ~eroded
            del eroded
            boundary_rows, boundary_cols = np.where(boundary_mask)
            del boundary_mask
            boundary_rows = boundary_rows.astype(np.int32)
            boundary_cols = boundary_cols.astype(np.int32)

            if len(boundary_rows) > 0:
                boundary_poly_ids = label_tile[boundary_rows, boundary_cols]
                remaining_steps = max_steps_lookup[boundary_poly_ids].copy()
                direction_indices = aspect_to_direction_index(aspect_tile[boundary_rows, boundary_cols])

                def on_advance(step, idx, next_rows, next_cols, next_elev):
                    strip_tile_mask[next_rows, next_cols] = True
                    remaining_steps[idx] -= 1
                    return remaining_steps[idx] <= 0

                walk_downslope(
                    boundary_rows, boundary_cols, direction_indices, dtm_tile, tile_y_size, x_size,
                    GLOBAL_MAX_STEPS, on_advance, initial_active=remaining_steps > 0,
                )

        strip_tile_mask &= ~filtered_steep_tile
        core_strip = strip_tile_mask[core_offset:core_offset + core_rows, :]
        strip_mask_band.WriteArray(core_strip.astype(np.uint8), 0, tile_start)
        total_strip += int(np.sum(core_strip))

    strip_mask_band.FlushCache()
    strip_mask_ds = None
    label_ds = None
    log.info("Total strip pixels: %d", total_strip)
    record("strip_growth", strip_pixels=total_strip)
    strip_mask_available = True

# %%
# ----------------------------------------------------------------------
# 16. STEPS 14-17 -- polygonize / dissolve / drop holes / area-filter the
#     strip mask, mirroring steps 6-10. No gap-closing here -- that was
#     only needed upstream to feed the strip-length calculation.
#     Skipped entirely if step 13 produced no strip mask.
# ----------------------------------------------------------------------

if not strip_mask_available:
    final_strip_geoms = []
else:
    # STEP 14 -- polygonize
    if step_done(ENABLE_POLYGONIZE_STRIP, CKPT_STRIP_RAW):
        log.info("STEP 14: checkpoint found -- loading raw strip polygons.")
        strip_geoms_raw, _ = load_vector_checkpoint(CKPT_STRIP_RAW)
    else:
        if ENABLE_POLYGONIZE_STRIP:
            log.info("STEP 14: polygonizing downslope strip (Auslaufstreifen)...")
            strip_geoms_raw = polygonize_mask_to_geoms(STRIP_MASK_TIF)
        else:
            log.info("STEP 14: disabled -- no strip polygons produced.")
            strip_geoms_raw = []
        log.info("Raw strip polygons: %d", len(strip_geoms_raw))
        save_vector_checkpoint(CKPT_STRIP_RAW, strip_geoms_raw)
        record("polygonize_strip", count=len(strip_geoms_raw))

    # STEP 15 -- dissolve
    if step_done(ENABLE_DISSOLVE_STRIP, CKPT_STRIP_DISSOLVED):
        log.info("STEP 15: checkpoint found -- loading dissolved strip polygons.")
        strip_geoms_dissolved, _ = load_vector_checkpoint(CKPT_STRIP_DISSOLVED)
    else:
        if ENABLE_DISSOLVE_STRIP and strip_geoms_raw:
            log.info("STEP 15: dissolving strip polygons...")
            strip_geoms_dissolved = dissolve_and_split(strip_geoms_raw)
        else:
            log.info("STEP 15: disabled (or nothing to dissolve) -- carried forward unchanged.")
            strip_geoms_dissolved = strip_geoms_raw
        save_vector_checkpoint(CKPT_STRIP_DISSOLVED, strip_geoms_dissolved)
        record("dissolve_strip", count=len(strip_geoms_dissolved))

    # STEP 16 -- remove holes
    if step_done(ENABLE_REMOVE_HOLES_STRIP, CKPT_STRIP_NO_HOLES):
        log.info("STEP 16: checkpoint found -- loading hole-free strip polygons.")
        strip_geoms_no_holes, _ = load_vector_checkpoint(CKPT_STRIP_NO_HOLES)
    else:
        if ENABLE_REMOVE_HOLES_STRIP:
            log.info("STEP 16: removing holes...")
            strip_geoms_no_holes = [remove_holes(g) for g in strip_geoms_dissolved]
        else:
            log.info("STEP 16: disabled -- holes left as-is.")
            strip_geoms_no_holes = strip_geoms_dissolved
        save_vector_checkpoint(CKPT_STRIP_NO_HOLES, strip_geoms_no_holes)
        record("remove_holes_strip", count=len(strip_geoms_no_holes))

    # STEP 17 -- filter tiny fragments
    if step_done(ENABLE_STRIP_AREA_FILTER, CKPT_STRIP_FINAL):
        log.info("STEP 17: checkpoint found -- loading final strip polygons.")
        final_strip_geoms, _ = load_vector_checkpoint(CKPT_STRIP_FINAL)
    else:
        if ENABLE_STRIP_AREA_FILTER:
            final_strip_geoms = [p for p in strip_geoms_no_holes if p.area >= MIN_POLYGON_AREA_M2]
            log.info("STEP 17: removed %d tiny fragments.", len(strip_geoms_no_holes) - len(final_strip_geoms))
        else:
            log.info("STEP 17: disabled -- no area filtering applied.")
            final_strip_geoms = strip_geoms_no_holes
        log.info("Final Auslaufstreifen polygons: %d", len(final_strip_geoms))
        save_vector_checkpoint(CKPT_STRIP_FINAL, final_strip_geoms)
        record("strip_area_filter", count=len(final_strip_geoms))

    if ENABLE_TEST_MODE:
        # Quick visual check of the final Auslaufstreifen polygons in a notebook/interactive window
        visualize_result(STRIP_MASK_TIF, [CKPT_STRIP_FINAL, CKPT_FINAL_AUSLOSUNG], title="Final Auslaufstreifen Polygons")

# %%
# ----------------------------------------------------------------------
# 17. STEP 18 -- combine Auslösungsgebiet + Auslaufstreifen into the
#     final output vector (required).
# ----------------------------------------------------------------------

require_step(ENABLE_COMBINE_OUTPUT, "STEP 18 (combine output)")

# Reload fresh from disk so this step works whether upstream steps just
# ran or were loaded from checkpoint earlier in this run.
auslosung_geoms, auslosung_attrs = load_vector_checkpoint(CKPT_FINAL_AUSLOSUNG)
slope_avg_by_poly_id = {}
if os.path.exists(CKPT_STRIP_LENGTHS):
    _, strip_length_attrs_final = load_vector_checkpoint(CKPT_STRIP_LENGTHS)
    slope_avg_by_poly_id = {a["poly_id"]: a["slope_avg"] for a in strip_length_attrs_final}

strip_geoms_final = []
if os.path.exists(CKPT_STRIP_FINAL):
    strip_geoms_final, _ = load_vector_checkpoint(CKPT_STRIP_FINAL)
elif final_strip_geoms:
    strip_geoms_final = final_strip_geoms

records = []
geoms = []
for geom, attrs in zip(auslosung_geoms, auslosung_attrs):
    records.append({
        "value": 1,
        "Kategorie": "Auslösungsgebiet",
        "poly_id": attrs["poly_id"],
        "slope_avg": slope_avg_by_poly_id.get(attrs["poly_id"]),
    })
    geoms.append(geom)
for geom in strip_geoms_final:
    records.append({"value": 1, "Kategorie": "Auslaufstreifen", "poly_id": None, "slope_avg": None})
    geoms.append(geom)

if os.path.exists(LOCAL_OUTPUT_VECTOR):
    if OUTPUT_TYPE == "shp":
        ogr.GetDriverByName("ESRI Shapefile").DeleteDataSource(LOCAL_OUTPUT_VECTOR)
    else:
        os.remove(LOCAL_OUTPUT_VECTOR)
    log.info("Deleted existing local output: %s", LOCAL_OUTPUT_VECTOR)

output_gdf = gpd.GeoDataFrame(pd.DataFrame(records), geometry=geoms, crs=projection)
driver = "GPKG" if OUTPUT_TYPE == "gpkg" else "ESRI Shapefile"
output_gdf.to_file(LOCAL_OUTPUT_VECTOR, driver=driver, layer="steep_areas_and_strip" if OUTPUT_TYPE == "gpkg" else None)

log.info("Local file written: %s", LOCAL_OUTPUT_VECTOR)
log.info("Exists: %s", os.path.exists(LOCAL_OUTPUT_VECTOR))
record("combine_output", auslosung_count=len(auslosung_geoms), strip_count=len(strip_geoms_final))

# %%
# ----------------------------------------------------------------------
# 18. STEP 19 -- move the local scratch output to the final OUTPUT_VECTOR
#     location (only meaningful when the two differ, e.g. Jaeckli's fast
#     local scratch disk vs. the network share; on Mac they coincide).
# ----------------------------------------------------------------------

if not ENABLE_MOVE_TO_OUTPUT:
    log.info("STEP 19: disabled -- output left in local scratch dir: %s", LOCAL_OUTPUT_VECTOR)
else:
    local_base = os.path.splitext(LOCAL_OUTPUT_VECTOR)[0]
    network_base = os.path.splitext(OUTPUT_VECTOR)[0]

    if os.path.abspath(local_base) == os.path.abspath(network_base):
        log.info("STEP 19: scratch and final output are the same location -- nothing to move.")
    else:
        os.makedirs(os.path.dirname(OUTPUT_VECTOR), exist_ok=True)
        for local_file in glob.glob(local_base + ".*"):
            network_file = network_base + os.path.splitext(local_file)[1]
            shutil.move(local_file, network_file)
            log.info("Moved: %s -> %s", local_file, network_file)

    log.info("Final output at: %s", OUTPUT_VECTOR)
    log.info("Exists: %s", os.path.exists(OUTPUT_VECTOR))
    record("move_to_output", final_path=OUTPUT_VECTOR)

# %%
# ----------------------------------------------------------------------
# 19. Write the run manifest -- config used + per-step feature/pixel
#     counts -- for reproducibility and after-the-fact diagnostics.
# ----------------------------------------------------------------------

with open(RUN_MANIFEST_JSON, "w") as f:
    json.dump(run_manifest, f, indent=2, default=str)
log.info("Run manifest written: %s", RUN_MANIFEST_JSON)

# %%