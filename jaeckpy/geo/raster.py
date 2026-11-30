"""
Generic raster processing with GDAL. Nothing in here knows what a slope or an aspect is.

Contents:

- ``GridContext``: the shared grid facts (CRS, geotransform, size, tiling) that every step
  needs; ``jaeckpy.geo.terrain.TerrainContext`` extends it with the DTM/slope/aspect bands.
- warping: :func:`resample_raster`, :func:`mask_raster_by_reference`
- mask creation: :func:`create_mask_raster`
- raster <-> vector: :func:`polygonize_mask_to_geoms`, :func:`rasterize_polygon_mask`,
  :func:`rasterize_polygons_with_ids`, :func:`polygon_zonal_values`, :func:`raster_footprint`

Imports ``geometry`` (leaf), never ``terrain`` or ``pipeline``.
"""

# Standard libraries
import os
import logging
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

# Third-party libraries
import numpy as np
from osgeo import gdal, ogr, osr
from scipy.ndimage import binary_dilation
from shapely import wkb as shapely_wkb
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

# Local libraries
from .geometry import dissolve_geoms, make_valid

# Type aliases
GeoTransform = Tuple[float, float, float, float, float, float]
PixelWindow = Tuple[int, int, int, int, GeoTransform]          # col, row, width, height, sub-geotransform

gdal.UseExceptions()
ogr.UseExceptions()

log = logging.getLogger("downslope_strip.raster")

gtiff_driver = gdal.GetDriverByName("GTiff")


# ----------------------------------------------------------------------
# Grid context -- the shared raster facts every step needs.
# ----------------------------------------------------------------------
@dataclass
class GridContext:
    """
    Class that holds everything about the working raster grid, with no reference to what the
    bands mean. Build one with :func:`build_grid_context`, or let
    ``jaeckpy.geo.terrain.build_terrain_context`` return a ``TerrainContext`` (a GridContext
    plus the DTM/slope/aspect bands); every function in this module accepts either.

    :param srs:             spatial reference
    :type srs:              osgeo.osr.SpatialReference
    :param projection:      projection as WKT
    :type projection:       str
    :param geotransform:    GDAL geotransform
    :type geotransform:     tuple of float
    :param x_size:          number of columns
    :type x_size:           int
    :param y_size:          number of rows
    :type y_size:           int
    :param pixel_size_x:    pixel width in m
    :type pixel_size_x:     float
    :param pixel_size_y:    pixel height in m (positive)
    :type pixel_size_y:     float
    :param avg_pixel_size:  mean of pixel width and height in m
    :type avg_pixel_size:   float
    :param tile_rows:       rows per processing tile
    :type tile_rows:        int
    :param tile_starts:     first row of each tile
    :type tile_starts:      list of int
    """
    srs: Any
    projection: str
    geotransform: GeoTransform
    x_size: int
    y_size: int
    pixel_size_x: float
    pixel_size_y: float
    avg_pixel_size: float
    tile_rows: int
    tile_starts: List[int]


def grid_fields(
        ds: gdal.Dataset,
        tile_rows: int,
    ) -> Dict[str, Any]:
    """
    Function to derive the GridContext fields from an open dataset, as a dict, so subclasses
    can splat them: ``TerrainContext(**grid_fields(ds, n), ...)``.

    :param ds:          open raster
    :type ds:           osgeo.gdal.Dataset
    :param tile_rows:   rows per processing tile
    :type tile_rows:    int

    :return:            GridContext fields
    :rtype:             dict
    """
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


def build_grid_context(
        raster_path: str,
        tile_rows: int,
    ) -> GridContext:
    """
    Function to build a GridContext for a single raster, for code that needs the grid but not
    the terrain bands.

    :param raster_path: path to the raster
    :type raster_path:  str
    :param tile_rows:   rows per processing tile
    :type tile_rows:    int

    :return:            grid context
    :rtype:             GridContext
    """
    ds = gdal.Open(raster_path)
    ctx = GridContext(**grid_fields(ds, tile_rows))
    log.info("Raster size: %s x %s @ %s x %s m",
             ctx.x_size, ctx.y_size, ctx.pixel_size_x, ctx.pixel_size_y)
    return ctx


