"""
1. Load the slope raster, create a binary mask of slope > 25 degrees
   ("Auslösungsgebiet" candidates).
2. Polygonize that raw steep mask, then apply two independent filters to
   each individual candidate polygon, in order:
     a) minimum area (m²)
     b) minimum elevation range (max - min elevation within the polygon)
   Only polygons that pass BOTH filters survive.
3. Dissolve the surviving "Auslösungsgebiet" polygons together, close
   small gaps between them (<= GAP_CLOSE_DISTANCE_M apart), and remove
   any interior rings (holes) so the final source-area polygons have no
   internal gaps. This has to happen BEFORE the downslope strip is
   generated, because the strip length (see step 4) depends on the
   *final* shape of each polygon, not the raw pre-dissolve fragments.
4. For each final "Auslösungsgebiet" polygon, compute its own downslope
   (fall-line) extent -- i.e. how far it stretches in its local mean
   aspect direction -- and derive a per-polygon Auslaufstreifen length:
       strip_length = min(STRIP_LENGTH_RATIO * downslope_extent_m,
                           MAX_STRIP_DISTANCE_M)
   Then, ONLY from the boundary of the (filtered + dissolved) steep
   mask, walk outward in raster space along the local downslope (aspect)
   direction, one pixel-step at a time, up to that polygon's own strip
   length, stopping early if the next step's elevation is higher than
   the current step's (i.e. don't extend uphill). This produces the
   "Auslaufstreifen" strip mask.
5. Keep the (filtered/dissolved) steep-area mask and the downslope-strip
   mask SEPARATE (the strip mask only contains pixels added by the walk,
   not the original steep pixels).
6. Polygonize the strip mask, dissolve it too (and drop holes), and save
   both categories as one layer, for the caller to merge/use as needed
   later. Simplifying and smoothing the final geometry (cosmetic corner
   rounding) is intentionally left to a separate QGIS script -- it's a
   distinct concern from the dissolve/gap/hole cleanup done here, which
   feeds directly into the strip-length calculation and therefore has
   to happen in this script.

NOTE ON TERRACE-LIKE STEPS IN THE DEM: some steep slopes contain small
flat terrace treads that break the slope-threshold mask into disjoint
strips with small downslope gaps between them, even though physically
it's one continuous slope. This is fixed with the SAME directional-walk
idea used for the Auslaufstreifen, applied to the raw steep mask before
anything else happens: from every steep pixel whose immediate downslope
neighbour is NOT steep, walk downslope (never uphill) up to
BRIDGE_SEARCH_DISTANCE_M; if a steep pixel is reached again within that
distance, every pixel crossed in between gets added to the steep mask
as a "bridge", reconnecting the two patches into one before they're
ever polygonized. This has to happen before the area/elevation filters
-- otherwise a terrace could chop one real slope into several patches
that are each individually too small to survive MIN_POLYGON_AREA_M2,
and they'd be discarded before ever getting reconnected.

This is implemented with NumPy array operations (vectorized across all
mask pixels at each step) rather than per-pixel Python loops, to keep
it tractable for large rasters. The per-polygon zonal stats (elevation
range, mean aspect, mean slope) are done with small, per-feature
bounding-box reads (not full-raster reads), so they also stay tractable
for large rasters with many polygons.

----------------------------------------------------------------------
MEMORY-OPTIMIZATION NOTES (this version)
----------------------------------------------------------------------
Two independent changes were made to fix a MemoryError on large rasters:

A) RESAMPLE TO A COARSER RESOLUTION UP FRONT (default 1.0 m).
   Going from 0.5 m to 1.0 m pixels quarters the pixel count of every
   tile, and therefore quarters the memory used by every array built
   from it, everywhere downstream. Slope and elevation are resampled
   with bilinear interpolation; aspect is resampled with NEAREST
   NEIGHBOUR, because aspect is a circular quantity (0 deg and 360 deg
   are the same direction) and averaging it with bilinear/cubic would
   produce wrong values near the 0/360 wrap-around. Set
   RESAMPLE_TO_TARGET_RES = False below to disable this and use the
   input rasters at native resolution (only do this if you have enough
   RAM headroom and/or have shrunk TILE_ROWS accordingly).

B) REMOVED THE FULL-TILE INDEX ARRAYS THAT CAUSED THE MemoryError.
   The original "is my downslope neighbour steep?" check built several
   FULL-TILE, int64 index arrays (row indices, col indices, shifted row
   indices, shifted col indices) and then fancy-indexed with a
   flattened boolean mask -- for a large tile that is many separate
   ~300 MB allocations alive at once. Since the possible directions are
   only the 8 compass offsets in DIRECTIONS, the same "neighbour in my
   downslope direction" lookup can be built with plain array shifts
   (slicing, no index arrays at all) done once per direction (8 cheap
   boolean-array shifts) instead of once per pixel via fancy indexing.
   This is the `shift_array` helper below and replaces the
   next_is_steep_full computation in build_bridged_steep_mask.
   Index arrays that remain (e.g. the boundary-pixel walk state, which
   is only as large as the number of boundary pixels, not the whole
   tile) were also narrowed from the NumPy default int64 to int32/int8
   to cut their footprint further.

If you still hit a MemoryError after both changes (e.g. on an
extremely wide raster), lower TILE_ROWS and/or add column-tiling too
(the row-tiling here already keeps memory roughly proportional to
TILE_ROWS * x_size, so halving TILE_ROWS halves per-tile memory).

Requirements:
    conda install -c conda-forge gdal numpy scipy tqdm
"""

# %%
# ----------------------------------------------------------------------
# 0. IMPORT LIBRARIES
# ----------------------------------------------------------------------

import os
import numpy as np
from osgeo import gdal, ogr, osr
from scipy.ndimage import binary_erosion
from tqdm import tqdm

gdal.UseExceptions()
ogr.UseExceptions()

# %%
# ----------------------------------------------------------------------
# 1. CONFIGURATION
# ----------------------------------------------------------------------

SLOPE_FILE = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\4_Raster\DTM_swissALTI3D_ZSR_slope.tif"
ASPECT_FILE = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\4_Raster\DTM_swissALTI3D_ZSR_aspect.tif"
ELEVATION_FILE = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\4_Raster\DTM_swissALTI3D_ZSR.tif"

OUTPUT_TYPE = "shp"
output_dir = os.path.dirname(SLOPE_FILE)
OUTPUT_VECTOR = os.path.join(output_dir, f"Hangmuren_ZSR.{OUTPUT_TYPE}")

