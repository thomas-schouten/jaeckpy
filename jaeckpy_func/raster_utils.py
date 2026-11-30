"""
raster_utils -- generic raster processing. Nothing in here knows what a
slope or an aspect is.

Contents:
  * GridContext      the shared grid facts (CRS, geotransform, size, tiling)
                     that every step needs. dtm_utils.TerrainContext extends
                     it with the DTM/slope/aspect bands.
  * warping          resample_raster, mask_raster_by_reference
  * mask creation    create_mask_raster
  * raster <-> vector  polygonize_mask_to_geoms, rasterize_polygon_mask,
                     rasterize_polygons_with_ids, polygon_zonal_values

Imports geom_utils (leaf), never dtm_utils or pipeline_utils.
"""

import os
import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
from osgeo import gdal, ogr, osr
from scipy.ndimage import binary_dilation
from shapely import wkb as shapely_wkb
from shapely.geometry import box

from geom_utils import dissolve_geoms, make_valid

gdal.UseExceptions()
ogr.UseExceptions()

log = logging.getLogger("downslope_strip.raster")

gtiff_driver = gdal.GetDriverByName("GTiff")


# ----------------------------------------------------------------------
# Grid context -- the shared raster facts every step needs.
# ----------------------------------------------------------------------
@dataclass
class GridContext:
    """Everything about the working raster grid, with no reference to what
    the bands mean. Build one with build_grid_context(), or let
    dtm_utils.build_terrain_context() hand you a TerrainContext, which is a
    GridContext plus the DTM/slope/aspect bands -- every function in this
    module accepts either."""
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


def grid_fields(ds, tile_rows):
    """The GridContext fields derived from an open dataset, as a dict, so
    subclasses can splat them: TerrainContext(**grid_fields(ds, n), ...)."""
    geotransform = ds.GetGeoTransform()
    projection = ds.GetProjection()
    pixel_size_x = geotransform[1]
    pixel_size_y = abs(geotransform[5])
    x_size, y_size = ds.RasterXSize, ds.RasterYSize

    srs = osr.SpatialReference()
    srs.ImportFromWkt(projection)

    return dict(
        srs=srs, projection=projection, geotransform=geotransform,
        x_size=x_size, y_size=y_size,
        pixel_size_x=pixel_size_x, pixel_size_y=pixel_size_y,
        avg_pixel_size=(pixel_size_x + pixel_size_y) / 2.0,
        tile_rows=tile_rows,
        tile_starts=list(range(0, y_size, tile_rows)),
    )


def build_grid_context(raster_path, tile_rows):
    """GridContext for a single raster -- for code that needs the grid but
    not the terrain bands."""
    ds = gdal.Open(raster_path)
    ctx = GridContext(**grid_fields(ds, tile_rows))
    log.info("Raster size: %s x %s @ %s x %s m",
             ctx.x_size, ctx.y_size, ctx.pixel_size_x, ctx.pixel_size_y)
    return ctx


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


def tile_windows(ctx, margin=0):
    """Yield (tile_start, core_rows, read_row_start, read_row_count,
    core_offset) for each tile, optionally with a halo of `margin` rows on
    each side. The tile loops in the pipeline all recompute this by hand;
    use this if you add another one."""
    for tile_start in ctx.tile_starts:
        core_rows = min(ctx.tile_rows, ctx.y_size - tile_start)
        read_row_start = max(0, tile_start - margin)
        read_row_end = min(ctx.y_size, tile_start + core_rows + margin)
        yield (tile_start, core_rows, read_row_start,
               read_row_end - read_row_start, tile_start - read_row_start)


# ----------------------------------------------------------------------
# OGR <-> shapely bridge.
# ----------------------------------------------------------------------
def ogr_to_shapely(ogr_geom):
    return shapely_wkb.loads(bytes(ogr_geom.ExportToWkb()))


def shapely_to_ogr(geom):
    return ogr.CreateGeometryFromWkb(geom.wkb)


# ----------------------------------------------------------------------
# Warping / mask creation.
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


def create_mask_raster(path, ctx, dtype=gdal.GDT_Byte):
    """Create an all-zero single-band raster on ctx's grid and return it
    open for writing (caller sets the band to None when done)."""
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


def mask_raster_by_reference(target_path, reference_path, out_nodata=-9999.0,
                             tile_rows=1024, dilate_border=True):
    """Force `target_path` to nodata wherever `reference_path` is invalid, so
    rasters derived from the same source share one nodata footprint. Handles
    the three ways a reference can flag 'invalid': a mask/alpha band, a set
    NoData value, or NaN pixels.

    Generic in both arguments; dtm_utils.mask_derived_by_dtm is the
    slope/aspect-from-DTM spelling of it."""
    ref_ds = gdal.Open(reference_path)
    ref_band = ref_ds.GetRasterBand(1)
    ref_nodata = ref_band.GetNoDataValue()
    mask_band = ref_band.GetMaskBand()          # covers alpha band / internal mask / nodata
    flags = ref_band.GetMaskFlags()
    has_real_mask = not (flags & gdal.GMF_ALL_VALID)   # False => every pixel valid, no mask info

    ds = gdal.Open(target_path, gdal.GA_Update)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(out_nodata)

    x_size, y_size = ds.RasterXSize, ds.RasterYSize
    for tile_start in range(0, y_size, tile_rows):
        core_rows = min(tile_rows, y_size - tile_start)
        ref = ref_band.ReadAsArray(0, tile_start, x_size, core_rows).astype(np.float32)
        val = band.ReadAsArray(0, tile_start, x_size, core_rows)

        invalid = np.isnan(ref)
        if ref_nodata is not None and not np.isnan(ref_nodata):
            invalid |= (ref == ref_nodata)
        if has_real_mask:
            m = mask_band.ReadAsArray(0, tile_start, x_size, core_rows)
            invalid |= (m == 0)                 # mask==0 means transparent/invalid

        if dilate_border:
            invalid = binary_dilation(invalid, structure=np.ones((3, 3)))
        val[invalid] = out_nodata
        band.WriteArray(val, 0, tile_start)

    band.FlushCache()
    ds = None
    ref_ds = None


