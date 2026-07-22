"""
dtm_utils -- shared helpers for the downslope-hazard delineation pipeline.

Everything here used to live as module-level functions inside the main
pipeline script and lean on a pile of implicit globals (srs, projection,
geotransform, the open raster bands, tile layout, ...). To make the
functions callable from a separate script, those shared raster facts are
now bundled into a small GridContext (build it once with
build_grid_context) and passed in explicitly; leaf helpers keep plain
scalar parameters.

Geometry cleanup that composes these primitives -- gap-closing and
simplification -- lives in geom_cleanup.py instead.
"""

import os
import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import geopandas as gpd
import matplotlib.pyplot as plt
import cmcrameri as cmc  # noqa: F401  (registers the "cmc.*" colormaps used below)
from osgeo import gdal, ogr, osr
from scipy.ndimage import binary_dilation
from shapely import wkb as shapely_wkb
from shapely.geometry import Polygon, MultiPolygon
from shapely.ops import unary_union

try:
    from shapely.validation import make_valid as _shapely_make_valid
except ImportError:  # shapely < 2.0
    def _shapely_make_valid(geom):
        return geom.buffer(0)

gdal.UseExceptions()
ogr.UseExceptions()

log = logging.getLogger("downslope_strip")

DIRECTIONS = {
    0: (-1, 0), 1: (-1, 1), 2: (0, 1), 3: (1, 1),
    4: (1, 0), 5: (1, -1), 6: (0, -1), 7: (-1, -1),
}
DIR_ROW = np.array([DIRECTIONS[i][0] for i in range(8)], dtype=np.int8)
DIR_COL = np.array([DIRECTIONS[i][1] for i in range(8)], dtype=np.int8)

gtiff_driver = gdal.GetDriverByName("GTiff")


# ----------------------------------------------------------------------
# Grid context -- the shared raster facts every step needs.
# ----------------------------------------------------------------------
@dataclass
class GridContext:
    """Everything about the working raster grid that the pipeline
    functions need. Build it once via build_grid_context() and pass it
    to any function that used to reach for a module global."""
    srs: Any
    projection: str
    geotransform: tuple
    x_size: int
    y_size: int
    pixel_size_x: float
    pixel_size_y: float
    avg_pixel_size: float
    tile_rows: int
    tile_starts: list
    global_max_steps: int
    margin: int
    dtm_ds: Any
    slope_ds: Any
    aspect_ds: Any
    dtm_band: Any
    slope_band: Any
    aspect_band: Any
    dtm_nodata: Any
    slope_nodata: Any
    aspect_nodata: Any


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


def build_grid_context(dtm_path, slope_path, aspect_path, tile_rows, max_strip_distance_m):
    """Open the three working rasters, verify they share a grid, and
    derive every shared quantity the pipeline steps rely on. The open
    datasets are kept alive inside the returned GridContext so the bands
    stay valid for the whole run."""
    dtm_ds = gdal.Open(dtm_path)
    slope_ds = gdal.Open(slope_path)
    aspect_ds = gdal.Open(aspect_path)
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

    avg_pixel_size = (pixel_size_x + pixel_size_y) / 2.0
    global_max_steps = int(np.ceil(max_strip_distance_m / avg_pixel_size))
    margin = global_max_steps + 1
    log.info("Global max steps: %d (%.2f m/pixel) -> margin: %d px",
             global_max_steps, avg_pixel_size, margin)

    srs = osr.SpatialReference()
    srs.ImportFromWkt(projection)

    tile_starts = list(range(0, y_size, tile_rows))

    return GridContext(
        srs=srs, projection=projection, geotransform=geotransform,
        x_size=x_size, y_size=y_size,
        pixel_size_x=pixel_size_x, pixel_size_y=pixel_size_y, avg_pixel_size=avg_pixel_size,
        tile_rows=tile_rows, tile_starts=tile_starts,
        global_max_steps=global_max_steps, margin=margin,
        dtm_ds=dtm_ds, slope_ds=slope_ds, aspect_ds=aspect_ds,
        dtm_band=dtm_band, slope_band=slope_band, aspect_band=aspect_band,
        dtm_nodata=dtm_band.GetNoDataValue(),
        slope_nodata=slope_band.GetNoDataValue(),
        aspect_nodata=aspect_band.GetNoDataValue(),
    )


