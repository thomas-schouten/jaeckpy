"""
Digital terrain analysis: slope/aspect derivation, downslope walks along the aspect,
bridging of terrace-broken steep areas.

All functions take a ``TerrainContext`` (a ``jaeckpy.geo.raster.GridContext`` plus the
DTM/slope/aspect bands), built with :func:`build_terrain_context`.
"""

# Standard libraries
import os
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

# Third-party libraries
import numpy as np
from osgeo import gdal
from shapely.geometry.base import BaseGeometry

# Local libraries
from .geometry import collect_vertices
from .raster import (
    GridContext, grid_fields, assert_rasters_aligned,
    create_mask_raster, polygon_zonal_values, mask_raster_by_reference,
)

gdal.UseExceptions()

log = logging.getLogger("downslope_strip.dtm")

#: Row/column offsets of the 8 neighbours, indexed by direction (0 = N, clockwise in 45° steps).
DIRECTIONS: Dict[int, Tuple[int, int]] = {
    0: (-1, 0), 1: (-1, 1), 2: (0, 1), 3: (1, 1),
    4: (1, 0), 5: (1, -1), 6: (0, -1), 7: (-1, -1),
}
DIR_ROW = np.array([DIRECTIONS[i][0] for i in range(8)], dtype=np.int8)
DIR_COL = np.array([DIRECTIONS[i][1] for i in range(8)], dtype=np.int8)


# ----------------------------------------------------------------------
# Terrain context.
# ----------------------------------------------------------------------
@dataclass
class TerrainContext(GridContext):
    """
    Class that holds a GridContext plus the three working terrain rasters. Because it is a
    GridContext, every ``jaeckpy.geo.raster`` function takes it unchanged; only functions that
    read elevation or aspect need the extra fields.

    :param dtm_ds:              open DTM dataset (kept alive so the bands stay valid)
    :type dtm_ds:               osgeo.gdal.Dataset
    :param slope_ds:            open slope dataset
    :type slope_ds:             osgeo.gdal.Dataset
    :param aspect_ds:           open aspect dataset
    :type aspect_ds:            osgeo.gdal.Dataset
    :param dtm_band:            DTM band
    :type dtm_band:             osgeo.gdal.Band
    :param slope_band:          slope band
    :type slope_band:           osgeo.gdal.Band
    :param aspect_band:         aspect band
    :type aspect_band:          osgeo.gdal.Band
    :param dtm_nodata:          DTM nodata value
    :type dtm_nodata:           float
    :param slope_nodata:        slope nodata value
    :type slope_nodata:         float
    :param aspect_nodata:       aspect nodata value
    :type aspect_nodata:        float
    :param global_max_steps:    maximum walk length in pixels
    :type global_max_steps:     int
    :param margin:              tile halo in rows (global_max_steps + 1)
    :type margin:               int
    """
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


def build_terrain_context(
        dtm_path: str,
        slope_path: str,
        aspect_path: str,
        tile_rows: int,
        max_strip_distance_m: float,
    ) -> TerrainContext:
    """
    Function to open the three working rasters, check that they share a grid, and derive every
    shared quantity the pipeline steps rely on. The open datasets are kept inside the returned
    context so the bands stay valid for the whole run.

    :param dtm_path:                DTM raster
    :type dtm_path:                 str
    :param slope_path:              slope raster (degrees)
    :type slope_path:               str
    :param aspect_path:             aspect raster (degrees, 0 = N)
    :type aspect_path:              str
    :param tile_rows:               rows per processing tile
    :type tile_rows:                int
    :param max_strip_distance_m:    longest downslope walk in m; sets the tile halo
    :type max_strip_distance_m:     float

    :return:                        terrain context
    :rtype:                         TerrainContext

    :raises RuntimeError:           if the rasters are not aligned
    """
    dtm_ds = gdal.Open(dtm_path)
    slope_ds = gdal.Open(slope_path)
    aspect_ds = gdal.Open(aspect_path)
    assert_rasters_aligned({"dtm": dtm_ds, "slope": slope_ds, "aspect": aspect_ds})

    fields = grid_fields(slope_ds, tile_rows)
    log.info("Pixel size (x, y): %s, %s", fields["pixel_size_x"], fields["pixel_size_y"])
    log.info("Raster size: %s x %s", fields["x_size"], fields["y_size"])

    avg_pixel_size = fields["avg_pixel_size"]
    global_max_steps = int(np.ceil(max_strip_distance_m / avg_pixel_size))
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