def assert_rasters_aligned(
        datasets: Dict[str, gdal.Dataset],
        tolerance: float = 1e-6,
    ) -> None:
    """
    Function to guard against silently mixing rasters on different grids (e.g. native
    slope/aspect next to a resampled DTM with recomputation disabled). A misalignment would
    otherwise just produce subtly wrong zonal statistics and strip walks, with no error at all.

    :param datasets:    open rasters by name; the first one is the reference
    :type datasets:     dict of osgeo.gdal.Dataset
    :param tolerance:   allowed difference per geotransform coefficient (default: 1e-6)
    :type tolerance:    float

    :raises RuntimeError: if sizes or geotransforms differ
    """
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


def tile_windows(
        ctx: GridContext,
        margin: int = 0,
    ) -> Iterator[Tuple[int, int, int, int, int]]:
    """
    Function to iterate over the processing tiles, optionally with a halo of `margin` rows on
    each side. Use this when adding another tile loop.

    :param ctx:             working grid
    :type ctx:              GridContext
    :param margin:          halo rows on each side (default: 0)
    :type margin:           int

    :return:                per tile: (tile_start, core_rows, read_row_start, read_row_count, core_offset)
    :rtype:                 iterator of tuple of int
    """
    for tile_start in ctx.tile_starts:
        core_rows = min(ctx.tile_rows, ctx.y_size - tile_start)
        read_row_start = max(0, tile_start - margin)
        read_row_end = min(ctx.y_size, tile_start + core_rows + margin)
        yield (tile_start, core_rows, read_row_start,
               read_row_end - read_row_start, tile_start - read_row_start)