LOCAL_SCRATCH_DIR = r"C:\Temp\downslope_strip_scratch"
STEEP_MASK_TIF = os.path.join(LOCAL_SCRATCH_DIR, "steep_mask_raw.tif")
FILTERED_STEEP_LABEL_TIF = os.path.join(LOCAL_SCRATCH_DIR, "steep_label_filtered.tif")
STRIP_MASK_TIF = os.path.join(LOCAL_SCRATCH_DIR, "strip_mask.tif")
LOCAL_OUTPUT_VECTOR = os.path.join(LOCAL_SCRATCH_DIR, f"Hangmuren_ZSR.{OUTPUT_TYPE}")

# --- NEW: resample inputs to a coarser resolution before doing anything
#     else, purely to keep memory tractable. See module docstring
#     section (A) above. ---
RESAMPLE_TO_TARGET_RES = True
TARGET_RESOLUTION_M = 1.0
RESAMPLED_SLOPE_TIF = os.path.join(LOCAL_SCRATCH_DIR, f"slope_{TARGET_RESOLUTION_M:g}m.tif")
RESAMPLED_ASPECT_TIF = os.path.join(LOCAL_SCRATCH_DIR, f"aspect_{TARGET_RESOLUTION_M:g}m.tif")
RESAMPLED_DTM_TIF = os.path.join(LOCAL_SCRATCH_DIR, f"dtm_{TARGET_RESOLUTION_M:g}m.tif")

SLOPE_THRESHOLD_DEG = 25.0

# --- bridge small downslope gaps in the RAW steep mask caused by terrace-
#     like flat treads interrupting an otherwise continuous slope. Applied
#     BEFORE polygonizing/filtering (see module docstring for why). ---
#
# BRIDGE_SEARCH_DISTANCE_M is the actual max distance searched. Because the
# walk either succeeds within its step budget or it doesn't, a search at
# a larger distance is always a strict superset of the same search at a
# smaller distance -- every gap a 5m search would close, a 10m search
# also closes, plus whatever additionally needs the extra reach. So
# rather than running two fixed distances and unioning them (which would
# just reproduce the larger one), this runs ONE search at
# BRIDGE_SEARCH_DISTANCE_M and, per bridge, records how far it actually
# had to reach -- see BRIDGE_LENGTH_TIF below. That gives you the
# per-slope "cumulative" result you want without hand-picking one
# distance for the whole raster, plus an auditable record of which
# specific connections relied on a short vs. a long reach.
BRIDGE_SEARCH_DISTANCE_M = 10.0
# purely a QA/visualization threshold below -- doesn't change which
# pixels get bridged, only how you'd choose to colour/inspect them
# afterwards in the length raster (bridges <= this are "confident";
# longer ones are worth a visual spot-check, same idea as your terrace
# screenshot)
BRIDGE_CONFIDENT_DISTANCE_M = 5.0
BRIDGE_LENGTH_TIF = os.path.join(LOCAL_SCRATCH_DIR, "steep_bridge_length_m.tif")  # diagnostic only, not used downstream

# --- polygon-level filters, applied to each "Auslösungsgebiet" candidate ---
MIN_POLYGON_AREA_M2 = 50.0
MIN_ELEV_DIFF_M = 5.0        # <-- set to whatever threshold you need

# --- cleanup applied to the surviving "Auslösungsgebiet" polygons BEFORE
#     the downslope strip is generated. This is a general, DIRECTION-
#     AGNOSTIC safety net for small gaps left over after bridging (e.g.
#     from polygonize's diagonal-touch artifacts) -- the terrace case
#     above is handled separately and more precisely by BRIDGE_SEARCH_DISTANCE_M. ---
GAP_CLOSE_DISTANCE_M = 5.0   # close gaps <= this far apart between polygons
                              # (symmetric buffer-close, any direction)

# --- Auslaufstreifen (downslope strip) length, PER Auslösungsgebiet
#     polygon: strip_length = min(STRIP_LENGTH_RATIO * downslope_extent_m,
#     MAX_STRIP_DISTANCE_M). downslope_extent_m is how far that polygon's
#     own geometry stretches along its local mean aspect direction. ---
STRIP_LENGTH_RATIO = 0.5     # <-- adjust this ratio as needed
MAX_STRIP_DISTANCE_M = 20.0  # hard cap, regardless of ratio/extent

TILE_ROWS = 1024   # core tile height in pixels, before adding margin
                    # (memory per tile scales ~ TILE_ROWS * x_size; lower
                    # this further if you still run out of memory)

# %%
# ----------------------------------------------------------------------
# 2. Resample inputs (optional) and open rasters (metadata only — no
#    full ReadAsArray yet)
# ----------------------------------------------------------------------

os.makedirs(LOCAL_SCRATCH_DIR, exist_ok=True)


def resample_raster(src_path, out_path, resample_alg, target_res_m):
    """Resample src_path to target_res_m x target_res_m pixels using the
    given GDAL resample algorithm, writing a new GeoTIFF at out_path.
    Returns the opened output dataset (also leaves it on disk for
    inspection/reuse)."""
    if os.path.exists(out_path):
        os.remove(out_path)
    warp_options = gdal.WarpOptions(
        xRes=target_res_m,
        yRes=target_res_m,
        resampleAlg=resample_alg,
        format="GTiff",
        creationOptions=["COMPRESS=LZW", "TILED=YES"],
    )
    ds = gdal.Warp(out_path, src_path, options=warp_options)
    if ds is None:
        raise RuntimeError(f"gdal.Warp failed for {src_path} -> {out_path}")
    return ds


if RESAMPLE_TO_TARGET_RES:
    print(f"Resampling inputs to {TARGET_RESOLUTION_M} m (slope/DTM: bilinear, "
          f"aspect: nearest-neighbour, since aspect is circular)...")
    slope_ds = resample_raster(SLOPE_FILE, RESAMPLED_SLOPE_TIF, gdal.GRA_Bilinear, TARGET_RESOLUTION_M)
    aspect_ds = resample_raster(ASPECT_FILE, RESAMPLED_ASPECT_TIF, gdal.GRA_NearestNeighbour, TARGET_RESOLUTION_M)
    dtm_ds = resample_raster(ELEVATION_FILE, RESAMPLED_DTM_TIF, gdal.GRA_Bilinear, TARGET_RESOLUTION_M)