# NOTE: the old alias ``build_grid_context = build_terrain_context`` was removed here because it
# shadowed ``jaeckpy.geo.raster.build_grid_context`` (a different function). Use
# build_terrain_context for terrain rasters and raster.build_grid_context for a single raster.


# ----------------------------------------------------------------------
# Slope / aspect derivation.
# ----------------------------------------------------------------------
def derive_from_dtm(
        dtm_path: str,
        out_path: str,
        processing: str,
        computeEdges: bool = False,
    ) -> None:
    """
    Function to derive a raster from a DTM with ``gdal.DEMProcessing`` and save it to `out_path`.
    An existing output file is overwritten.

    :param dtm_path:        input DTM
    :type dtm_path:         str
    :param out_path:        output raster
    :type out_path:         str
    :param processing:      "slope", "aspect", "hillshade", "roughness", ...
    :type processing:       str
    :param computeEdges:    whether to compute values at the raster edges (default: False)
    :type computeEdges:     bool

    :raises RuntimeError:   if gdal.DEMProcessing fails
    """
    if os.path.exists(out_path):
        os.remove(out_path)
    ds = gdal.DEMProcessing(out_path, dtm_path, processing, computeEdges=computeEdges)
    if ds is None:
        raise RuntimeError(f"gdal.DEMProcessing('{processing}') failed for {dtm_path} -> {out_path}")
    ds = None


def mask_derived_by_dtm(
        derived_path: str,
        dtm_path: str,
        out_nodata: float = -9999.0,
        tile_rows: int = 1024,
        dilate_border: bool = True,
    ) -> None:
    """
    Function to set a slope/aspect raster to nodata wherever the DTM is invalid, so the two share
    one nodata footprint. Naming wrapper around ``jaeckpy.geo.raster.mask_raster_by_reference``.

    :param derived_path:    slope/aspect raster to modify in place
    :type derived_path:     str
    :param dtm_path:        DTM
    :type dtm_path:         str
    :param out_nodata:      nodata value (default: -9999.0)
    :type out_nodata:       float
    :param tile_rows:       rows processed per block (default: 1024)
    :type tile_rows:        int
    :param dilate_border:   grow the invalid area by one pixel (default: True)
    :type dilate_border:    bool
    """
    return mask_raster_by_reference(derived_path, dtm_path, out_nodata=out_nodata,
                                    tile_rows=tile_rows, dilate_border=dilate_border)


# ----------------------------------------------------------------------
# Directional walker primitives (shared by bridging and strip growth).
# ----------------------------------------------------------------------
def aspect_to_direction_index(aspect_deg_array: np.ndarray) -> np.ndarray:
    """
    Function to convert aspect in degrees to the nearest of the 8 directions in ``DIRECTIONS``.

    :param aspect_deg_array:    aspect in degrees (0 = N, clockwise)
    :type aspect_deg_array:     numpy.ndarray

    :return:                    direction indices 0-7
    :rtype:                     numpy.ndarray of int8
    """
    return (np.round(aspect_deg_array / 45.0).astype(np.int32) % 8).astype(np.int8)


def shift_array(
        arr: np.ndarray,
        d_row: int,
        d_col: int,
        fill_value: Any = False,
    ) -> np.ndarray:
    """
    Function to shift a 2D array by (d_row, d_col) using slicing only (no index arrays, so it
    stays cheap regardless of tile size).

    :param arr:         2D array
    :type arr:          numpy.ndarray
    :param d_row:       row shift
    :type d_row:        int
    :param d_col:       column shift
    :type d_col:        int
    :param fill_value:  value for cells shifted in from outside (default: False)
    :type fill_value:   Any

    :return:            shifted array
    :rtype:             numpy.ndarray
    """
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


