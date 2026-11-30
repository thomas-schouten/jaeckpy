"""
dtm_utils -- terrain analysis: slope, aspect, and everything that walks
downslope.

This is the module that knows what the bands *mean*. Generic raster
plumbing (grid context, warping, polygonize, rasterize, zonal reads) lives
in raster_utils; pure geometry lives in geom_utils.

Contents:
  * TerrainContext / build_terrain_context -- a raster_utils.GridContext
    plus the DTM/slope/aspect datasets, bands and nodata values, and the
    walk step budget derived from the max strip distance.
  * derive_from_dtm       -- slope/aspect/hillshade via _gdal.DEMProcessing
  * aspect_to_direction_index, shift_array, neighbour_in_own_direction,
    walk_downslope -- the directional walker primitives
  * polygon_downslope_length_m -- how far a polygon spans along its own
    mean aspect direction
  * bridge_steep_mask     -- the whole bridging step

Import direction: dtm_utils -> raster_utils -> geom_utils. Nothing here
imports pipeline_utils.
"""

import os
import logging
from dataclasses import dataclass
from typing import Any

import numpy as _numpy
from osgeo import gdal as _gdal

from geom_utils import collect_vertices
from raster_utils import (
    GridContext, grid_fields, assert_rasters_aligned,
    create_mask_raster, polygon_zonal_values, mask_raster_by_reference,
)

_gdal.UseExceptions()

log = logging.getLogger("downslope_strip.dtm")

DIRECTIONS = {
    0: (-1, 0), 1: (-1, 1), 2: (0, 1), 3: (1, 1),
    4: (1, 0), 5: (1, -1), 6: (0, -1), 7: (-1, -1),
}
DIR_ROW = _numpy.array([DIRECTIONS[i][0] for i in range(8)], dtype=_numpy.int8)
DIR_COL = _numpy.array([DIRECTIONS[i][1] for i in range(8)], dtype=_numpy.int8)


# ----------------------------------------------------------------------
# Terrain context.
# ----------------------------------------------------------------------
@dataclass
class TerrainContext(GridContext):
    """GridContext + the three working terrain rasters. Because it *is* a
    GridContext, every raster_utils function takes it unchanged; only the
    functions that actually read elevation or aspect need the extra fields."""
    dtm_ds: Any
    slope_ds: Any
    aspect_ds: Any
    dtm_band: Any
    slope_band: Any
    aspect_band: Any
    dtm_nodata: Any
    slope_nodata: Any
    aspect_nodata: Any
    global_max_steps: int
    margin: int


def build_terrain_context(dtm_path, slope_path, aspect_path, tile_rows, max_strip_distance_m):
    """Open the three working rasters, verify they share a grid, and
    derive every shared quantity the pipeline steps rely on. The open
    datasets are kept alive inside the returned TerrainContext so the
    bands stay valid for the whole run."""
    dtm_ds = _gdal.Open(dtm_path)
    slope_ds = _gdal.Open(slope_path)
    aspect_ds = _gdal.Open(aspect_path)
    assert_rasters_aligned({"dtm": dtm_ds, "slope": slope_ds, "aspect": aspect_ds})

    fields = grid_fields(slope_ds, tile_rows)
    log.info("Pixel size (x, y): %s, %s", fields["pixel_size_x"], fields["pixel_size_y"])
    log.info("Raster size: %s x %s", fields["x_size"], fields["y_size"])

    avg_pixel_size = fields["avg_pixel_size"]
    global_max_steps = int(_numpy.ceil(max_strip_distance_m / avg_pixel_size))
    margin = global_max_steps + 1
    log.info("Global max steps: %d (%.2f m/pixel) -> margin: %d px",
             global_max_steps, avg_pixel_size, margin)

    dtm_band = dtm_ds.GetRasterBand(1)
    slope_band = slope_ds.GetRasterBand(1)
    aspect_band = aspect_ds.GetRasterBand(1)

    return TerrainContext(
        **fields,
        dtm_ds=dtm_ds, slope_ds=slope_ds, aspect_ds=aspect_ds,
        dtm_band=dtm_band, slope_band=slope_band, aspect_band=aspect_band,
        dtm_nodata=dtm_band.GetNoDataValue(),
        slope_nodata=slope_band.GetNoDataValue(),
        aspect_nodata=aspect_band.GetNoDataValue(),
        global_max_steps=global_max_steps, margin=margin,
    )


# Previous name for the same call, kept so nothing else in the repo breaks
# on the rename. Prefer build_terrain_context in new code.
build_grid_context = build_terrain_context


# ----------------------------------------------------------------------
# Slope / aspect derivation.
# ----------------------------------------------------------------------
def derive_from_dtm(dtm_path, out_path, processing, computeEdges=False):
    """_gdal.DEMProcessing wrapper: processing is 'slope', 'aspect',
    'hillshade', 'roughness', ...

    (This function was defined twice, identically, in the old dtm_utils --
    the second definition silently shadowed the first.)"""
    if os.path.exists(out_path):
        os.remove(out_path)
    ds = _gdal.DEMProcessing(out_path, dtm_path, processing, computeEdges=computeEdges)
    if ds is None:
        raise RuntimeError(f"_gdal.DEMProcessing('{processing}') failed for {dtm_path} -> {out_path}")
    ds = None