else:
    slope_ds = gdal.Open(SLOPE_FILE)
    aspect_ds = gdal.Open(ASPECT_FILE)
    dtm_ds = gdal.Open(ELEVATION_FILE)

geotransform = slope_ds.GetGeoTransform()
projection = slope_ds.GetProjection()
pixel_size_x = geotransform[1]
pixel_size_y = abs(geotransform[5])
print("Pixel size (x, y):", pixel_size_x, pixel_size_y)

x_size = slope_ds.RasterXSize
y_size = slope_ds.RasterYSize
print("Raster size:", x_size, "x", y_size)

slope_band = slope_ds.GetRasterBand(1)
aspect_band = aspect_ds.GetRasterBand(1)
dtm_band = dtm_ds.GetRasterBand(1)
dtm_nodata = dtm_band.GetNoDataValue()
aspect_nodata = aspect_band.GetNoDataValue()
slope_nodata = slope_band.GetNoDataValue()

avg_pixel_size = (pixel_size_x + pixel_size_y) / 2.0
GLOBAL_MAX_STEPS = int(np.ceil(MAX_STRIP_DISTANCE_M / avg_pixel_size))
MARGIN = GLOBAL_MAX_STEPS + 1
print("Global max steps:", GLOBAL_MAX_STEPS, f"({avg_pixel_size:.2f} m/pixel) -> margin:", MARGIN, "px")

srs = osr.SpatialReference()
srs.ImportFromWkt(projection)

DIRECTIONS = {
    0: (-1, 0), 1: (-1, 1), 2: (0, 1), 3: (1, 1),
    4: (1, 0), 5: (1, -1), 6: (0, -1), 7: (-1, -1),
}
DIR_ROW = np.array([DIRECTIONS[i][0] for i in range(8)], dtype=np.int8)
DIR_COL = np.array([DIRECTIONS[i][1] for i in range(8)], dtype=np.int8)

def aspect_to_direction_index(aspect_deg_array):
    # int8 is plenty (values are 0..7) and is 1/8th the memory of the
    # NumPy default int64 for these full-tile-sized arrays.
    return (np.round(aspect_deg_array / 45.0).astype(np.int32) % 8).astype(np.int8)


def shift_array(arr, d_row, d_col, fill_value=False):
    """Return arr shifted by (d_row, d_col) in array space (i.e. the
    value that used to be at [r - d_row, c - d_col] is now at [r, c]),
    with fill_value used for cells that shifted in from outside the
    array. Pure slicing -- no index arrays, no fancy indexing, so this
    is cheap regardless of tile size (unlike building explicit
    row/col coordinate arrays for every pixel)."""
    out = np.full_like(arr, fill_value)

    src_row_start = max(0, -d_row)
    src_row_end = arr.shape[0] - max(0, d_row)
    dst_row_start = max(0, d_row)
    dst_row_end = arr.shape[0] - max(0, -d_row)

    src_col_start = max(0, -d_col)
    src_col_end = arr.shape[1] - max(0, d_col)
    dst_col_start = max(0, d_col)
    dst_col_end = arr.shape[1] - max(0, -d_col)

    if src_row_end <= src_row_start or src_col_end <= src_col_start:
        return out  # shift larger than the array itself

    out[dst_row_start:dst_row_end, dst_col_start:dst_col_end] = \
        arr[src_row_start:src_row_end, src_col_start:src_col_end]
    return out


def neighbour_in_own_direction(value_mask, direction_indices):
    """For every pixel, look up value_mask at the neighbour that lies in
    THAT pixel's own direction_indices direction (0..7, per DIRECTIONS).
    Cells whose neighbour falls outside the array read as False.

    Replaces the old approach of building full-tile int64 row/col index
    arrays and fancy-indexing with a flattened boolean mask (which is
    what caused the MemoryError -- several ~300 MB int64 arrays alive
    at once on a large tile). This does the same lookup with 8 cheap
    boolean-array shifts (one per possible direction) instead."""
    result = np.zeros(value_mask.shape, dtype=bool)
    for d in range(8):
        d_row = int(DIR_ROW[d])
        d_col = int(DIR_COL[d])
        shifted = shift_array(value_mask, d_row, d_col, fill_value=False)
        dmask = direction_indices == d
        if np.any(dmask):
            result[dmask] = shifted[dmask]
    return result

# ----------------------------------------------------------------------
# 3. Helpers: raster creation, per-polygon zonal-stat plumbing, geometry
#    cleanup (dissolve / hole removal)
# ----------------------------------------------------------------------

gtiff_driver = gdal.GetDriverByName("GTiff")

def create_mask_raster(path, x_size, y_size, geotransform, projection,
                        dtype=gdal.GDT_Byte):
    if os.path.exists(path):
        os.remove(path)
    ds = gtiff_driver.Create(
        path, x_size, y_size, 1, dtype,
        options=["COMPRESS=LZW", "TILED=YES"]
    )
    ds.SetGeoTransform(geotransform)
    ds.SetProjection(projection)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(0)
    band.Fill(0)
    ds.FlushCache()
    return ds


def collect_vertices(geom):
    """Flatten all vertex coordinates out of a Polygon or MultiPolygon
    (exterior + interior rings, all parts)."""
    coords = []
    gtype = geom.GetGeometryType()
    if gtype in (ogr.wkbPolygon, ogr.wkbPolygon25D):
        for i in range(geom.GetGeometryCount()):
            ring = geom.GetGeometryRef(i)
            coords.extend(ring.GetPoints())
    elif gtype in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D):
        for i in range(geom.GetGeometryCount()):
            coords.extend(collect_vertices(geom.GetGeometryRef(i)))
    else:
        pts = geom.GetPoints()
        if pts:
            coords.extend(pts)
    return coords


def remove_holes(geom):
    """Rebuild geom keeping only exterior rings, dropping any interior
    rings (holes), recursively for MultiPolygons."""
    gtype = geom.GetGeometryType()
    if gtype in (ogr.wkbPolygon, ogr.wkbPolygon25D):
        new_poly = ogr.Geometry(ogr.wkbPolygon)
        new_poly.AddGeometry(geom.GetGeometryRef(0).Clone())
        return new_poly
    elif gtype in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D):
        new_multi = ogr.Geometry(ogr.wkbMultiPolygon)
        for i in range(geom.GetGeometryCount()):
            new_multi.AddGeometry(remove_holes(geom.GetGeometryRef(i)))
        return new_multi
    return geom


