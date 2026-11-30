"""
Downslope-hazard delineation pipeline (Ausloesungsgebiet + Auslaufstreifen).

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
5. Polygonize/dissolve/hole-drop/simplify-flush/area-filter the strip
   mask, then write both categories into one output vector file. The
   strip simplification is done "flush" to its Ausloesungsgebiet so no
   gap opens up between a runout strip and the steep area it belongs to.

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

Code layout: all reusable functions now live in two importable modules
next to this script -- dtm_utils.py (raster/vector/checkpoint helpers +
the directional walker + the bridging step) and geom_utils.py
(gap-closing and simplification). This file is just the orchestration.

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
import shutil
import logging
import platform
import argparse
import numpy as np
import pandas as pd
import geopandas as gpd
from osgeo import gdal, ogr
from scipy.ndimage import binary_erosion
from tqdm import tqdm

# Reusable helpers, moved out of this script. Import direction is one-way:
#   geom_utils <- raster_utils <- dtm_utils;  pipeline_utils is independent.
from geom_utils import (
    buffer_geoms, dissolve_polygons, simplify_polygons, close_gaps,
    simplify_flush_to_source, enclosed_gap_fills, remove_holes, count_vertices,
    close_gaps_to_perimeter,
)
from raster_utils import (
    resample_raster, create_mask_raster, mask_raster_by_reference,
    polygonize_mask_to_geoms, polygon_zonal_values, rasterize_polygons_with_ids,
    raster_footprint,
)
from dtm_utils import (
    build_terrain_context, derive_from_dtm,
    aspect_to_direction_index, walk_downslope,
    polygon_downslope_length_m, bridge_steep_mask,
)
from pipeline_utils import (
    step_done, require_step, new_manifest, record, save_manifest,
    save_vector_checkpoint, load_vector_checkpoint, visualize_result,
)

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
        ("elev_filter", [paths["CKPT_FINAL_AUSLOESUNG"]]),
        ("strip_length", [paths["CKPT_STRIP_LENGTHS"], paths["FILTERED_STEEP_LABEL_TIF"]]),
        ("strip_growth", [paths["STRIP_MASK_TIF"]]),
        ("polygonize_strip", [paths["CKPT_STRIP_RAW"]]),
        ("dissolve_strip", [paths["CKPT_STRIP_DISSOLVED"]]),
        ("remove_holes_strip", [paths["CKPT_STRIP_NO_HOLES"]]),
        ("simplify_strip", [paths["CKPT_STRIP_SIMPLIFIED"]]),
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
        "CKPT_FINAL_AUSLOESUNG", "CKPT_STRIP_LENGTHS", "FILTERED_STEEP_LABEL_TIF", "STRIP_MASK_TIF",
        "CKPT_STRIP_RAW", "CKPT_STRIP_DISSOLVED", "CKPT_STRIP_NO_HOLES", "CKPT_STRIP_SIMPLIFIED",
        "CKPT_STRIP_FINAL",
    ]})]
    parser.add_argument("--clean", nargs="*", choices=step_names + ["all"], default=[],
                         help="Delete these steps' checkpoints (and everything downstream of "
                              "them) before running, forcing a clean recompute.")
    args, _unknown = parser.parse_known_args()
    return args, auto_system

_cli_args, _auto_system = _parse_cli_args()
SYSTEM = _cli_args.system
# Set to None to honour --project; a string here pins the run to one project.
PROJECT_OVERRIDE = "Greifensee"
PROJECT = PROJECT_OVERRIDE or _cli_args.project
log.info("SYSTEM=%s (auto-detected: %s), PROJECT=%s", SYSTEM, _auto_system, PROJECT)

_project_name = PROJECT_DIRS[PROJECT]["name"]
_suffix = PROJECT_DIRS[PROJECT]["suffix"]

JAECKLI_DIR = rf"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\{_project_name}"
MAC_DIR = rf"/Users/thomas/Documents/_Jaeckli/{_project_name}"

JAECKLI_LOCAL_SCRATCH_DIR = r"C:\Temp\downslope_strip_scratch"
MAC_LOCAL_SCRATCH_DIR = os.path.join(MAC_DIR, "downslope_strip_scratch")

# Toggle test mode
ENABLE_TEST_MODE = False
TEST_SUFFIX = "_TEST" if ENABLE_TEST_MODE else ""

PATHS = {
    "jaeckli": {
        "PERIMETER_FILE": os.path.join(JAECKLI_DIR, "G_GIS", "3_Geometrie", f"Perimeter_{_suffix}.gpkg"),
        "SLOPE_FILE": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{_suffix}_slope.tif"),
        "ASPECT_FILE": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{_suffix}_aspect.tif"),
        "ELEVATION_FILE": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster", f"DTM_swissALTI3D_{_suffix}.tif"),
        "OUTPUT_DIR": os.path.join(JAECKLI_DIR, "G_GIS", "4_Raster"),
        "TEST_SHAPEFILE": os.path.join(JAECKLI_DIR, "G_GIS", "3_Geometrie", "Test", "Test.shp"),
        "LOCAL_SCRATCH_DIR": JAECKLI_LOCAL_SCRATCH_DIR,
    },
    "mac": {
        "PERIMETER_FILE": os.path.join(MAC_DIR, "Untersuchungsperimeter", f"Peri_ZSR.shp" if PROJECT == "ZSR" else f"Syn_Perimeter.shp"),
        "SLOPE_FILE": os.path.join(MAC_DIR, f"DTM_swissALTI3D", f"DTM_swissALTI3D_{_suffix}_slope.tif"),
        "ASPECT_FILE": os.path.join(MAC_DIR, f"DTM_swissALTI3D", f"DTM_swissALTI3D_{_suffix}_aspect.tif"),
        "ELEVATION_FILE": os.path.join(MAC_DIR, f"DTM_swissALTI3D", f"DTM_swissALTI3D_{_suffix}.tif"),
        "OUTPUT_DIR": os.path.join(MAC_DIR, f"Hangmuren_{_suffix}"),
        "TEST_SHAPEFILE": os.path.join(MAC_DIR, "Test", "Test.shp"),
        "LOCAL_SCRATCH_DIR": MAC_LOCAL_SCRATCH_DIR,
    },
}
SLOPE_FILE = PATHS[SYSTEM]["SLOPE_FILE"]
ASPECT_FILE = PATHS[SYSTEM]["ASPECT_FILE"]
ELEVATION_FILE = PATHS[SYSTEM]["ELEVATION_FILE"]
PERIMETER_FILE = PATHS[SYSTEM]["PERIMETER_FILE"]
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
    "CKPT_FINAL_AUSLOESUNG": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_steep_06_final_ausloesung{TEST_SUFFIX}.gpkg"),
    "FILTERED_STEEP_LABEL_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"steep_label_filtered{TEST_SUFFIX}.tif"),
    "CKPT_STRIP_LENGTHS": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_00_lengths{TEST_SUFFIX}.gpkg"),
    "STRIP_MASK_TIF": os.path.join(LOCAL_SCRATCH_DIR, f"strip_mask{TEST_SUFFIX}.tif"),
    "CKPT_STRIP_RAW": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_01_raw{TEST_SUFFIX}.gpkg"),
    "CKPT_STRIP_DISSOLVED": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_02_dissolved{TEST_SUFFIX}.gpkg"),
    "CKPT_STRIP_NO_HOLES": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_03_no_holes{TEST_SUFFIX}.gpkg"),
    "CKPT_STRIP_SIMPLIFIED": os.path.join(LOCAL_SCRATCH_DIR, f"checkpoint_strip_03b_simplified{TEST_SUFFIX}.gpkg"),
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
ENABLE_FILL_ENCLOSED = True       # fill any strip polygons fully enclosed by steep polygons (optional, but recommended)
ENABLE_SIMPLIFY_STRIP = True      # simplify strip polygons, kept flush to their Ausloesungsgebiet
ENABLE_STRIP_AREA_FILTER = True   # drop tiny strip fragments
ENABLE_PERIMETER_GAP_CLOSE = True # close slivers between polygons and the perimeter edge
ENABLE_COMBINE_OUTPUT = True      # required -- write the combined output vector
ENABLE_MOVE_TO_OUTPUT = True      # move scratch output to OUTPUT_VECTOR
ENABLE_SIMPLIFY_STEEP = True      # simplify dissolved steep polygons before gap-closing

# --- parameters ---------------------------------------------------------
TARGET_RESOLUTION_M = 2.0
SLOPE_THRESHOLD_DEG = 25.0

POLYGON_BUFFER_DISTANCE_M = 2.0  # buffer polygons by this much before simplification (negative = inward)

# BRIDGE_SEARCH_DISTANCE_M is the max distance searched. A single search
# at this distance is a superset of any shorter search, so per bridge we
# just record how far it actually had to reach (BRIDGE_LENGTH_TIF) rather
# than running multiple fixed distances. BRIDGE_CONFIDENT_DISTANCE_M is
# only a QA/visualization split for that length raster.
BRIDGE_SEARCH_DISTANCE_M = 6.0
BRIDGE_CONFIDENT_DISTANCE_M = 3.0

MIN_POLYGON_AREA_M2 = 200.0
MIN_LENGTH = 10.0
MIN_WIDTH = 10.0

# Simplification tolerance (map units) applied to dissolved steep
# polygons before gap-closing -- gdal.Polygonize output has ~1 vertex
# per boundary pixel-step, and buffer(d).buffer(-d) (gap-closing) scales
# with vertex count, so this is what actually keeps gap-closing cheap.
# Placed after dissolve (not before) so there's only one boundary per
# merged blob to simplify, rather than risking slivers between
# independently-simplified raw polygons that used to share an edge.
SIMPLIFY_TOLERANCE_M = 5.0
SPIKE_MIN_WIDTH = 2.0

# Symmetric buffer-close distance for gaps between steep polygons (any
# direction) -- a general safety net, independent of BRIDGE_SEARCH_DISTANCE_M.
GAP_CLOSE_DISTANCE_M = 5.0

# Perimeter gap-closing. The perimeter is the study-area boundary: either
# an explicit vector file, or (PERIMETER_FILE = None) the valid-data
# footprint of the active DTM, which is what the raster was clipped to.
# Slivers narrower than GAP_CLOSE_DISTANCE_M between a polygon and that
# boundary are merged into the polygon -- the same tolerance, and the same
# semantics, as the polygon-to-polygon close in step 8.
PERIMETER_FOOTPRINT_RES_M = 10.0   # coarsen the DTM mask before tracing the footprint
PERIMETER_SIMPLIFY_M = 2.0         # thin the traced footprint outline

# Runout-strip (Auslaufstreifen) simplification. STRIP_SIMPLIFY_TOLERANCE_M
# is the Douglas-Peucker tolerance for the strip outline; simplifying the
# strip on its own could pull its boundary away from the steep area it
# grew from, so the strip is re-attached flush to its Ausloesungsgebiet
# afterwards and STRIP_GAP_CLOSE_DISTANCE_M closes any residual sliver
# (see geom_utils.simplify_flush_to_source). Keep the gap-close >= the
# simplify tolerance so a boundary that moves by up to the tolerance is
# reliably re-closed.
STRIP_SIMPLIFY_TOLERANCE_M = 5.0
STRIP_GAP_CLOSE_DISTANCE_M = 5.0

# Auslaufstreifen length = min(STRIP_LENGTH_RATIO * downslope_extent_m, MAX_STRIP_DISTANCE_M)
STRIP_LENGTH_RATIO = 0.5
MAX_STRIP_DISTANCE_M = 10.0

TILE_ROWS = 1024   # tile height in pixels; memory per tile scales ~ TILE_ROWS * x_size

_config_for_manifest = {}
log.info("Configuration:")
for var in [
    "SYSTEM", "PROJECT", "PERIMETER_FILE", "SLOPE_FILE", "ASPECT_FILE", "ELEVATION_FILE",
    "OUTPUT_VECTOR", "LOCAL_SCRATCH_DIR", "SKIP_EXISTING_STEPS",
    "ENABLE_RESAMPLE_DTM", "ENABLE_RECOMPUTE_SLOPE", "ENABLE_RECOMPUTE_ASPECT",
    "ENABLE_THRESHOLD", "ENABLE_BRIDGING", "ENABLE_POLYGONIZE_STEEP",
    "ENABLE_DISSOLVE_STEEP", "ENABLE_SIMPLIFY_STEEP", "ENABLE_GAP_CLOSE", "ENABLE_REMOVE_HOLES_STEEP",
    "ENABLE_AREA_FILTER", "ENABLE_ELEV_FILTER", "ENABLE_STRIP_LENGTH",
    "ENABLE_STRIP_GROWTH", "ENABLE_POLYGONIZE_STRIP", "ENABLE_DISSOLVE_STRIP",
    "ENABLE_REMOVE_HOLES_STRIP", "ENABLE_SIMPLIFY_STRIP", "ENABLE_STRIP_AREA_FILTER",
    "ENABLE_COMBINE_OUTPUT", "ENABLE_MOVE_TO_OUTPUT",
    "TARGET_RESOLUTION_M", "SLOPE_THRESHOLD_DEG", "BRIDGE_SEARCH_DISTANCE_M",
    "MIN_POLYGON_AREA_M2", "MIN_ELEV_DIFF_M", "SIMPLIFY_TOLERANCE_M", "GAP_CLOSE_DISTANCE_M",
    "STRIP_SIMPLIFY_TOLERANCE_M", "STRIP_GAP_CLOSE_DISTANCE_M",
    "STRIP_LENGTH_RATIO", "MAX_STRIP_DISTANCE_M", "TILE_ROWS",
    "ENABLE_TEST_MODE", "ENABLE_FILL_ENCLOSED", "POLYGON_BUFFER_DISTANCE_M",
    "SPIKE_MIN_WIDTH", "BRIDGE_CONFIDENT_DISTANCE_M",
    "ENABLE_PERIMETER_GAP_CLOSE", "PERIMETER_FOOTPRINT_RES_M",
]:
    value = globals()[var]
    log.info("  %s = %s", var, value)
    _config_for_manifest[var] = value

# In-memory record of what each step produced, written to
# RUN_MANIFEST_JSON at the very end for reproducibility/diagnostics.
run_manifest = new_manifest(_config_for_manifest)

# %%
# ----------------------------------------------------------------------
# 2. STEPS 1-3 -- resample the DTM and recompute slope/aspect from it.
#    Each of the three has its own toggle; disabling one just falls
#    back to the corresponding native input raster.
# ----------------------------------------------------------------------

# STEP 1: resample DTM
if not ENABLE_RESAMPLE_DTM:
    log.info("STEP 1: disabled -- using native DTM.")
    active_dtm_path = ELEVATION_FILE
elif step_done(True, SKIP_EXISTING_STEPS, RESAMPLED_DTM_TIF):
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
            dstNodata=-9999,          # instead of dstAlpha=True
        )
        ELEVATION_FILE = ELEVATION_FILE.replace(".tif", "_TEST.tif")

    resample_raster(ELEVATION_FILE, RESAMPLED_DTM_TIF, gdal.GRA_Bilinear, TARGET_RESOLUTION_M)
    active_dtm_path = RESAMPLED_DTM_TIF

    if ENABLE_TEST_MODE:
        # Quick visual check of the resampled DTM in a notebook/interactive window
        visualize_result(active_dtm_path, None, title="Resampled DTM Raster")

# STEP 2: recompute slope from the active DTM
if not ENABLE_RECOMPUTE_SLOPE:
    log.info("STEP 2: disabled -- using native slope raster.")
    active_slope_path = SLOPE_FILE
elif step_done(True, SKIP_EXISTING_STEPS, RESAMPLED_SLOPE_TIF):
    log.info("STEP 2: checkpoint found -- reusing recomputed slope.")
    active_slope_path = RESAMPLED_SLOPE_TIF
else:
    log.info("STEP 2: recomputing slope from the active DTM...")
    derive_from_dtm(active_dtm_path, RESAMPLED_SLOPE_TIF, "slope")
    mask_raster_by_reference(RESAMPLED_SLOPE_TIF, active_dtm_path, tile_rows=TILE_ROWS)
    active_slope_path = RESAMPLED_SLOPE_TIF

    if ENABLE_TEST_MODE:
        # Quick visual check of the resampled slope raster in a notebook/interactive window
        visualize_result(active_slope_path, None, title="Recomputed Slope Raster")

# STEP 3: recompute aspect from the active DTM
if not ENABLE_RECOMPUTE_ASPECT:
    log.info("STEP 3: disabled -- using native aspect raster.")
    active_aspect_path = ASPECT_FILE
elif step_done(True, SKIP_EXISTING_STEPS, RESAMPLED_ASPECT_TIF):
    log.info("STEP 3: checkpoint found -- reusing recomputed aspect.")
    active_aspect_path = RESAMPLED_ASPECT_TIF
else:
    log.info("STEP 3: recomputing aspect from the active DTM...")
    derive_from_dtm(active_dtm_path, RESAMPLED_ASPECT_TIF, "aspect")
    mask_raster_by_reference(RESAMPLED_ASPECT_TIF, active_dtm_path, tile_rows=TILE_ROWS)
    active_aspect_path = RESAMPLED_ASPECT_TIF

    if ENABLE_TEST_MODE:
        # Quick visual check of the resampled aspect raster in a notebook/interactive window
        visualize_result(active_aspect_path, None, title="Recomputed Aspect Raster")

# Open the three working rasters, verify they share a grid, and derive
# all the shared quantities the steps below rely on. ctx keeps the
# datasets alive and carries srs/projection/geotransform/bands/tiling.
ctx = build_terrain_context(active_dtm_path, active_slope_path, active_aspect_path,
                         TILE_ROWS, MAX_STRIP_DISTANCE_M)

# Convenience locals for the inline tile loops below (Steps 4 and 13).
projection = ctx.projection
geotransform = ctx.geotransform
x_size, y_size = ctx.x_size, ctx.y_size
avg_pixel_size = ctx.avg_pixel_size
GLOBAL_MAX_STEPS = ctx.global_max_steps
MARGIN = ctx.margin
tile_starts = ctx.tile_starts
dtm_band, slope_band, aspect_band = ctx.dtm_band, ctx.slope_band, ctx.aspect_band
dtm_nodata, slope_nodata, aspect_nodata = ctx.dtm_nodata, ctx.slope_nodata, ctx.aspect_nodata

# %%
# ----------------------------------------------------------------------
# 3. STEP 4 -- threshold slope into the raw steep mask (required).
#    Checkpoint: STEEP_MASK_RAW_TIF.
# ----------------------------------------------------------------------

require_step(ENABLE_THRESHOLD, "STEP 4 (threshold)")

if step_done(True, SKIP_EXISTING_STEPS, STEEP_MASK_RAW_TIF):
    log.info("STEP 4: checkpoint found -- reusing raw steep mask.")
else:
    log.info("STEP 4: thresholding slope > %s deg...", SLOPE_THRESHOLD_DEG)
    mask_ds = create_mask_raster(STEEP_MASK_RAW_TIF, ctx)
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
    record(run_manifest, "threshold", steep_pixels=total_steep)

    if ENABLE_TEST_MODE:
        # Quick visual check of the raw steep mask in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, None, title="Raw Steep Mask")

# %%
# ----------------------------------------------------------------------
# 4. STEP 5 -- bridge small downslope gaps (terrace treads) in the raw
#    steep mask. Checkpoint: STEEP_MASK_BRIDGED_TIF (+ BRIDGE_LENGTH_TIF).
# ----------------------------------------------------------------------

if not ENABLE_BRIDGING:
    log.info("STEP 5: disabled -- steep mask carried forward without bridging.")
    steep_mask_path = STEEP_MASK_RAW_TIF
elif step_done(True, SKIP_EXISTING_STEPS, STEEP_MASK_BRIDGED_TIF, BRIDGE_LENGTH_TIF):
    log.info("STEP 5: checkpoint found -- reusing bridged steep mask.")
    steep_mask_path = STEEP_MASK_BRIDGED_TIF
else:
    log.info("STEP 5: bridging small downslope gaps...")
    total_steep, total_bridge = bridge_steep_mask(
        STEEP_MASK_RAW_TIF, STEEP_MASK_BRIDGED_TIF, BRIDGE_LENGTH_TIF, BRIDGE_SEARCH_DISTANCE_M, ctx
    )
    log.info("Total steep pixels after bridging: %d | bridge-fill pixels: %d", total_steep, total_bridge)
    log.info("Bridge length raster: %s (classify at %s m to see confident vs. long-reach bridges).",
             BRIDGE_LENGTH_TIF, BRIDGE_CONFIDENT_DISTANCE_M)
    record(run_manifest, "bridge", steep_pixels=total_steep, bridge_pixels=total_bridge)
    steep_mask_path = STEEP_MASK_BRIDGED_TIF

# %%
# ----------------------------------------------------------------------
# 5. STEP 6 -- polygonize the steep mask (required). Checkpoint: CKPT_STEEP_RAW.
# ----------------------------------------------------------------------

require_step(ENABLE_POLYGONIZE_STEEP, "STEP 6 (polygonize steep mask)")

if step_done(True, SKIP_EXISTING_STEPS, CKPT_STEEP_RAW):
    log.info("STEP 6: checkpoint found -- loading raw steep polygons.")
    steep_geoms_raw, _ = load_vector_checkpoint(CKPT_STEEP_RAW)
else:
    log.info("STEP 6: polygonizing steep areas (Ausloesungsgebiet candidates)...")
    steep_geoms_raw = polygonize_mask_to_geoms(steep_mask_path, ctx)
    log.info("Candidate polygons: %d", len(steep_geoms_raw))
    if POLYGON_BUFFER_DISTANCE_M:
        log.info("Buffering steep polygons by %s m before dissolve...", POLYGON_BUFFER_DISTANCE_M)
        steep_geoms_raw = buffer_geoms(steep_geoms_raw, POLYGON_BUFFER_DISTANCE_M)
    save_vector_checkpoint(CKPT_STEEP_RAW, steep_geoms_raw, ctx)
    record(run_manifest, "polygonize_steep", count=len(steep_geoms_raw))

    if ENABLE_TEST_MODE:
        # Quick visual check of the raw steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_RAW, title="Raw Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 6. STEP 7 -- dissolve steep polygons together. Checkpoint: CKPT_STEEP_DISSOLVED.
# ----------------------------------------------------------------------

if step_done(ENABLE_DISSOLVE_STEEP, SKIP_EXISTING_STEPS, CKPT_STEEP_DISSOLVED):
    log.info("STEP 7: checkpoint found -- loading dissolved steep polygons.")
    steep_geoms_dissolved, _ = load_vector_checkpoint(CKPT_STEEP_DISSOLVED)
else:
    if ENABLE_DISSOLVE_STEEP:
        log.info("STEP 7: dissolving steep polygons...")
        steep_geoms_dissolved = dissolve_polygons(steep_geoms_raw)
    else:
        log.info("STEP 7: disabled -- polygons carried forward unmerged.")
        steep_geoms_dissolved = steep_geoms_raw
    log.info("Polygon count: %d", len(steep_geoms_dissolved))
    save_vector_checkpoint(CKPT_STEEP_DISSOLVED, steep_geoms_dissolved, ctx)
    record(run_manifest, "dissolve_steep", count=len(steep_geoms_dissolved))

    if ENABLE_TEST_MODE:
        # Quick visual check of the dissolved steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_DISSOLVED, title="Dissolved Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 6b. STEP 7B -- simplify the dissolved steep polygons. Placed after
#     dissolve (not before) so there's only one boundary per merged
#     blob to simplify -- simplifying the raw per-pixel polygons
#     independently, then dissolving, risks tiny slivers at seams that
#     used to be exactly-shared edges. This is what actually keeps
#     gap-closing (next step) cheap. Checkpoint: CKPT_STEEP_SIMPLIFIED.
# ----------------------------------------------------------------------

if step_done(ENABLE_SIMPLIFY_STEEP, SKIP_EXISTING_STEPS, CKPT_STEEP_SIMPLIFIED):
    log.info("STEP 7B: checkpoint found -- loading simplified steep polygons.")
    steep_geoms_simplified, _ = load_vector_checkpoint(CKPT_STEEP_SIMPLIFIED)
else:
    if ENABLE_SIMPLIFY_STEEP:
        log.info("STEP 7B: simplifying with tolerance %s m...", SIMPLIFY_TOLERANCE_M)
        before_vertices = count_vertices(steep_geoms_dissolved)
        steep_geoms_simplified = simplify_polygons(steep_geoms_dissolved, SIMPLIFY_TOLERANCE_M, SPIKE_MIN_WIDTH)
        after_vertices = count_vertices(steep_geoms_simplified)
        log.info("Vertices: %d -> %d (%.0f%% reduction)", before_vertices, after_vertices,
                 100 * (1 - after_vertices / max(before_vertices, 1)))
    else:
        log.info("STEP 7B: disabled -- polygons carried forward unsimplified.")
        steep_geoms_simplified = steep_geoms_dissolved
        before_vertices = after_vertices = count_vertices(steep_geoms_simplified)
    save_vector_checkpoint(CKPT_STEEP_SIMPLIFIED, steep_geoms_simplified, ctx)
    record(run_manifest, "simplify_steep", count=len(steep_geoms_simplified),
           vertices_before=before_vertices, vertices_after=after_vertices)

    if ENABLE_TEST_MODE:
        # Quick visual check of the simplified steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_SIMPLIFIED, title="Simplified Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 7. STEP 8 -- close small gaps between steep polygons (symmetric
#     buffer-close). Checkpoint: CKPT_STEEP_GAP_CLOSED.
# ----------------------------------------------------------------------

if step_done(ENABLE_GAP_CLOSE, SKIP_EXISTING_STEPS, CKPT_STEEP_GAP_CLOSED):
    log.info("STEP 8: checkpoint found -- loading gap-closed steep polygons.")
    steep_geoms_gap_closed, _ = load_vector_checkpoint(CKPT_STEEP_GAP_CLOSED)
else:
    if ENABLE_GAP_CLOSE:
        log.info("STEP 8: closing gaps <= %s m...", GAP_CLOSE_DISTANCE_M)
        steep_geoms_gap_closed = close_gaps(steep_geoms_simplified, GAP_CLOSE_DISTANCE_M)
    else:
        log.info("STEP 8: disabled -- polygons carried forward unchanged.")
        steep_geoms_gap_closed = steep_geoms_simplified
    log.info("Polygon count: %d", len(steep_geoms_gap_closed))
    save_vector_checkpoint(CKPT_STEEP_GAP_CLOSED, steep_geoms_gap_closed, ctx)
    record(run_manifest, "gap_close", count=len(steep_geoms_gap_closed))

    if ENABLE_TEST_MODE:
        # Quick visual check of the gap-closed steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_GAP_CLOSED, title="Gap-Closed Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 8. STEP 9 -- drop interior rings (holes). Has to happen before the
#     strip-length calculation (step 12), since that depends on the
#     *final* polygon shape. Checkpoint: CKPT_STEEP_NO_HOLES.
# ----------------------------------------------------------------------

if step_done(ENABLE_REMOVE_HOLES_STEEP, SKIP_EXISTING_STEPS, CKPT_STEEP_NO_HOLES):
    log.info("STEP 9: checkpoint found -- loading hole-free steep polygons.")
    steep_geoms_final_shape, _ = load_vector_checkpoint(CKPT_STEEP_NO_HOLES)
else:
    if ENABLE_REMOVE_HOLES_STEEP:
        log.info("STEP 9: removing holes...")
        steep_geoms_final_shape = [remove_holes(g) for g in steep_geoms_gap_closed]
    else:
        log.info("STEP 9: disabled -- holes left as-is.")
        steep_geoms_final_shape = steep_geoms_gap_closed
    save_vector_checkpoint(CKPT_STEEP_NO_HOLES, steep_geoms_final_shape, ctx)
    record(run_manifest, "remove_holes_steep", count=len(steep_geoms_final_shape))

    if ENABLE_TEST_MODE:
        # Quick visual check of the hole-free steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_NO_HOLES, title="Hole-Free Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 9. STEP 10 -- filter by minimum area. Checkpoint: CKPT_STEEP_AREA_FILTERED.
# ----------------------------------------------------------------------

if step_done(ENABLE_AREA_FILTER, SKIP_EXISTING_STEPS, CKPT_STEEP_AREA_FILTERED):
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
    save_vector_checkpoint(CKPT_STEEP_AREA_FILTERED, area_survivors, ctx)
    record(run_manifest, "area_filter", count=len(area_survivors))

    if ENABLE_TEST_MODE:
        # Quick visual check of the area-filtered steep polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_STEEP_AREA_FILTERED, title="Area-Filtered Steep Polygons")

# %%
# ----------------------------------------------------------------------
# 10. STEP 11 -- filter by minimum elevation range and assign poly_id
#     (ids are assigned either way; only the filtering is optional).
#     Checkpoint: CKPT_FINAL_AUSLOESUNG (field: poly_id).
# ----------------------------------------------------------------------

if step_done(True, SKIP_EXISTING_STEPS, CKPT_FINAL_AUSLOESUNG):
    log.info("STEP 11: checkpoint found -- loading final Ausloesungsgebiet polygons.")
    final_ausloesung_geoms, final_ausloesung_attrs = load_vector_checkpoint(CKPT_FINAL_AUSLOESUNG)
else:
    log.info("STEP 11: assigning poly_id%s...", " and filtering by elevation range" if ENABLE_ELEV_FILTER else "")
    final_ausloesung_geoms, final_ausloesung_attrs = [], []
    next_poly_id = 1
    removed_flat = 0
    for part in tqdm(area_survivors, desc="Elevation range"):
        if ENABLE_ELEV_FILTER:
            vals = polygon_zonal_values(part, dtm_band, dtm_nodata, ctx)
            elev_range = None if vals is None else float(np.max(vals) - np.min(vals))
            if elev_range is None or elev_range < MIN_ELEV_DIFF_M:
                removed_flat += 1
                continue
        final_ausloesung_geoms.append(part)
        final_ausloesung_attrs.append({"poly_id": next_poly_id})
        next_poly_id += 1

    if ENABLE_ELEV_FILTER:
        log.info("Removed %d polygons with elevation range < %s m", removed_flat, MIN_ELEV_DIFF_M)
    log.info("Final Ausloesungsgebiet polygons: %d", len(final_ausloesung_geoms))
    save_vector_checkpoint(CKPT_FINAL_AUSLOESUNG, final_ausloesung_geoms, ctx, final_ausloesung_attrs)
    record(run_manifest, "elev_filter", count=len(final_ausloesung_geoms), removed=removed_flat)

    if ENABLE_TEST_MODE:
        # Quick visual check of the final Ausloesungsgebiet polygons in a notebook/interactive window
        visualize_result(STEEP_MASK_RAW_TIF, CKPT_FINAL_AUSLOESUNG, title="Final Ausloesungsgebiet Polygons")

# %%
# ----------------------------------------------------------------------
# 11. STEP 12 -- per polygon: downslope extent -> strip length -> walk
#     step budget, and a label raster (poly_id per pixel) for step 13.
#     If ENABLE_STRIP_LENGTH is off, every polygon gets the full
#     MAX_STRIP_DISTANCE_M budget instead of its own downslope-extent-
#     based length. Checkpoint: CKPT_STRIP_LENGTHS (+ FILTERED_STEEP_LABEL_TIF).
# ----------------------------------------------------------------------

if not ENABLE_STRIP_GROWTH:
    log.info("STEP 12: skipped -- strip growth (step 13) is disabled, no strip length needed.")
    max_steps_by_poly_id = {}
elif step_done(True, SKIP_EXISTING_STEPS, CKPT_STRIP_LENGTHS, FILTERED_STEEP_LABEL_TIF):
    log.info("STEP 12: checkpoint found -- loading per-polygon strip lengths.")
    _, strip_length_attrs = load_vector_checkpoint(CKPT_STRIP_LENGTHS)
    max_steps_by_poly_id = {a["poly_id"]: a["strip_steps"] for a in strip_length_attrs}
else:
    log.info("STEP 12: computing per-polygon strip length%s...",
              "" if ENABLE_STRIP_LENGTH else " (disabled -- using MAX_STRIP_DISTANCE_M for everyone)")
    strip_length_attrs = []
    max_steps_by_poly_id = {}

    for geom, attrs in tqdm(list(zip(final_ausloesung_geoms, final_ausloesung_attrs)), desc="Strip length"):
        poly_id = attrs["poly_id"]
        if ENABLE_STRIP_LENGTH:
            downslope_len_m = polygon_downslope_length_m(geom, aspect_band, aspect_nodata, ctx)
            slope_vals = polygon_zonal_values(geom, slope_band, slope_nodata, ctx)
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
    save_vector_checkpoint(CKPT_STRIP_LENGTHS, final_ausloesung_geoms, ctx, strip_length_attrs)
    poly_ids = [a["poly_id"] for a in final_ausloesung_attrs]
    rasterize_polygons_with_ids(final_ausloesung_geoms, poly_ids, FILTERED_STEEP_LABEL_TIF, ctx)
    record(run_manifest, "strip_length", count=len(strip_length_attrs))

max_poly_id = max(max_steps_by_poly_id.keys()) if max_steps_by_poly_id else 0
max_steps_lookup = np.zeros(max_poly_id + 1, dtype=np.int32)
for pid, steps in max_steps_by_poly_id.items():
    max_steps_lookup[pid] = steps

# %%
# ----------------------------------------------------------------------
# 12. STEP 13 -- walk outward from the steep mask boundary to grow the
#     downslope strip mask (Auslaufstreifen), respecting each boundary
#     pixel's own per-polygon step budget. Checkpoint: STRIP_MASK_TIF.
# ----------------------------------------------------------------------

strip_mask_available = False

if not ENABLE_STRIP_GROWTH:
    log.info("STEP 13: disabled -- no Auslaufstreifen will be generated.")
elif step_done(True, SKIP_EXISTING_STEPS, STRIP_MASK_TIF):
    log.info("STEP 13: checkpoint found -- reusing strip mask.")
    strip_mask_available = True
else:
    log.info("STEP 13: growing the downslope strip mask...")
    label_ds = gdal.Open(FILTERED_STEEP_LABEL_TIF)
    label_band = label_ds.GetRasterBand(1)

    strip_mask_ds = create_mask_raster(STRIP_MASK_TIF, ctx)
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
    record(run_manifest, "strip_growth", strip_pixels=total_strip)
    strip_mask_available = True

# %%
# ----------------------------------------------------------------------
# 13. STEPS 14-17 -- polygonize / dissolve / drop holes / simplify-flush
#     / area-filter the strip mask, mirroring steps 6-10. No gap-closing
#     here -- that was only needed upstream to feed the strip-length
#     calculation. Skipped entirely if step 13 produced no strip mask.
# ----------------------------------------------------------------------

if not strip_mask_available:
    final_strip_geoms = []
else:
    # STEP 14 -- polygonize
    if step_done(ENABLE_POLYGONIZE_STRIP, SKIP_EXISTING_STEPS, CKPT_STRIP_RAW):
        log.info("STEP 14: checkpoint found -- loading raw strip polygons.")
        strip_geoms_raw, _ = load_vector_checkpoint(CKPT_STRIP_RAW)
    else:
        if ENABLE_POLYGONIZE_STRIP:
            log.info("STEP 14: polygonizing downslope strip (Auslaufstreifen)...")
            strip_geoms_raw = polygonize_mask_to_geoms(STRIP_MASK_TIF, ctx)
        else:
            log.info("STEP 14: disabled -- no strip polygons produced.")
            strip_geoms_raw = []

        # Buffering pushes the strip back into the Ausloesungsgebiet on the
        # uphill side; step 16B (simplify_flush_to_source) subtracts it out
        # again, so the two categories stay non-overlapping.
        if strip_geoms_raw and POLYGON_BUFFER_DISTANCE_M:
            log.info("Buffering strip polygons by %s m before dissolve...", POLYGON_BUFFER_DISTANCE_M)
            strip_geoms_raw = buffer_geoms(strip_geoms_raw, POLYGON_BUFFER_DISTANCE_M)

        log.info("Raw strip polygons: %d", len(strip_geoms_raw))
        save_vector_checkpoint(CKPT_STRIP_RAW, strip_geoms_raw, ctx)
        record(run_manifest, "polygonize_strip", count=len(strip_geoms_raw))

    # STEP 15 -- dissolve
    if step_done(ENABLE_DISSOLVE_STRIP, SKIP_EXISTING_STEPS, CKPT_STRIP_DISSOLVED):
        log.info("STEP 15: checkpoint found -- loading dissolved strip polygons.")
        strip_geoms_dissolved, _ = load_vector_checkpoint(CKPT_STRIP_DISSOLVED)
    else:
        if ENABLE_DISSOLVE_STRIP and strip_geoms_raw:
            log.info("STEP 15: dissolving strip polygons...")
            strip_geoms_dissolved = dissolve_polygons(strip_geoms_raw)
        else:
            log.info("STEP 15: disabled (or nothing to dissolve) -- carried forward unchanged.")
            strip_geoms_dissolved = strip_geoms_raw
        save_vector_checkpoint(CKPT_STRIP_DISSOLVED, strip_geoms_dissolved, ctx)
        record(run_manifest, "dissolve_strip", count=len(strip_geoms_dissolved))

    # STEP 16 -- remove holes
    if step_done(ENABLE_REMOVE_HOLES_STRIP, SKIP_EXISTING_STEPS, CKPT_STRIP_NO_HOLES):
        log.info("STEP 16: checkpoint found -- loading hole-free strip polygons.")
        strip_geoms_no_holes, _ = load_vector_checkpoint(CKPT_STRIP_NO_HOLES)
    else:
        if ENABLE_REMOVE_HOLES_STRIP:
            log.info("STEP 16: removing holes...")
            strip_geoms_no_holes = [remove_holes(g) for g in strip_geoms_dissolved]
        else:
            log.info("STEP 16: disabled -- holes left as-is.")
            strip_geoms_no_holes = strip_geoms_dissolved
        save_vector_checkpoint(CKPT_STRIP_NO_HOLES, strip_geoms_no_holes, ctx)
        record(run_manifest, "remove_holes_strip", count=len(strip_geoms_no_holes))

    # STEP 16B -- simplify the strip, kept flush to its Ausloesungsgebiet.
    #   Simplifying the strip on its own would move its boundary by up to
    #   the tolerance and could open a sliver between the strip and the
    #   steep area it grew from. simplify_flush_to_source simplifies, then
    #   re-attaches the strip flush against the (unsimplified) final
    #   Ausloesungsgebiet so no gap remains. Checkpoint: CKPT_STRIP_SIMPLIFIED.
    if step_done(ENABLE_SIMPLIFY_STRIP, SKIP_EXISTING_STEPS, CKPT_STRIP_SIMPLIFIED):
        log.info("STEP 16B: checkpoint found -- loading simplified strip polygons.")
        strip_geoms_simplified, _ = load_vector_checkpoint(CKPT_STRIP_SIMPLIFIED)
    else:
        if ENABLE_SIMPLIFY_STRIP:
            log.info("STEP 16B: simplifying strip (tol %s m), flush to Ausloesungsgebiet (gap-close %s m)...",
                     STRIP_SIMPLIFY_TOLERANCE_M, STRIP_GAP_CLOSE_DISTANCE_M)
            before_vertices = count_vertices(strip_geoms_no_holes)
            strip_geoms_simplified = simplify_flush_to_source(
                strip_geoms_no_holes, final_ausloesung_geoms,
                STRIP_SIMPLIFY_TOLERANCE_M, STRIP_GAP_CLOSE_DISTANCE_M,
                SPIKE_MIN_WIDTH
            )
            after_vertices = count_vertices(strip_geoms_simplified)
            log.info("Vertices: %d -> %d (%.0f%% reduction), polygons: %d",
                     before_vertices, after_vertices,
                     100 * (1 - after_vertices / max(before_vertices, 1)), len(strip_geoms_simplified))
        else:
            log.info("STEP 16B: disabled -- strip carried forward unsimplified.")
            strip_geoms_simplified = strip_geoms_no_holes
        save_vector_checkpoint(CKPT_STRIP_SIMPLIFIED, strip_geoms_simplified, ctx)
        record(run_manifest, "simplify_strip", count=len(strip_geoms_simplified))

        if ENABLE_TEST_MODE:
            # Overlay simplified strip + Ausloesungsgebiet so the flush (no-gap) edge is visible
            visualize_result(STRIP_MASK_TIF, [CKPT_STRIP_SIMPLIFIED, CKPT_FINAL_AUSLOESUNG],
                             title="Simplified Strip (flush to Ausloesungsgebiet)")

    # STEP 17 -- filter tiny fragments (runs on the simplified strip)
    if step_done(ENABLE_STRIP_AREA_FILTER, SKIP_EXISTING_STEPS, CKPT_STRIP_FINAL):
        log.info("STEP 17: checkpoint found -- loading final strip polygons.")
        final_strip_geoms, _ = load_vector_checkpoint(CKPT_STRIP_FINAL)
    else:
        if ENABLE_STRIP_AREA_FILTER:
            final_strip_geoms = [p for p in strip_geoms_simplified if p.area >= MIN_POLYGON_AREA_M2]
            log.info("STEP 17: removed %d tiny fragments.", len(strip_geoms_simplified) - len(final_strip_geoms))
        else:
            log.info("STEP 17: disabled -- no area filtering applied.")
            final_strip_geoms = strip_geoms_simplified
        log.info("Final Auslaufstreifen polygons: %d", len(final_strip_geoms))
        save_vector_checkpoint(CKPT_STRIP_FINAL, final_strip_geoms, ctx)
        record(run_manifest, "strip_area_filter", count=len(final_strip_geoms))

    # STEP 17B -- fill areas fully enclosed by the combined Ausloesungsgebiet +
    #   Auslaufstreifen union (they'd be holes in a dissolved combined layer). The
    #   fills are clipped off the Ausloesungsgebiet and added to the Auslaufstreifen
    #   category, so the two layers stay separate and non-overlapping.
    if ENABLE_FILL_ENCLOSED:
        fills = enclosed_gap_fills(final_ausloesung_geoms + final_strip_geoms,
                                subtract_geoms=final_ausloesung_geoms)
        if fills:
            log.info("STEP 17C: filling %d enclosed gap(s) into the Auslaufstreifen.", len(fills))
            final_strip_geoms = dissolve_polygons(final_strip_geoms + fills)   # <-- was: final_strip_geoms + fills
            save_vector_checkpoint(CKPT_STRIP_FINAL, final_strip_geoms, ctx)
            record(run_manifest, "fill_enclosed", fill_count=len(fills))
        else:
            log.info("STEP 17C: no enclosed gaps found.")

    if ENABLE_TEST_MODE:
        # Quick visual check of the final Auslaufstreifen polygons in a notebook/interactive window
        visualize_result(STRIP_MASK_TIF, [CKPT_STRIP_FINAL, CKPT_FINAL_AUSLOESUNG], title="Final Auslaufstreifen Polygons")

# %%
# ----------------------------------------------------------------------
# 13b. STEP 17D -- close gaps between the polygons and the outer boundary
#      of the study perimeter, at the same tolerance as step 8's
#      polygon-to-polygon close. Runs on both categories at once, so a
#      sliver is attributed to whichever polygon actually borders it,
#      then overwrites both final checkpoints.
# ----------------------------------------------------------------------

if not ENABLE_PERIMETER_GAP_CLOSE:
    log.info("STEP 17D: disabled -- perimeter slivers left open.")
else:
    PERIMETER_FILE = None
    if PERIMETER_FILE:
        log.info("STEP 17D: reading perimeter from %s", PERIMETER_FILE)
        perimeter_gdf = gpd.read_file(PERIMETER_FILE)
        if perimeter_gdf.crs is not None and perimeter_gdf.crs != projection:
            perimeter_gdf = perimeter_gdf.to_crs(projection)
        perimeter_geom = perimeter_gdf.geometry.unary_union
    else:
        log.info("STEP 17D: deriving perimeter from the valid-data footprint of the DTM...")
        perimeter_geom = raster_footprint(active_dtm_path,
                                          target_res_m=PERIMETER_FOOTPRINT_RES_M,
                                          simplify_tolerance=PERIMETER_SIMPLIFY_M)

    n_before = len(final_ausloesung_geoms) + len(final_strip_geoms)
    area_before = sum(g.area for g in final_ausloesung_geoms + final_strip_geoms)

    # Both categories go in together: a sliver at the edge may border either
    # one, and whichever shares the longer edge with it should absorb it.
    # The count and order are preserved, so the split back out is positional
    # and poly_id stays aligned with final_ausloesung_attrs.
    combined_closed = close_gaps_to_perimeter(
        final_ausloesung_geoms + final_strip_geoms, perimeter_geom, GAP_CLOSE_DISTANCE_M
    )
    n_aus = len(final_ausloesung_geoms)
    final_ausloesung_geoms = combined_closed[:n_aus]
    final_strip_geoms = combined_closed[n_aus:]

    area_after = sum(g.area for g in combined_closed)
    log.info("STEP 17D: closed perimeter slivers <= %s m -- %d polygons, area %.0f -> %.0f m2 (+%.0f).",
             GAP_CLOSE_DISTANCE_M, n_before, area_before, area_after, area_after - area_before)

    save_vector_checkpoint(CKPT_FINAL_AUSLOESUNG, final_ausloesung_geoms, ctx, final_ausloesung_attrs)
    if final_strip_geoms:
        save_vector_checkpoint(CKPT_STRIP_FINAL, final_strip_geoms, ctx)
    record(run_manifest, "perimeter_gap_close", polygons=n_before,
           area_added_m2=round(area_after - area_before, 1))

    if ENABLE_TEST_MODE:
        visualize_result(STEEP_MASK_RAW_TIF, [CKPT_FINAL_AUSLOESUNG, CKPT_STRIP_FINAL],
                         title="After perimeter gap-close")

# %%
# ----------------------------------------------------------------------
# 14. STEP 18 -- combine Ausloesungsgebiet + Auslaufstreifen into the
#     final output vector (required).
# ----------------------------------------------------------------------

require_step(ENABLE_COMBINE_OUTPUT, "STEP 18 (combine output)")

# Reload fresh from disk so this step works whether upstream steps just
# ran or were loaded from checkpoint earlier in this run.
ausloesung_geoms, ausloesung_attrs = load_vector_checkpoint(CKPT_FINAL_AUSLOESUNG)
slope_avg_by_poly_id = {}
if os.path.exists(CKPT_STRIP_LENGTHS):
    _, strip_length_attrs_final = load_vector_checkpoint(CKPT_STRIP_LENGTHS)
    slope_avg_by_poly_id = {a["poly_id"]: a["slope_avg"] for a in strip_length_attrs_final}

strip_geoms_final = []
if os.path.exists(CKPT_STRIP_FINAL):
    strip_geoms_final, _ = load_vector_checkpoint(CKPT_STRIP_FINAL)
elif final_strip_geoms:
    strip_geoms_final = final_strip_geoms

# ---- link each Auslaufstreifen back to its Ausloesungsgebiet ----------
# A strip was grown from the steep polygon directly above it and, after
# simplify_flush_to_source (step 16B), shares an exact edge with it -- so
# the source is the Ausloesungsgebiet with the longest shared boundary.
# Scoring on shared *edge length* rather than proximity is what keeps a
# strip from being attributed to a neighbour it only touches at a corner.
# If the two aren't flush (ENABLE_SIMPLIFY_STRIP off, or a gap left by
# hole removal), the shared edge is empty and we fall back to a thin
# buffer intersection, whose area / tolerance approximates the same length.
LINK_TOLERANCE_M = 1.0   # max gap still counted as "adjacent"
LINK_MIN_SHARE = 0.05    # ignore sources contributing < 5% of the best edge

ausloesung_gdf = gpd.GeoDataFrame(
    {"poly_id": [a["poly_id"] for a in ausloesung_attrs]},
    geometry=ausloesung_geoms, crs=projection,
)
ausloesung_sindex = ausloesung_gdf.sindex


def _shared_edge_m(strip_geom, source_geom):
    touch = strip_geom.intersection(source_geom)
    if not touch.is_empty and touch.length > 0:
        return touch.length                                           # flush: exact
    probe = strip_geom.buffer(LINK_TOLERANCE_M)
    return probe.intersection(source_geom).area / LINK_TOLERANCE_M    # not flush: approx


def link_strip_to_ausloesung(strip_geom):
    """(dominant poly_id, [all contributing poly_ids]) for one strip polygon.

    Step 15 dissolves the strip mask, so one strip polygon can sit below
    several Ausloesungsgebiete; the full list is kept in src_poly_ids while
    src_poly_id holds the one with the longest shared edge."""
    probe = strip_geom.buffer(LINK_TOLERANCE_M)
    try:
        candidates = ausloesung_sindex.query(probe, predicate="intersects")
    except TypeError:                                   # geopandas < 0.10
        candidates = ausloesung_sindex.intersection(probe.bounds)

    scored = []
    for i in candidates:
        score = _shared_edge_m(strip_geom, ausloesung_gdf.geometry.iloc[i])
        if score > 0:
            scored.append((score, int(ausloesung_gdf["poly_id"].iloc[i])))
    if not scored:
        return None, []

    scored.sort(reverse=True)
    cutoff = scored[0][0] * LINK_MIN_SHARE
    kept = [pid for score, pid in scored if score >= cutoff]
    return kept[0], kept


records = []
geoms = []
for geom, attrs in zip(ausloesung_geoms, ausloesung_attrs):
    records.append({
        "value": 1,
        "Kategorie": "Ausloesungsgebiet",
        "poly_id": attrs["poly_id"],
        "src_poly_id": attrs["poly_id"],       # points at itself, so one join covers both
        "src_poly_ids": str(attrs["poly_id"]),
        "n_sources": 1,
        "slope_avg": slope_avg_by_poly_id.get(attrs["poly_id"]),
    })
    geoms.append(geom)

n_unlinked = 0
n_multi = 0
for geom in tqdm(strip_geoms_final, desc="Linking strips"):
    src_id, src_ids = link_strip_to_ausloesung(geom)
    n_unlinked += src_id is None
    n_multi += len(src_ids) > 1
    records.append({
        "value": 1,
        "Kategorie": "Auslaufstreifen",
        "poly_id": None,
        "src_poly_id": src_id,
        "src_poly_ids": ",".join(str(i) for i in src_ids),
        "n_sources": len(src_ids),
        "slope_avg": slope_avg_by_poly_id.get(src_id),
    })
    geoms.append(geom)

log.info("Strip -> Ausloesungsgebiet links: %d resolved, %d unlinked, %d spanning several sources.",
         len(strip_geoms_final) - n_unlinked, n_unlinked, n_multi)
if n_unlinked:
    log.warning("%d strip polygon(s) found no Ausloesungsgebiet within %s m -- "
                "raise LINK_TOLERANCE_M if that looks wrong.", n_unlinked, LINK_TOLERANCE_M)
record(run_manifest, "link_strips", linked=len(strip_geoms_final) - n_unlinked,
       unlinked=n_unlinked, multi_source=n_multi)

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
record(run_manifest, "combine_output", ausloesung_count=len(ausloesung_geoms), strip_count=len(strip_geoms_final))

# %%
# ----------------------------------------------------------------------
# 15. STEP 19 -- move the local scratch output to the final OUTPUT_VECTOR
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
    record(run_manifest, "move_to_output", final_path=OUTPUT_VECTOR)

# %%
# ----------------------------------------------------------------------
# 16. Write the run manifest -- config used + per-step feature/pixel
#     counts -- for reproducibility and after-the-fact diagnostics.
# ----------------------------------------------------------------------

save_manifest(run_manifest, RUN_MANIFEST_JSON)
log.info("Run manifest written: %s", RUN_MANIFEST_JSON)

# %%