def mask_derived_by_dtm(derived_path, dtm_path, out_nodata=-9999.0,
                        tile_rows=1024, dilate_border=True):
    """Force a slope/aspect raster to nodata wherever the DTM is invalid, so
    the two share one nodata footprint.

    Naming wrapper around raster_utils.mask_raster_by_reference -- the
    operation itself has nothing DTM-specific about it."""
    return mask_raster_by_reference(derived_path, dtm_path, out_nodata=out_nodata,
                                    tile_rows=tile_rows, dilate_border=dilate_border)


# ----------------------------------------------------------------------
# Directional walker primitives (shared by bridging and strip growth).
# ----------------------------------------------------------------------
def aspect_to_direction_index(aspect_deg_array):
    return (_numpy.round(aspect_deg_array / 45.0).astype(_numpy.int32) % 8).astype(_numpy.int8)


def shift_array(arr, d_row, d_col, fill_value=False):
    """arr shifted by (d_row, d_col) via slicing only -- no index arrays,
    so this stays cheap regardless of tile size."""
    out = _numpy.full_like(arr, fill_value)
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
    result = _numpy.zeros(value_mask.shape, dtype=bool)
    for d in range(8):
        shifted = shift_array(value_mask, int(DIR_ROW[d]), int(DIR_COL[d]), fill_value=False)
        dmask = direction_indices == d
        if _numpy.any(dmask):
            result[dmask] = shifted[dmask]
    return result