def dissolve_geoms(geoms):
    """Union a list of Polygon/MultiPolygon geometries into one."""
    multi = ogr.Geometry(ogr.wkbMultiPolygon)
    for g in geoms:
        gtype = g.GetGeometryType()
        if gtype in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D):
            for i in range(g.GetGeometryCount()):
                multi.AddGeometry(g.GetGeometryRef(i))
        else:
            multi.AddGeometry(g)
    return multi.UnaryUnion()


def split_into_parts(geom):
    gtype = geom.GetGeometryType()
    if gtype in (ogr.wkbPolygon, ogr.wkbPolygon25D):
        return [geom]
    elif gtype in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D):
        return [geom.GetGeometryRef(i).Clone() for i in range(geom.GetGeometryCount())]
    return [geom]


def polygon_pixel_window(geom, ds_x_size, ds_y_size, geotransform, pad=1):
    """Bounding pixel window (+pad) of geom's envelope, clipped to the
    raster extent, plus the geotransform of that sub-window."""
    minx, maxx, miny, maxy = geom.GetEnvelope()
    origin_x, pixel_w, _, origin_y, _, pixel_h = geotransform  # pixel_h negative

    col_min = int(np.floor((minx - origin_x) / pixel_w)) - pad
    col_max = int(np.ceil((maxx - origin_x) / pixel_w)) + pad
    row_min = int(np.floor((maxy - origin_y) / pixel_h)) - pad
    row_max = int(np.ceil((miny - origin_y) / pixel_h)) + pad

    col_min = max(col_min, 0)
    row_min = max(row_min, 0)
    col_max = min(col_max, ds_x_size)
    row_max = min(row_max, ds_y_size)

    width = col_max - col_min
    height = row_max - row_min
    if width <= 0 or height <= 0:
        return None

    sub_geotransform = (
        origin_x + col_min * pixel_w, pixel_w, 0,
        origin_y + row_min * pixel_h, 0, pixel_h,
    )
    return col_min, row_min, width, height, sub_geotransform


def rasterize_polygon_mask(geom, width, height, sub_geotransform):
    mem_raster_driver = gdal.GetDriverByName("MEM")
    mask_ds = mem_raster_driver.Create("", width, height, 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(sub_geotransform)
    mask_ds.SetProjection(projection)

    mem_vec_driver = ogr.GetDriverByName("Memory")
    mem_vec_ds = mem_vec_driver.CreateDataSource("temp_poly")
    mem_vec_layer = mem_vec_ds.CreateLayer("temp_poly", srs=srs, geom_type=ogr.wkbMultiPolygon)
    feat = ogr.Feature(mem_vec_layer.GetLayerDefn())
    feat.SetGeometry(geom)
    mem_vec_layer.CreateFeature(feat)

    gdal.RasterizeLayer(mask_ds, [1], mem_vec_layer, burn_values=[1],
                         options=["ALL_TOUCHED=TRUE"])
    mask_arr = mask_ds.GetRasterBand(1).ReadAsArray()
    mask_ds = None
    mem_vec_ds = None
    return mask_arr


def polygon_elevation_range(geom, dtm_band, x_size, y_size, geotransform, nodata):
    """(max - min) DTM elevation of pixels covered by geom, reading only
    the small bounding-box window it needs."""
    window = polygon_pixel_window(geom, x_size, y_size, geotransform)
    if window is None:
        return None
    col_min, row_min, width, height, sub_geotransform = window
    mask_arr = rasterize_polygon_mask(geom, width, height, sub_geotransform)
    dtm_sub = dtm_band.ReadAsArray(col_min, row_min, width, height).astype(np.float32)

    valid = mask_arr == 1
    if nodata is not None:
        valid &= dtm_sub != nodata
    valid &= ~np.isnan(dtm_sub)
    if not np.any(valid):
        return None

    vals = dtm_sub[valid]
    return float(np.max(vals) - np.min(vals))


def polygon_mean_slope(geom, slope_band, x_size, y_size, geotransform, nodata):
    """Mean slope (degrees) of pixels covered by geom. Stored on the
    output as an attribute for reference; not currently used in the
    strip-length formula (see STEP F below)."""
    window = polygon_pixel_window(geom, x_size, y_size, geotransform)
    if window is None:
        return None
    col_min, row_min, width, height, sub_geotransform = window
    mask_arr = rasterize_polygon_mask(geom, width, height, sub_geotransform)
    slope_sub = slope_band.ReadAsArray(col_min, row_min, width, height).astype(np.float32)

    valid = mask_arr == 1
    if nodata is not None:
        valid &= slope_sub != nodata
    valid &= ~np.isnan(slope_sub)
    if not np.any(valid):
        return None

    return float(np.mean(slope_sub[valid]))


def polygon_downslope_length_m(geom, aspect_band, x_size, y_size, geotransform, nodata):
    """Mean aspect (circular mean, degrees) of pixels covered by geom,
    and the length of geom's own vertices projected onto that direction
    -- i.e. how far the polygon extends along its local downslope
    (fall-line) direction."""
    window = polygon_pixel_window(geom, x_size, y_size, geotransform)
    if window is None:
        return None
    col_min, row_min, width, height, sub_geotransform = window
    mask_arr = rasterize_polygon_mask(geom, width, height, sub_geotransform)
    aspect_sub = aspect_band.ReadAsArray(col_min, row_min, width, height).astype(np.float32)

    valid = mask_arr == 1
    if nodata is not None:
        valid &= aspect_sub != nodata
    valid &= ~np.isnan(aspect_sub)
    if not np.any(valid):
        return None

    aspect_rad = np.radians(aspect_sub[valid])
    mean_aspect_rad = np.arctan2(np.mean(np.sin(aspect_rad)), np.mean(np.cos(aspect_rad)))

    # unit vector in map space (standard aspect convention: 0=N, 90=E)
    ux = np.sin(mean_aspect_rad)
    uy = np.cos(mean_aspect_rad)

    coords = collect_vertices(geom)
    if not coords:
        return None
    xs = np.array([c[0] for c in coords])
    ys = np.array([c[1] for c in coords])
    proj = xs * ux + ys * uy
    return float(proj.max() - proj.min())


def polygonize_and_append(mask_tif_path, kategorie_value, layer):
    """Polygonize a mask raster into a temporary in-memory layer, then
    copy each resulting feature (with value==1) into the target layer,
    tagging it with the given Kategorie value."""
    mask_ds = gdal.Open(mask_tif_path)
    mask_band = mask_ds.GetRasterBand(1)

    mem_driver = ogr.GetDriverByName("Memory")
    mem_ds = mem_driver.CreateDataSource("temp")
    mem_layer = mem_ds.CreateLayer("temp", srs=srs, geom_type=ogr.wkbMultiPolygon)
    mem_layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))

    print(f"  Running gdal.Polygonize on {os.path.basename(mask_tif_path)}...")
    gdal.Polygonize(mask_band, mask_band, mem_layer, 0, [], callback=None)
    print(f"  Polygonize done. Raw feature count: {mem_layer.GetFeatureCount()}")

    mem_layer.SetAttributeFilter("value = 1")
    features_to_copy = list(mem_layer)  # materialize for tqdm total
    mem_layer.SetAttributeFilter(None)

    new_fids = []
    for feature in tqdm(features_to_copy, desc=f"Copying '{kategorie_value}' features"):
        new_feature = ogr.Feature(layer.GetLayerDefn())
        new_feature.SetGeometry(feature.GetGeometryRef().Clone())
        new_feature.SetField("value", 1)
        new_feature.SetField("Kategorie", kategorie_value)
        layer.CreateFeature(new_feature)
        new_fids.append(new_feature.GetFID())
        new_feature = None

    mem_ds = None
    mask_ds = None
    return new_fids