# ----------------------------------------------------------------------
# Checkpoint / manifest infrastructure.
# ----------------------------------------------------------------------
def step_done(enabled, skip_existing, *paths):
    """True only if this step is enabled AND skip_existing is on AND
    every one of its checkpoint paths already exists -- i.e. it's safe
    to load the cached result instead of recomputing. A disabled step
    always returns False here, which is what makes the ENABLE_* flag
    override the checkpoint system: the step then falls through to its
    own pass-through/compute branch instead of being loaded as-is."""
    return enabled and skip_existing and all(os.path.exists(p) for p in paths)


def require_step(enabled, step_name):
    """Some steps have no sensible pass-through. Stop the script early
    rather than continuing with an empty/undefined result."""
    if not enabled:
        import sys
        sys.exit(f"{step_name} is disabled but has no pass-through -- enable it to continue.")


def record(run_manifest, step_name, **kwargs):
    """Record what a step produced into the in-memory run manifest."""
    run_manifest["steps"][step_name] = kwargs


def ogr_to_shapely(ogr_geom):
    return shapely_wkb.loads(bytes(ogr_geom.ExportToWkb()))


def shapely_to_ogr(geom):
    return ogr.CreateGeometryFromWkb(geom.wkb)


def save_vector_checkpoint(path, geoms, ctx, attrs_list=None):
    """Save shapely geometries (+ optional per-feature attribute dicts)
    to a single-layer GeoPackage at path, always overwriting."""
    if os.path.exists(path):
        os.remove(path)
    if not geoms:
        # geopandas needs at least a schema; write an empty layer via OGR.
        driver = ogr.GetDriverByName("GPKG")
        ds = driver.CreateDataSource(path)
        ds.CreateLayer("data", srs=ctx.srs, geom_type=ogr.wkbMultiPolygon)
        ds = None
        log.info("  Saved checkpoint: %s (0 features)", path)
        return
    df = pd.DataFrame(attrs_list) if attrs_list else pd.DataFrame(index=range(len(geoms)))
    gdf = gpd.GeoDataFrame(df, geometry=list(geoms), crs=ctx.projection)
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
        gt[3],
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


# ----------------------------------------------------------------------
# Raster derivation (resample / DEM processing / mask creation).
# ----------------------------------------------------------------------
def resample_raster(src_path, out_path, resample_alg, target_res_m):
    if os.path.exists(out_path):
        os.remove(out_path)
    warp_options = gdal.WarpOptions(
        xRes=target_res_m, yRes=target_res_m, resampleAlg=resample_alg,
        format="GTiff", creationOptions=["COMPRESS=LZW", "TILED=YES"],
    )
    ds = gdal.Warp(out_path, src_path, options=warp_options, cropToCutline=True, dstAlpha=True)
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


def derive_from_dtm(dtm_path, out_path, processing, computeEdges=False):
    if os.path.exists(out_path):
        os.remove(out_path)
    ds = gdal.DEMProcessing(out_path, dtm_path, processing, computeEdges=computeEdges)
    if ds is None:
        raise RuntimeError(f"gdal.DEMProcessing('{processing}') failed for {dtm_path} -> {out_path}")
    ds = None


def create_mask_raster(path, ctx, dtype=gdal.GDT_Byte):
    if os.path.exists(path):
        os.remove(path)
    ds = gtiff_driver.Create(path, ctx.x_size, ctx.y_size, 1, dtype,
                             options=["COMPRESS=LZW", "TILED=YES"])
    ds.SetGeoTransform(ctx.geotransform)
    ds.SetProjection(ctx.projection)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(0)
    band.Fill(0)
    ds.FlushCache()
    return ds

def mask_derived_by_dtm(derived_path, dtm_path, out_nodata=-9999.0,
                        tile_rows=1024, dilate_border=True):
    """Force a derived raster to nodata wherever the DTM is invalid, so slope
    and aspect share one nodata footprint. Handles three ways a DTM can flag
    'invalid': a mask/alpha band, a set NoData value, or NaN pixels."""
    dtm_ds = gdal.Open(dtm_path)
    dtm_band = dtm_ds.GetRasterBand(1)
    dtm_nodata = dtm_band.GetNoDataValue()
    mask_band = dtm_band.GetMaskBand()          # covers alpha band / internal mask / nodata
    flags = dtm_band.GetMaskFlags()
    has_real_mask = not (flags & gdal.GMF_ALL_VALID)   # False => every pixel valid, no mask info

    ds = gdal.Open(derived_path, gdal.GA_Update)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(out_nodata)

    x_size, y_size = ds.RasterXSize, ds.RasterYSize
    for tile_start in range(0, y_size, tile_rows):
        core_rows = min(tile_rows, y_size - tile_start)
        dem = dtm_band.ReadAsArray(0, tile_start, x_size, core_rows).astype(np.float32)
        val = band.ReadAsArray(0, tile_start, x_size, core_rows)

        invalid = np.isnan(dem)
        if dtm_nodata is not None and not np.isnan(dtm_nodata):
            invalid |= (dem == dtm_nodata)
        if has_real_mask:
            m = mask_band.ReadAsArray(0, tile_start, x_size, core_rows)
            invalid |= (m == 0)                 # mask==0 means transparent/invalid

        if dilate_border:
            invalid = binary_dilation(invalid, structure=np.ones((3, 3)))
        val[invalid] = out_nodata
        band.WriteArray(val, 0, tile_start)

    band.FlushCache()
    ds = None
    dtm_ds = None