def walk_downslope(start_rows, start_cols, direction_indices, dtm_tile, tile_y_size, x_size,
                   max_steps, on_advance, initial_active=None,
                   climb_tolerance_m=None, direction_grid=None):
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

    Two optional behaviours extend the basic walk (defaults reproduce the
    original strict, fixed-direction behaviour exactly):

    * direction_grid: when given, each step re-reads the step direction from
      this full-tile direction-index array at the walk's *current* pixel, so
      a walk follows the evolving downslope direction (flow) instead of
      continuing in its fixed initial `direction_indices`. Pass the same
      `aspect_to_direction_index(aspect_tile)` array the start directions
      came from; `direction_indices` still sets the first step.
    * climb_tolerance_m: when None (default), a walk stops the instant it
      would step above its previous pixel -- the strict no-uphill rule the
      bridging and strip-growth steps rely on. When a number is given, each
      walk instead tracks its running *minimum* elevation and only stops
      once a step would rise more than climb_tolerance_m above that minimum,
      so a trace can clear small rises (e.g. a stream trace crossing a low
      bank) without terminating.
    """
    current_rows = start_rows.copy()
    current_cols = start_cols.copy()
    current_elev = dtm_tile[current_rows, current_cols].copy()
    active = _numpy.ones(len(start_rows), dtype=bool) if initial_active is None else initial_active.copy()

    use_tolerance = climb_tolerance_m is not None
    running_min = current_elev.copy() if use_tolerance else None

    for step in range(max_steps):
        if not _numpy.any(active):
            break
        idx_active = _numpy.where(active)[0]

        # Step direction: follow the flow (direction_grid at the current
        # pixel) when given, else the fixed per-walk initial direction.
        if direction_grid is not None:
            step_dirs = direction_grid[current_rows[idx_active], current_cols[idx_active]]
        else:
            step_dirs = direction_indices[idx_active]
        d_rows = DIR_ROW[step_dirs].astype(_numpy.int32)
        d_cols = DIR_COL[step_dirs].astype(_numpy.int32)
        next_rows = current_rows[idx_active] + d_rows
        next_cols = current_cols[idx_active] + d_cols

        in_bounds = (next_rows >= 0) & (next_rows < tile_y_size) & (next_cols >= 0) & (next_cols < x_size)
        active[idx_active[~in_bounds]] = False

        valid_idx = idx_active[in_bounds]
        valid_next_rows = next_rows[in_bounds]
        valid_next_cols = next_cols[in_bounds]

        next_elev = dtm_tile[valid_next_rows, valid_next_cols]
        if use_tolerance:
            reference = running_min[valid_idx]
            going_uphill_or_nodata = (next_elev > reference + climb_tolerance_m) | _numpy.isnan(next_elev)
        else:
            prev_elev = current_elev[valid_idx]
            going_uphill_or_nodata = (next_elev > prev_elev) | _numpy.isnan(next_elev)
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
        if use_tolerance:
            running_min[ok_idx] = _numpy.minimum(running_min[ok_idx], ok_next_elev)
        if stop_now_mask is not None and _numpy.any(stop_now_mask):
            active[ok_idx[stop_now_mask]] = False

# ----------------------------------------------------------------------
# Aspect-derived polygon measure.
# ----------------------------------------------------------------------
def polygon_downslope_length_m(geom, aspect_band, nodata, ctx):
    """Circular-mean aspect of geom's pixels, and how far geom's own
    vertices span when projected onto that direction."""
    vals = polygon_zonal_values(geom, aspect_band, nodata, ctx)
    if vals is None:
        return None
    aspect_rad = _numpy.radians(vals)
    mean_aspect_rad = _numpy.arctan2(_numpy.mean(_numpy.sin(aspect_rad)), _numpy.mean(_numpy.cos(aspect_rad)))
    ux, uy = _numpy.sin(mean_aspect_rad), _numpy.cos(mean_aspect_rad)  # 0=N, 90=E

    coords = collect_vertices(geom)
    if not coords:
        return None
    xs = _numpy.array([c[0] for c in coords])
    ys = _numpy.array([c[1] for c in coords])
    proj = xs * ux + ys * uy
    return float(proj.max() - proj.min())


# ----------------------------------------------------------------------
# Bridging step -- reconnect terrace-broken slopes across small
# downslope gaps. Whole-step function; pass a TerrainContext.
# ----------------------------------------------------------------------
def bridge_steep_mask(input_mask_path, output_mask_path, length_tif_path, bridge_distance_m, ctx):
    """Read a binary steep mask and, from every steep pixel whose
    downslope neighbour isn't steep, walk downslope up to
    bridge_distance_m; a steep pixel reached again within that distance
    gets every crossed pixel added as a bridge. Returns
    (total_steep, total_bridge)."""
    from tqdm import tqdm as _tqdm

    avg_pixel_size = ctx.avg_pixel_size
    x_size, y_size = ctx.x_size, ctx.y_size

    bridge_max_steps = int(_numpy.ceil(bridge_distance_m / avg_pixel_size))
    bridge_margin = bridge_max_steps + 1
    log.info("  bridge distance = %s m -> %d steps, margin = %d px",
             bridge_distance_m, bridge_max_steps, bridge_margin)

    in_ds = _gdal.Open(input_mask_path)
    in_band = in_ds.GetRasterBand(1)
    out_ds = create_mask_raster(output_mask_path, ctx)
    out_band = out_ds.GetRasterBand(1)
    length_ds = create_mask_raster(length_tif_path, ctx, dtype=_gdal.GDT_Float32)
    length_band = length_ds.GetRasterBand(1)

    total_steep = 0
    total_bridge = 0

    for tile_start in _tqdm(ctx.tile_starts, desc="Bridging"):
        core_rows = min(ctx.tile_rows, y_size - tile_start)
        read_row_start = max(0, tile_start - bridge_margin)
        read_row_end = min(y_size, tile_start + core_rows + bridge_margin)
        read_row_count = read_row_end - read_row_start
        core_offset = tile_start - read_row_start
        tile_y_size = read_row_count

        steep_tile_mask = in_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(bool)
        bridge_tile_mask = _numpy.zeros_like(steep_tile_mask, dtype=bool)
        bridge_length_tile = _numpy.zeros(steep_tile_mask.shape, dtype=_numpy.float32)

        if _numpy.any(steep_tile_mask):
            aspect_tile = ctx.aspect_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(_numpy.float32)
            dtm_tile = ctx.dtm_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(_numpy.float32)

            direction_indices_full = aspect_to_direction_index(aspect_tile)
            del aspect_tile
            next_is_steep_full = neighbour_in_own_direction(steep_tile_mask, direction_indices_full)

            edge_candidate_mask = steep_tile_mask & (~next_is_steep_full)
            del next_is_steep_full
            boundary_rows, boundary_cols = _numpy.where(edge_candidate_mask)
            del edge_candidate_mask
            boundary_rows = boundary_rows.astype(_numpy.int32)
            boundary_cols = boundary_cols.astype(_numpy.int32)

            if len(boundary_rows) > 0:
                direction_indices_at_start = direction_indices_full[boundary_rows, boundary_cols]

                n_starts = len(boundary_rows)
                history_rows = -_numpy.ones((bridge_max_steps, n_starts), dtype=_numpy.int32)
                history_cols = -_numpy.ones((bridge_max_steps, n_starts), dtype=_numpy.int32)

                def on_advance(step, idx, next_rows, next_cols, next_elev):
                    next_is_steep_now = steep_tile_mask[next_rows, next_cols]

                    success_idx = idx[next_is_steep_now]
                    if len(success_idx) > 0:
                        reach_m = (step + 1) * avg_pixel_size
                        for s in range(step):
                            rr = history_rows[s, success_idx]
                            cc = history_cols[s, success_idx]
                            has_hist = rr >= 0
                            if _numpy.any(has_hist):
                                bridge_tile_mask[rr[has_hist], cc[has_hist]] = True
                                bridge_length_tile[rr[has_hist], cc[has_hist]] = _numpy.maximum(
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

        out_band.WriteArray(core_steep.astype(_numpy.uint8), 0, tile_start)
        length_band.WriteArray(core_length, 0, tile_start)
        total_steep += int(_numpy.sum(core_steep))
        total_bridge += int(_numpy.sum(core_bridge_only))

    out_band.FlushCache()
    length_band.FlushCache()
    out_ds = None
    length_ds = None
    in_ds = None
    return total_steep, total_bridge