# %%
# ----------------------------------------------------------------------
# 4. STEP A — build the steep mask (slope > threshold), then bridge
#    small downslope gaps caused by terrace-like flat treads, tile by
#    tile. This must happen BEFORE polygonizing/filtering (see module
#    docstring).
# ----------------------------------------------------------------------

tile_starts = list(range(0, y_size, TILE_ROWS))


def build_bridged_steep_mask(bridge_distance_m, output_tif_path, desc="", length_tif_path=None):
    """Threshold the slope raster and bridge small downslope gaps (e.g.
    terrace treads) up to bridge_distance_m, tile by tile. Writes the
    resulting (steep OR bridge) mask to output_tif_path.

    If length_tif_path is given, also writes a Float32 raster (0 where
    there's no bridge) recording, for every bridge pixel, the total
    distance (in metres) the search had to reach to close that
    particular gap -- diagnostic only, not used downstream. This is
    what lets a single search at the largest distance you're willing to
    try double as the "cumulative small+large" result: every bridge is
    present in the output mask regardless of how far it reached, but you
    can still audit which ones only closed thanks to the longer reach.

    Returns (total_steep_pixels, total_bridge_pixels)."""
    bridge_max_steps = int(np.ceil(bridge_distance_m / avg_pixel_size)) if bridge_distance_m > 0 else 0
    bridge_margin = bridge_max_steps + 1
    print(f"  [{desc}] bridge distance = {bridge_distance_m} m -> "
          f"{bridge_max_steps} steps, margin = {bridge_margin} px")

    mask_ds = create_mask_raster(output_tif_path, x_size, y_size, geotransform, projection)
    mask_band = mask_ds.GetRasterBand(1)

    length_ds = None
    length_band = None
    if length_tif_path is not None:
        length_ds = create_mask_raster(length_tif_path, x_size, y_size, geotransform, projection,
                                        dtype=gdal.GDT_Float32)
        length_band = length_ds.GetRasterBand(1)

    total_steep = 0
    total_bridge = 0

    for tile_start in tqdm(tile_starts, desc=f"Thresholding + bridging ({desc})" if desc else "Thresholding + bridging"):
        core_row_count = min(TILE_ROWS, y_size - tile_start)

        read_row_start = max(0, tile_start - bridge_margin)
        read_row_end = min(y_size, tile_start + core_row_count + bridge_margin)
        read_row_count = read_row_end - read_row_start
        core_offset_in_tile = tile_start - read_row_start

        slope_tile = slope_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
        tile_y_size = read_row_count

        steep_tile_mask = slope_tile > SLOPE_THRESHOLD_DEG
        del slope_tile
        bridge_tile_mask = np.zeros_like(steep_tile_mask, dtype=bool)
        bridge_length_tile = np.zeros(steep_tile_mask.shape, dtype=np.float32)

        if bridge_max_steps > 0 and np.any(steep_tile_mask):
            aspect_tile = aspect_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
            dtm_tile = dtm_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)

            direction_indices_full = aspect_to_direction_index(aspect_tile)
            del aspect_tile

            # --- MEMORY FIX ---
            # Old approach built full-tile int64 row/col coordinate arrays
            # (rows_idx, cols_idx, next_rows_full, next_cols_full) plus a
            # full-tile bool in_bounds_full, then fancy-indexed with the
            # flattened boolean mask -- several ~300 MB int64 allocations
            # alive at once on a large tile, which is what raised the
            # MemoryError. neighbour_in_own_direction gets the same
            # per-pixel "value at my own downslope neighbour" result using
            # only cheap boolean-array shifts (see shift_array above), no
            # index arrays sized to the tile at all.
            next_is_steep_full = neighbour_in_own_direction(steep_tile_mask, direction_indices_full)

            # trailing (downhill-facing) edge pixels: steep, but their own
            # downslope neighbour is not -- these are where a bridge attempt
            # starts
            edge_candidate_mask = steep_tile_mask & (~next_is_steep_full)
            del next_is_steep_full
            boundary_rows, boundary_cols = np.where(edge_candidate_mask)
            del edge_candidate_mask
            boundary_rows = boundary_rows.astype(np.int32)
            boundary_cols = boundary_cols.astype(np.int32)

            if len(boundary_rows) > 0:
                current_rows = boundary_rows.copy()
                current_cols = boundary_cols.copy()
                current_elev = dtm_tile[current_rows, current_cols].copy()
                active = np.ones(len(boundary_rows), dtype=bool)

                direction_indices = direction_indices_full[boundary_rows, boundary_cols]

                n_starts = len(boundary_rows)
                # int32 is plenty (row/col indices fit comfortably) and
                # halves the memory of the walk-history buffers vs the
                # NumPy default int64.
                history_rows = -np.ones((bridge_max_steps, n_starts), dtype=np.int32)
                history_cols = -np.ones((bridge_max_steps, n_starts), dtype=np.int32)

                for step in range(bridge_max_steps):
                    if not np.any(active):
                        break

                    idx_active = np.where(active)[0]

                    d_rows = DIR_ROW[direction_indices[idx_active]].astype(np.int32)
                    d_cols = DIR_COL[direction_indices[idx_active]].astype(np.int32)

                    next_rows = current_rows[idx_active] + d_rows
                    next_cols = current_cols[idx_active] + d_cols

                    in_bounds = (
                        (next_rows >= 0) & (next_rows < tile_y_size) &
                        (next_cols >= 0) & (next_cols < x_size)
                    )
                    out_of_bounds_idx = idx_active[~in_bounds]
                    active[out_of_bounds_idx] = False  # gap never closes -> discard

                    valid_idx = idx_active[in_bounds]
                    valid_next_rows = next_rows[in_bounds]
                    valid_next_cols = next_cols[in_bounds]

                    next_elev = dtm_tile[valid_next_rows, valid_next_cols]
                    prev_elev = current_elev[valid_idx]
                    going_uphill_or_nodata = (next_elev > prev_elev) | np.isnan(next_elev)

                    fail_idx = valid_idx[going_uphill_or_nodata]
                    active[fail_idx] = False  # had to go uphill -> not a terrace, discard

                    ok_mask = ~going_uphill_or_nodata
                    ok_idx = valid_idx[ok_mask]
                    ok_next_rows = valid_next_rows[ok_mask]
                    ok_next_cols = valid_next_cols[ok_mask]
                    ok_next_elev = next_elev[ok_mask]

                    next_is_steep_now = steep_tile_mask[ok_next_rows, ok_next_cols]

                    # SUCCESS: steep again -> commit every intermediate pixel
                    # recorded so far for these walks as a bridge pixel, and
                    # tag each with how far this particular walk had to
                    # reach (in metres) -- diagnostic only
                    success_idx = ok_idx[next_is_steep_now]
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
                    active[success_idx] = False

                    # still going: not steep yet, keep walking
                    continue_mask = ~next_is_steep_now
                    continue_idx = ok_idx[continue_mask]
                    continue_next_rows = ok_next_rows[continue_mask]
                    continue_next_cols = ok_next_cols[continue_mask]
                    continue_next_elev = ok_next_elev[continue_mask]

                    history_rows[step, continue_idx] = continue_next_rows
                    history_cols[step, continue_idx] = continue_next_cols

                    current_rows[continue_idx] = continue_next_rows
                    current_cols[continue_idx] = continue_next_cols
                    current_elev[continue_idx] = continue_next_elev

            del dtm_tile, direction_indices_full

        bridged_tile_mask = steep_tile_mask | bridge_tile_mask
        core_steep = bridged_tile_mask[core_offset_in_tile:core_offset_in_tile + core_row_count, :]
        core_bridge_only = bridge_tile_mask[core_offset_in_tile:core_offset_in_tile + core_row_count, :]

        mask_band.WriteArray(core_steep.astype(np.uint8), 0, tile_start)
        total_steep += int(np.sum(core_steep))
        total_bridge += int(np.sum(core_bridge_only))

        if length_band is not None:
            core_length = bridge_length_tile[core_offset_in_tile:core_offset_in_tile + core_row_count, :]
            length_band.WriteArray(core_length, 0, tile_start)

    mask_band.FlushCache()
    mask_ds = None
    if length_band is not None:
        length_band.FlushCache()
        length_ds = None
    return total_steep, total_bridge