def neighbour_in_own_direction(
        value_mask: np.ndarray,
        direction_indices: np.ndarray,
    ) -> np.ndarray:
    """
    Function to look up a boolean mask at each pixel's own downslope neighbour, using 8 cheap
    array shifts instead of full-tile index arrays.

    :param value_mask:          boolean mask
    :type value_mask:           numpy.ndarray
    :param direction_indices:   direction index per pixel (see :func:`aspect_to_direction_index`)
    :type direction_indices:    numpy.ndarray

    :return:                    mask value of each pixel's neighbour in its own direction
    :rtype:                     numpy.ndarray of bool
    """
    result = np.zeros(value_mask.shape, dtype=bool)
    for d in range(8):
        shifted = shift_array(value_mask, int(DIR_ROW[d]), int(DIR_COL[d]), fill_value=False)
        dmask = direction_indices == d
        if np.any(dmask):
            result[dmask] = shifted[dmask]
    return result


def walk_downslope(
        start_rows: np.ndarray,
        start_cols: np.ndarray,
        direction_indices: np.ndarray,
        dtm_tile: np.ndarray,
        tile_y_size: int,
        x_size: int,
        max_steps: int,
        on_advance: Callable[[int, np.ndarray, np.ndarray, np.ndarray, np.ndarray], Optional[np.ndarray]],
        initial_active: Optional[np.ndarray] = None,
        climb_tolerance_m: float = 0.0,
        direction_grid: Optional[np.ndarray] = None,
    ) -> None:
    """
    Function to step outward from (start_rows, start_cols) one pixel at a time along each walk's
    own direction, for up to `max_steps` steps. A walk stops by itself when it would leave the
    tile or step uphill (or onto nodata elevation).

    ``on_advance(step, idx, next_rows, next_cols, next_elev)`` is called once per step with the
    walks that advanced (`idx` are positions in the start arrays). It applies its own side
    effects (write to an output mask, record history, ...) and returns a boolean mask aligned
    with `idx` marking walks that should stop after this step (e.g. reached a target or used up
    a per-walk budget), or None.

    Steering: with `direction_grid` None each walk keeps its start direction, so its path is a
    straight ray in one of the 8 compass directions (fine over short distances). Pass a full-tile
    grid of direction indices to re-read the direction at every cell entered, so the path follows
    the terrain around spurs (about 1.5x the cost per step).

    :param start_rows:          start rows (tile coordinates)
    :type start_rows:           numpy.ndarray of int
    :param start_cols:          start columns
    :type start_cols:           numpy.ndarray of int
    :param direction_indices:   direction index per walk
    :type direction_indices:    numpy.ndarray of int
    :param dtm_tile:            elevations of the tile (NaN = nodata)
    :type dtm_tile:             numpy.ndarray
    :param tile_y_size:         tile height in rows
    :type tile_y_size:          int
    :param x_size:              tile width in columns
    :type x_size:               int
    :param max_steps:           maximum number of steps
    :type max_steps:            int
    :param on_advance:          callback, see above
    :type on_advance:           Callable
    :param initial_active:      which walks start active (default: None, all)
    :type initial_active:       numpy.ndarray of bool
    :param climb_tolerance_m:   allowed rise above the lowest elevation the walk has reached, so
                                walks can cross small obstacles; 0 stops at any rise (default: 0.0)
    :type climb_tolerance_m:    float
    :param direction_grid:      full-tile direction indices for terrain-following walks
                                (default: None, straight rays)
    :type direction_grid:       numpy.ndarray of int
    """
    if direction_grid is not None:
        direction_indices = direction_indices.copy()   # updated in place below
    current_rows = start_rows.copy()
    current_cols = start_cols.copy()
    current_elev = dtm_tile[current_rows, current_cols].copy()
    min_elev = current_elev.copy()      # lowest point each walk has reached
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
        floor_elev = min_elev[valid_idx]
        going_uphill_or_nodata = ((next_elev - floor_elev) > climb_tolerance_m) | np.isnan(next_elev)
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
        min_elev[ok_idx] = np.minimum(min_elev[ok_idx], ok_next_elev)
        if direction_grid is not None:
            direction_indices[ok_idx] = direction_grid[ok_next_rows, ok_next_cols]
        if stop_now_mask is not None and np.any(stop_now_mask):
            active[ok_idx[stop_now_mask]] = False