# ----------------------------------------------------------------------
# Raster <-> vector on the working grid.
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


def raster_footprint(raster_path, target_res_m=None, simplify_tolerance=0.0):
    """Polygon of a raster's valid-data footprint -- the study perimeter, when
    the DTM was clipped to one.

    Uses the band's mask (alpha band, internal mask or NoData value). If the
    raster declares every pixel valid, the footprint is just its extent.

    target_res_m coarsens the mask with a decimated read before polygonizing;
    on a 2 m canton-sized DTM, tracing the footprint at full resolution is
    both slow and needlessly detailed. simplify_tolerance thins the result
    further (a footprint traced from pixels has ~1 vertex per boundary step).
    """
    ds = gdal.Open(raster_path)
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)

    x_size, y_size = ds.RasterXSize, ds.RasterYSize
    minx, maxy = gt[0], gt[3]
    maxx, miny = minx + x_size * gt[1], maxy + y_size * gt[5]

    if band.GetMaskFlags() & gdal.GMF_ALL_VALID:
        log.info("  %s declares all pixels valid -- footprint is the full extent.",
                 os.path.basename(raster_path))
        return box(minx, miny, maxx, maxy)

    scale = 1
    if target_res_m:
        scale = max(1, int(round(target_res_m / abs(gt[1]))))
    w, h = max(1, x_size // scale), max(1, y_size // scale)
    mask = band.GetMaskBand().ReadAsArray(buf_xsize=w, buf_ysize=h)

    mem = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
    mem.SetGeoTransform((gt[0], gt[1] * x_size / w, 0, gt[3], 0, gt[5] * y_size / h))
    mem.SetProjection(ds.GetProjection())
    mem_band = mem.GetRasterBand(1)
    mem_band.WriteArray((mask > 0).astype(np.uint8))

    srs = osr.SpatialReference()
    srs.ImportFromWkt(ds.GetProjection())
    vec_ds = ogr.GetDriverByName("Memory").CreateDataSource("footprint")
    layer = vec_ds.CreateLayer("footprint", srs=srs, geom_type=ogr.wkbMultiPolygon)
    layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
    gdal.Polygonize(mem_band, mem_band, layer, 0, [], callback=None)

    layer.SetAttributeFilter("value = 1")
    parts = [ogr_to_shapely(f.GetGeometryRef()) for f in layer]
    vec_ds = None
    mem = None
    ds = None

    if not parts:
        log.warning("  %s has no valid pixels -- falling back to its extent.",
                    os.path.basename(raster_path))
        return box(minx, miny, maxx, maxy)

    footprint = make_valid(dissolve_geoms(parts))
    if simplify_tolerance:
        footprint = make_valid(footprint.simplify(simplify_tolerance, preserve_topology=True))
    log.info("  Footprint of %s: %.1f km2, %d part(s)", os.path.basename(raster_path),
             footprint.area / 1e6, len(getattr(footprint, "geoms", [footprint])))
    return footprint


def _resample_closed(xy, step):
    """Uniform arc-length resample of a closed ring (no closing duplicate)."""
    loop = np.vstack([xy, xy[0]])
    d = np.r_[0.0, np.cumsum(np.hypot(*np.diff(loop, axis=0).T))]
    if d[-1] == 0:
        return xy
    n = max(12, int(np.ceil(d[-1] / step)))
    s = np.linspace(0, d[-1], n, endpoint=False)
    return np.c_[np.interp(s, d, loop[:, 0]), np.interp(s, d, loop[:, 1])]


def _bilin(field, sub_gt, xy):
    """Bilinear sample of a 2-D array at world coords xy (nan outside)."""
    H, W = field.shape
    c = (xy[:, 0] - sub_gt[0]) / sub_gt[1] - 0.5
    r = (xy[:, 1] - sub_gt[3]) / sub_gt[5] - 0.5
    c0, r0 = np.floor(c).astype(int), np.floor(r).astype(int)
    out = np.full(len(xy), np.nan)
    for i, (ci, ri, fc, fr) in enumerate(zip(c0, r0, c - c0, r - r0)):
        cc = np.clip([ci, ci + 1], 0, W - 1)
        rr = np.clip([ri, ri + 1], 0, H - 1)
        v = np.array([field[rr[0], cc[0]], field[rr[0], cc[1]],
                      field[rr[1], cc[0]], field[rr[1], cc[1]]], float)
        w = np.array([(1-fc)*(1-fr), fc*(1-fr), (1-fc)*fr, fc*fr])
        m = ~np.isnan(v)
        if m.any():
            out[i] = (v[m] * w[m]).sum() / w[m].sum()
    return out