# --- single search at BRIDGE_SEARCH_DISTANCE_M. This mask already IS
#     the cumulative result: every gap closeable within
#     BRIDGE_CONFIDENT_DISTANCE_M is included, plus every gap that
#     additionally needed the longer reach -- see the note on
#     BRIDGE_SEARCH_DISTANCE_M above for why unioning two separate
#     fixed-distance runs wouldn't add anything beyond this. The
#     accompanying length raster is what lets you audit the two
#     "scales" after the fact instead of before. ---
total_steep_raw, total_bridge = build_bridged_steep_mask(
    BRIDGE_SEARCH_DISTANCE_M, STEEP_MASK_TIF, desc="production",
    length_tif_path=BRIDGE_LENGTH_TIF,
)
print("Total steep pixels after bridging (raw threshold + bridge fill):", total_steep_raw)
print("Of which bridge-fill pixels:", total_bridge)
print(f"Bridge length raster written to {BRIDGE_LENGTH_TIF} (metres per bridge pixel, "
      f"0 = not a bridge). In QGIS, classify it at {BRIDGE_CONFIDENT_DISTANCE_M} m to "
      "see confident (short) vs. extended (long-reach) bridges separately, the same "
      "way you spot-checked the gap in your screenshot.")

# %%
# ----------------------------------------------------------------------
# 5. STEP B — polygonize the RAW steep mask into the output vector
# ----------------------------------------------------------------------

if OUTPUT_TYPE == "shp":
    if os.path.exists(LOCAL_OUTPUT_VECTOR):
        shp_driver_cleanup = ogr.GetDriverByName("ESRI Shapefile")
        shp_driver_cleanup.DeleteDataSource(LOCAL_OUTPUT_VECTOR)
        print("Deleted existing local shapefile:", LOCAL_OUTPUT_VECTOR)

    shp_driver = ogr.GetDriverByName("ESRI Shapefile")
    out_ds = shp_driver.CreateDataSource(LOCAL_OUTPUT_VECTOR)
    if out_ds is None:
        raise RuntimeError(f"Failed to create shapefile at {LOCAL_OUTPUT_VECTOR} — check for locked files or invalid path.")

    layer = out_ds.CreateLayer("steep_areas_and_strip", srs=srs, geom_type=ogr.wkbMultiPolygon)
    if layer is None:
        raise RuntimeError("CreateLayer returned None.")

elif OUTPUT_TYPE == "gpkg":
    if os.path.exists(LOCAL_OUTPUT_VECTOR):
        os.remove(LOCAL_OUTPUT_VECTOR)

    gpkg_driver = ogr.GetDriverByName("GPKG")
    out_ds = gpkg_driver.CreateDataSource(LOCAL_OUTPUT_VECTOR)

    layer = out_ds.CreateLayer("steep_areas_and_strip", srs=srs, geom_type=ogr.wkbMultiPolygon)

else:
    raise ValueError(f"Unsupported OUTPUT_TYPE: {OUTPUT_TYPE}")

layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
kategorie_field = ogr.FieldDefn("Kategorie", ogr.OFTString)
kategorie_field.SetWidth(30)
layer.CreateField(kategorie_field)