# ----------------------------------------------------------------------
# OGR <-> shapely bridge.
# ----------------------------------------------------------------------
def ogr_to_shapely(ogr_geom: ogr.Geometry) -> BaseGeometry:
    """
    Function to convert an OGR geometry to shapely.

    :param ogr_geom:    OGR geometry
    :type ogr_geom:     osgeo.ogr.Geometry

    :return:            shapely geometry
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    return shapely_wkb.loads(bytes(ogr_geom.ExportToWkb()))


def shapely_to_ogr(geom: BaseGeometry) -> ogr.Geometry:
    """
    Function to convert a shapely geometry to OGR.

    :param geom:        shapely geometry
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            OGR geometry
    :rtype:             osgeo.ogr.Geometry
    """
    return ogr.CreateGeometryFromWkb(geom.wkb)


# ----------------------------------------------------------------------
# Warping / mask creation.
# ----------------------------------------------------------------------
def resample_raster(
        src_path: str,
        out_path: str,
        resample_alg: str,
        target_res_m: float,
    ) -> None:
    """
    Function to resample a raster to a new resolution (LZW-compressed, tiled GeoTIFF).
    An existing output file is overwritten.

    :param src_path:        input raster
    :type src_path:         str
    :param out_path:        output raster
    :type out_path:         str
    :param resample_alg:    GDAL resampling algorithm, e.g. "average", "bilinear", "near"
    :type resample_alg:     str
    :param target_res_m:    target pixel size in m
    :type target_res_m:     float

    :raises RuntimeError:   if gdal.Warp fails
    """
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


def create_mask_raster(
        path: str,
        ctx: GridContext,
        dtype: int = gdal.GDT_Byte,
    ) -> gdal.Dataset:
    """
    Function to create an all-zero single-band raster on the grid of `ctx` and return it open
    for writing (set it to None when done). An existing file is overwritten.

    :param path:            output raster
    :type path:             str
    :param ctx:             working grid
    :type ctx:              GridContext
    :param dtype:           GDAL data type (default: gdal.GDT_Byte)
    :type dtype:            int

    :return:                open dataset
    :rtype:                 osgeo.gdal.Dataset
    """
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


def mask_raster_by_reference(
        target_path: str,
        reference_path: str,
        out_nodata: float = -9999.0,
        tile_rows: int = 1024,
        dilate_border: bool = True,
    ) -> None:
    """
    Function to set `target_path` to nodata wherever `reference_path` is invalid, so rasters
    derived from the same source share one nodata footprint. Handles the three ways a
    reference can flag invalid pixels: a mask/alpha band, a NoData value, or NaN.
    ``jaeckpy.geo.terrain.mask_derived_by_dtm`` is the slope/aspect-from-DTM version of this.

    :param target_path:     raster to modify in place
    :type target_path:      str
    :param reference_path:  raster that defines the valid area
    :type reference_path:   str
    :param out_nodata:      nodata value written to the target (default: -9999.0)
    :type out_nodata:       float
    :param tile_rows:       rows processed per block (default: 1024)
    :type tile_rows:        int
    :param dilate_border:   grow the invalid area by one pixel, to drop edge artefacts (default: True)
    :type dilate_border:    bool
    """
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
def polygonize_mask_to_geoms(
        mask_tif_path: str,
        ctx: GridContext,
    ) -> List[BaseGeometry]:
    """
    Function to polygonize a binary mask (gdal.Polygonize) and return the value == 1 features.

    :param mask_tif_path:   binary mask raster
    :type mask_tif_path:    str
    :param ctx:             working grid
    :type ctx:              GridContext

    :return:                polygons of the mask (background dropped)
    :rtype:                 list of shapely.geometry.base.BaseGeometry
    """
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


def polygon_pixel_window(
        geom: BaseGeometry,
        ds_x_size: int,
        ds_y_size: int,
        geotransform: GeoTransform,
        pad: int = 1,
    ) -> Optional[PixelWindow]:
    """
    Function to get the pixel window of a geometry's envelope (+ pad), clipped to the raster.

    :param geom:            geometry
    :type geom:             shapely.geometry.base.BaseGeometry
    :param ds_x_size:       raster width in pixels
    :type ds_x_size:        int
    :param ds_y_size:       raster height in pixels
    :type ds_y_size:        int
    :param geotransform:    raster geotransform
    :type geotransform:     tuple of float
    :param pad:             extra pixels on each side (default: 1)
    :type pad:              int

    :return:                (col_min, row_min, width, height, sub_geotransform), or None if the
                            window is empty
    :rtype:                 tuple
    """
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


def rasterize_polygon_mask(
        geom: BaseGeometry,
        width: int,
        height: int,
        sub_geotransform: GeoTransform,
        ctx: GridContext,
    ) -> np.ndarray:
    """
    Function to rasterize one polygon into a 0/1 mask on a sub-window (ALL_TOUCHED).

    :param geom:                polygon
    :type geom:                 shapely.geometry.base.BaseGeometry
    :param width:               window width in pixels
    :type width:                int
    :param height:              window height in pixels
    :type height:               int
    :param sub_geotransform:    geotransform of the window
    :type sub_geotransform:     tuple of float
    :param ctx:             working grid
    :type ctx:              GridContext

    :return:                    mask, 1 inside the polygon
    :rtype:                     numpy.ndarray
    """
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


def polygon_zonal_values(
        geom: BaseGeometry,
        band: gdal.Band,
        nodata: Optional[float],
        ctx: GridContext,
    ) -> Optional[np.ndarray]:
    """
    Function to read the pixel values of a band covered by a polygon, from a small
    bounding-box window instead of the full raster.

    :param geom:            polygon
    :type geom:             shapely.geometry.base.BaseGeometry
    :param band:            raster band
    :type band:             osgeo.gdal.Band
    :param nodata:          nodata value to ignore (NaN is always ignored)
    :type nodata:           float
    :param ctx:             working grid
    :type ctx:              GridContext

    :return:                valid pixel values, or None if there are none
    :rtype:                 numpy.ndarray
    """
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


def rasterize_polygons_with_ids(
        geoms: Sequence[BaseGeometry],
        poly_ids: Sequence[int],
        path: str,
        ctx: GridContext,
    ) -> None:
    """
    Function to rasterize polygons into an Int32 label raster, burning each polygon's id: the
    label raster the strip-growth walk uses to look up each boundary pixel's own step budget.

    :param geoms:           polygons
    :type geoms:            list of shapely.geometry.base.BaseGeometry
    :param poly_ids:        one id per polygon
    :type poly_ids:         list of int
    :param path:            output raster
    :type path:             str
    :param ctx:             working grid
    :type ctx:              GridContext
    """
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


def raster_footprint(
        raster_path: str,
        target_res_m: Optional[float] = None,
        simplify_tolerance: float = 0.0,
    ) -> BaseGeometry:
    """
    Function to get the polygon of a raster's valid-data footprint, i.e. the study perimeter
    when the DTM was clipped to one.

    Uses the band's mask (alpha band, internal mask or NoData value). If the raster declares
    every pixel valid, the footprint is its extent.

    :param raster_path:         raster
    :type raster_path:          str
    :param target_res_m:        coarsen the mask to this resolution before polygonizing; on a
                                2 m canton-sized DTM a full-resolution trace is slow and needlessly
                                detailed (default: None, full resolution)
    :type target_res_m:         float
    :param simplify_tolerance:  simplification tolerance in m; a pixel-traced outline has about
                                one vertex per boundary step (default: 0.0, none)
    :type simplify_tolerance:   float

    :return:                    footprint polygon
    :rtype:                     shapely.geometry.base.BaseGeometry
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