# ----------------------------------------------------------------------
# Directional walker primitives (shared by bridging and strip growth).
# ----------------------------------------------------------------------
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


# ----------------------------------------------------------------------
# Vector helpers (geometry algebra + polygonize + zonal reads).
# ----------------------------------------------------------------------
def polygonize_mask_to_geoms(mask_tif_path, ctx):
    """Polygonize a binary mask (gdal.Polygonize) and return shapely
    geometries for the value==1 features (dropping the background)."""
    mask_ds = gdal.Open(mask_tif_path)
    mask_band = mask_ds.GetRasterBand(1)

    mem_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp")
    mem_layer = mem_ds.CreateLayer("temp", srs=ctx.srs, geom_type=ogr.wkbMultiPolygon)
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


def rasterize_polygon_mask(geom, width, height, sub_geotransform, ctx):
    mask_ds = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(sub_geotransform)
    mask_ds.SetProjection(ctx.projection)

    mem_vec_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp_poly")
    mem_vec_layer = mem_vec_ds.CreateLayer("temp_poly", srs=ctx.srs, geom_type=ogr.wkbMultiPolygon)
    feat = ogr.Feature(mem_vec_layer.GetLayerDefn())
    feat.SetGeometry(shapely_to_ogr(geom))
    mem_vec_layer.CreateFeature(feat)

    gdal.RasterizeLayer(mask_ds, [1], mem_vec_layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    mask_arr = mask_ds.GetRasterBand(1).ReadAsArray()
    mask_ds = None
    mem_vec_ds = None
    return mask_arr


def polygon_zonal_values(geom, band, nodata, ctx):
    """Pixel values of band covered by geom, read from a small
    bounding-box window (not the full raster)."""
    window = polygon_pixel_window(geom, ctx.x_size, ctx.y_size, ctx.geotransform)
    if window is None:
        return None
    col_min, row_min, width, height, sub_geotransform = window
    mask_arr = rasterize_polygon_mask(geom, width, height, sub_geotransform, ctx)
    sub = band.ReadAsArray(col_min, row_min, width, height).astype(np.float32)

    valid = mask_arr == 1
    if nodata is not None:
        valid &= sub != nodata
    valid &= ~np.isnan(sub)
    if not np.any(valid):
        return None
    return sub[valid]


def polygon_downslope_length_m(geom, aspect_band, nodata, ctx):
    """Circular-mean aspect of geom's pixels, and how far geom's own
    vertices span when projected onto that direction."""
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


def rasterize_polygons_with_ids(geoms, poly_ids, path, ctx):
    """Rasterize polygons, burning each one's poly_id into an Int32
    raster -- the label raster the strip-growth walk uses to look up
    each boundary pixel's own step budget."""
    label_ds = create_mask_raster(path, ctx, dtype=gdal.GDT_Int32)
    mem_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp_label")
    mem_layer = mem_ds.CreateLayer("temp_label", srs=ctx.srs, geom_type=ogr.wkbMultiPolygon)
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


# ----------------------------------------------------------------------
# Bridging step -- reconnect terrace-broken slopes across small
# downslope gaps. Whole-step function; pass a GridContext.
# ----------------------------------------------------------------------
def bridge_steep_mask(input_mask_path, output_mask_path, length_tif_path, bridge_distance_m, ctx):
    """Read a binary steep mask and, from every steep pixel whose
    downslope neighbour isn't steep, walk downslope up to
    bridge_distance_m; a steep pixel reached again within that distance
    gets every crossed pixel added as a bridge. Returns
    (total_steep, total_bridge)."""
    from tqdm import tqdm

    avg_pixel_size = ctx.avg_pixel_size
    x_size, y_size = ctx.x_size, ctx.y_size

    bridge_max_steps = int(np.ceil(bridge_distance_m / avg_pixel_size))
    bridge_margin = bridge_max_steps + 1
    log.info("  bridge distance = %s m -> %d steps, margin = %d px", bridge_distance_m, bridge_max_steps, bridge_margin)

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