print("Polygonizing raw steep areas (Auslösungsgebiet candidates)...")
steep_fids = polygonize_and_append(STEEP_MASK_TIF, "Auslösungsgebiet", layer)
print(f"Candidate 'Auslösungsgebiet' polygons: {len(steep_fids)}")

# %%
# %%
# ----------------------------------------------------------------------
# 6. STEP C — dissolve ALL raw candidate steep polygons, close small
#    gaps between them, and remove interior rings (holes) BEFORE either
#    filter runs. This lets fragments that gap-closing would combine
#    into one real Auslösungsgebiet get merged first, instead of being
#    discarded individually for being too small/too flat on their own.
# ----------------------------------------------------------------------

print("Dissolving ALL candidate 'Auslösungsgebiet' polygons, closing small gaps, removing holes...")

steep_geoms = []
for fid in steep_fids:
    feat = layer.GetFeature(fid)
    geom = feat.GetGeometryRef()
    steep_geoms.append(geom.Clone())
    feat = None

dissolved = dissolve_geoms(steep_geoms)

if GAP_CLOSE_DISTANCE_M > 0:
    # Symmetric buffer-close: fills gaps <= GAP_CLOSE_DISTANCE_M in ANY
    # direction (not restricted to the downslope direction only).
    dissolved = dissolved.Buffer(GAP_CLOSE_DISTANCE_M / 2.0)
    dissolved = dissolved.Buffer(-GAP_CLOSE_DISTANCE_M / 2.0)

dissolved = remove_holes(dissolved)
merged_parts = split_into_parts(dissolved)

for fid in steep_fids:
    layer.DeleteFeature(fid)

print(f"Merged into {len(merged_parts)} candidate polygon(s) after dissolve/gap-close/hole-removal")

# %%
# ----------------------------------------------------------------------
# 7. STEP D — filter each MERGED candidate polygon by MINIMUM AREA
# ----------------------------------------------------------------------

area_survivors = [part for part in merged_parts if part.GetArea() >= MIN_POLYGON_AREA_M2]
removed_small = len(merged_parts) - len(area_survivors)
print(f"Removed {removed_small} merged polygons smaller than {MIN_POLYGON_AREA_M2} m²")
print(f"Remaining after area filter: {len(area_survivors)}")

# %%
# ----------------------------------------------------------------------
# 8. STEP E — filter remaining merged polygons by MINIMUM ELEVATION
#    RANGE, then write survivors to the layer with poly_id assigned.
# ----------------------------------------------------------------------

poly_id_field = ogr.FieldDefn("poly_id", ogr.OFTInteger)
layer.CreateField(poly_id_field)
slope_field = ogr.FieldDefn("slope_avg", ogr.OFTReal)
layer.CreateField(slope_field)

steep_fids = []
next_poly_id = 1
removed_flat = 0
for part in tqdm(area_survivors, desc="Filtering by min elevation range"):
    elev_range = polygon_elevation_range(part, dtm_band, x_size, y_size, geotransform, dtm_nodata)
    if elev_range is None or elev_range < MIN_ELEV_DIFF_M:
        removed_flat += 1
        continue
    new_feature = ogr.Feature(layer.GetLayerDefn())
    new_feature.SetGeometry(part)
    new_feature.SetField("value", 1)
    new_feature.SetField("Kategorie", "Auslösungsgebiet")
    new_feature.SetField("poly_id", next_poly_id)
    layer.CreateFeature(new_feature)
    steep_fids.append(new_feature.GetFID())
    next_poly_id += 1
    new_feature = None

print(f"Removed {removed_flat} merged polygons with elevation range < {MIN_ELEV_DIFF_M} m")

if OUTPUT_TYPE == "shp":
    layer.SyncToDisk()

print(f"Final 'Auslösungsgebiet' polygons after dissolve/gap-close/hole-removal + both filters: {len(steep_fids)}")
# %%
# ----------------------------------------------------------------------
# 9. STEP F — per polygon: compute downslope extent -> strip length ->
#    number of walk-steps, and rasterize the final polygons into a
#    LABEL raster (poly_id per pixel) so the walk knows, for each
#    boundary pixel, which polygon (and therefore which step budget) it
#    belongs to.
# ----------------------------------------------------------------------

max_steps_by_poly_id = {}

for fid in tqdm(steep_fids, desc="Computing per-polygon strip length"):
    feature = layer.GetFeature(fid)
    geom = feature.GetGeometryRef()
    poly_id = feature.GetField("poly_id")

    downslope_len_m = polygon_downslope_length_m(
        geom, aspect_band, x_size, y_size, geotransform, aspect_nodata
    )
    mean_slope = polygon_mean_slope(
        geom, slope_band, x_size, y_size, geotransform, slope_nodata
    )
    if mean_slope is not None:
        feature.SetField("slope_avg", mean_slope)
        layer.SetFeature(feature)

    if downslope_len_m is None:
        strip_len_m = 0.0
    else:
        strip_len_m = min(STRIP_LENGTH_RATIO * downslope_len_m, MAX_STRIP_DISTANCE_M)

    steps = int(np.ceil(strip_len_m / avg_pixel_size))
    steps = min(steps, GLOBAL_MAX_STEPS)
    max_steps_by_poly_id[poly_id] = steps

if OUTPUT_TYPE == "shp":
    layer.SyncToDisk()

max_poly_id = max(max_steps_by_poly_id.keys()) if max_steps_by_poly_id else 0
max_steps_lookup = np.zeros(max_poly_id + 1, dtype=np.int32)
for pid, steps in max_steps_by_poly_id.items():
    max_steps_lookup[pid] = steps

print("Per-polygon strip step counts computed for", len(max_steps_by_poly_id), "polygons")
print("  min:", min(max_steps_by_poly_id.values(), default=0),
      "max:", max(max_steps_by_poly_id.values(), default=0))

label_ds = create_mask_raster(FILTERED_STEEP_LABEL_TIF, x_size, y_size,
                               geotransform, projection, dtype=gdal.GDT_Int32)
layer.SetAttributeFilter("Kategorie = 'Auslösungsgebiet'")
gdal.RasterizeLayer(label_ds, [1], layer, options=["ATTRIBUTE=poly_id"])
layer.SetAttributeFilter(None)
label_ds.GetRasterBand(1).FlushCache()
label_ds = None
print("Filtered steep label raster written:", FILTERED_STEEP_LABEL_TIF)