# ----------------------------------------------------------------------
# Aspect-derived polygon measure.
# ----------------------------------------------------------------------
def polygon_downslope_length_m(
        geom: BaseGeometry,
        aspect_band: gdal.Band,
        nodata: Optional[float],
        ctx: Any,
    ) -> Optional[float]:
    """
    Function to measure how far a polygon extends along its mean downslope direction: the
    circular-mean aspect of its pixels, and the span of its vertices projected onto that direction.

    :param geom:                polygon
    :type geom:                 shapely.geometry.base.BaseGeometry
    :param aspect_band:         aspect band
    :type aspect_band:          osgeo.gdal.Band
    :param nodata:              aspect nodata value
    :type nodata:               float
    :param ctx:                 grid or terrain context
    :type ctx:                  jaeckpy.geo.raster.GridContext

    :return:                    downslope length in m, or None without valid aspect pixels
    :rtype:                     float
    """
    vals = polygon_zonal_values(geom, aspect_band, nodata, ctx)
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


# ----------------------------------------------------------------------
# Bridging step -- reconnect terrace-broken slopes across small
# downslope gaps. Whole-step function; pass a TerrainContext.
# ----------------------------------------------------------------------
def bridge_steep_mask(
        input_mask_path: str,
        output_mask_path: str,
        length_tif_path: str,
        bridge_distance_m: float,
        ctx: TerrainContext,
    ) -> Tuple[int, int]:
    """
    Function to reconnect terrace-broken slopes across small downslope gaps: from every steep
    pixel whose downslope neighbour is not steep, walk downslope up to `bridge_distance_m`; if a
    steep pixel is reached again within that distance, every crossed pixel becomes a bridge.

    :param input_mask_path:     binary steep-area mask
    :type input_mask_path:      str
    :param output_mask_path:    output mask (steep + bridges)
    :type output_mask_path:     str
    :param length_tif_path:     output raster with the bridge length in m per bridge pixel
    :type length_tif_path:      str
    :param bridge_distance_m:   longest gap to bridge in m
    :type bridge_distance_m:    float
    :param ctx:                 terrain context
    :type ctx:                  TerrainContext

    :return:                    number of steep pixels and number of bridge pixels
    :rtype:                     tuple of int
    """
    from tqdm import tqdm

    avg_pixel_size = ctx.avg_pixel_size
    x_size, y_size = ctx.x_size, ctx.y_size

    bridge_max_steps = int(np.ceil(bridge_distance_m / avg_pixel_size))
    bridge_margin = bridge_max_steps + 1
    log.info("  bridge distance = %s m -> %d steps, margin = %d px",
             bridge_distance_m, bridge_max_steps, bridge_margin)

    in_ds = gdal.Open(input_mask_path)
    in_band = in_ds.GetRasterBand(1)
    out_ds = create_mask_raster(output_mask_path, ctx)
    out_band = out_ds.GetRasterBand(1)
    length_ds = create_mask_raster(length_tif_path, ctx, dtype=gdal.GDT_Float32)
    length_band = length_ds.GetRasterBand(1)

    total_steep = 0
    total_bridge = 0

    for tile_start in tqdm(ctx.tile_starts, desc="Bridging"):
        core_rows = min(ctx.tile_rows, y_size - tile_start)
        read_row_start = max(0, tile_start - bridge_margin)
        read_row_end = min(y_size, tile_start + core_rows + bridge_margin)
        read_row_count = read_row_end - read_row_start
        core_offset = tile_start - read_row_start
        tile_y_size = read_row_count

        steep_tile_mask = in_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(bool)
        bridge_tile_mask = np.zeros_like(steep_tile_mask, dtype=bool)
        bridge_length_tile = np.zeros(steep_tile_mask.shape, dtype=np.float32)

        if np.any(steep_tile_mask):
            aspect_tile = ctx.aspect_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
            dtm_tile = ctx.dtm_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)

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