# %%
# ----------------------------------------------------------------------
# 10. STEP G — walk outward from the FILTERED/DISSOLVED steep mask's
#     boundary, tile by tile, respecting each boundary pixel's own
#     per-polygon step budget, to build the downslope strip mask
#     (Auslaufstreifen)
# ----------------------------------------------------------------------

label_ds = gdal.Open(FILTERED_STEEP_LABEL_TIF)
label_band = label_ds.GetRasterBand(1)

strip_mask_ds = create_mask_raster(STRIP_MASK_TIF, x_size, y_size, geotransform, projection)
strip_mask_band = strip_mask_ds.GetRasterBand(1)

total_strip = 0

for tile_start in tqdm(tile_starts, desc="Growing downslope strip"):
    core_row_count = min(TILE_ROWS, y_size - tile_start)

    read_row_start = max(0, tile_start - MARGIN)
    read_row_end = min(y_size, tile_start + core_row_count + MARGIN)
    read_row_count = read_row_end - read_row_start

    core_offset_in_tile = tile_start - read_row_start

    aspect_tile = aspect_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
    dtm_tile = dtm_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.float32)
    label_tile = label_band.ReadAsArray(0, read_row_start, x_size, read_row_count).astype(np.int32)

    tile_y_size = read_row_count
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
            current_rows = boundary_rows.copy()
            current_cols = boundary_cols.copy()
            current_elev = dtm_tile[current_rows, current_cols].copy()

            boundary_poly_ids = label_tile[boundary_rows, boundary_cols]
            remaining_steps = max_steps_lookup[boundary_poly_ids].copy()
            active = remaining_steps > 0

            direction_indices = aspect_to_direction_index(aspect_tile[boundary_rows, boundary_cols])

            for step in range(GLOBAL_MAX_STEPS):
                if not np.any(active):
                    break

                idx_active = np.where(active)[0]

                d_rows = DIR_ROW[direction_indices[idx_active]].astype(np.int32)
                d_cols = DIR_COL[direction_indices[idx_active]].astype(np.int32)

                next_rows = current_rows[idx_active] + d_rows
                next_cols = current_cols[idx_active] + d_cols

                in_bounds = (
                    (next_rows >= 0) & (next_rows < tile_y_size) &
                    (next_cols >= 0) & (next_cols < x_size)
                )

                out_of_bounds_idx = idx_active[~in_bounds]
                active[out_of_bounds_idx] = False

                valid_idx = idx_active[in_bounds]
                valid_next_rows = next_rows[in_bounds]
                valid_next_cols = next_cols[in_bounds]

                next_elev = dtm_tile[valid_next_rows, valid_next_cols]
                prev_elev = current_elev[valid_idx]

                going_uphill_or_nodata = (next_elev > prev_elev) | np.isnan(next_elev)

                stop_idx = valid_idx[going_uphill_or_nodata]
                active[stop_idx] = False

                continue_mask = ~going_uphill_or_nodata
                continue_idx = valid_idx[continue_mask]
                continue_next_rows = valid_next_rows[continue_mask]
                continue_next_cols = valid_next_cols[continue_mask]
                continue_next_elev = next_elev[continue_mask]

                strip_tile_mask[continue_next_rows, continue_next_cols] = True

                current_rows[continue_idx] = continue_next_rows
                current_cols[continue_idx] = continue_next_cols
                current_elev[continue_idx] = continue_next_elev

                # enforce each boundary pixel's own per-polygon step budget
                remaining_steps[continue_idx] -= 1
                exhausted_idx = continue_idx[remaining_steps[continue_idx] <= 0]
                active[exhausted_idx] = False

    strip_tile_mask = strip_tile_mask & ~filtered_steep_tile

    core_strip = strip_tile_mask[core_offset_in_tile:core_offset_in_tile + core_row_count, :]
    strip_mask_band.WriteArray(core_strip.astype(np.uint8), 0, tile_start)
    total_strip += int(np.sum(core_strip))

strip_mask_band.FlushCache()
strip_mask_ds = None
label_ds = None

print("Total strip pixels:", total_strip)

# %%
# ----------------------------------------------------------------------
# 11. STEP H — polygonize the strip mask, dissolve it and drop holes too
#     (no gap-closing needed here -- that was only required upstream
#     because it fed the strip-length calculation), and filter tiny
#     fragments.
# ----------------------------------------------------------------------

print("Polygonizing downslope strip (Auslaufstreifen)...")
strip_fids = polygonize_and_append(STRIP_MASK_TIF, "Auslaufstreifen", layer)
print(f"Raw 'Auslaufstreifen' polygons: {len(strip_fids)}")

strip_geoms = [layer.GetFeature(fid).GetGeometryRef().Clone() for fid in strip_fids]
dissolved_strip = dissolve_geoms(strip_geoms)
dissolved_strip = remove_holes(dissolved_strip)
final_strip_parts = split_into_parts(dissolved_strip)

for fid in strip_fids:
    layer.DeleteFeature(fid)

strip_fids = []
for part in final_strip_parts:
    if part.GetArea() < MIN_POLYGON_AREA_M2:
        continue
    new_feature = ogr.Feature(layer.GetLayerDefn())
    new_feature.SetGeometry(part)
    new_feature.SetField("value", 1)
    new_feature.SetField("Kategorie", "Auslaufstreifen")
    layer.CreateFeature(new_feature)
    strip_fids.append(new_feature.GetFID())
    new_feature = None

print(f"Final 'Auslaufstreifen' polygons after dissolve/hole-removal: {len(strip_fids)}")

if OUTPUT_TYPE == "shp":
    out_ds.ExecuteSQL(f"REPACK {layer.GetName()}")
    layer.SyncToDisk()

out_ds = None
print("Local file written:", LOCAL_OUTPUT_VECTOR)
print("Exists:", os.path.exists(LOCAL_OUTPUT_VECTOR))

# %%
# ----------------------------------------------------------------------
# 12. Move file(s) to the network path
# ----------------------------------------------------------------------
import glob
import shutil

local_base = os.path.splitext(LOCAL_OUTPUT_VECTOR)[0]
network_base = os.path.splitext(OUTPUT_VECTOR)[0]

for local_file in glob.glob(local_base + ".*"):
    ext = os.path.splitext(local_file)[1]
    network_file = network_base + ext
    shutil.move(local_file, network_file)
    print("Moved:", local_file, "->", network_file)

print("Final shapefile at:", OUTPUT_VECTOR)
print("Exists:", os.path.exists(OUTPUT_VECTOR))

# %%