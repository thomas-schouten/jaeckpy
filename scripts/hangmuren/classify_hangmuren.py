"""
classify_hangmuren -- classify Hangmuren polygons into IK30 / IK100 / IK300.

Reads the pipeline output (Ausloesungsgebiet + Auslaufstreifen) plus a forest
layer, a phenomenon point layer, a rendered stream raster, and the DTM stack,
then assigns each polygon an intensity class by a precedence cascade:

    1. NON-forest parts                          -> HIT   [1, 2, 2]
    2. forest parts containing a matching point  -> HIT
    3. forest parts with a stream downslope      -> HIT
       everything else                           -> MISS  [0, 1, 1]

Each Ausloesungsgebiet (AG) is first split on the forest boundary; every piece
becomes a feature with a unique ag_uid. Auslaufstreifen (AS) are split the same
way and each piece re-attached to the AG piece it was grown from.

Every numbered step writes a checkpoint GeoPackage. Set START_STEP to resume
from a saved step instead of rerunning everything.

Depends on jaeckpy.geo.terrain and jaeckpy.geo.geometry.
"""

# %%
# ======================================================================
# 0. IMPORTS & CONFIG
# ======================================================================
import os
import logging

import numpy as np
import pandas as pd
import geopandas as gpd
import matplotlib.pyplot as plt
from osgeo import gdal
from shapely.geometry import box
from typing import List, Tuple, Union

from numpy.typing import ArrayLike

from jaeckpy.geo.terrain import aspect_to_direction_index, walk_downslope
from jaeckpy.geo.geometry import split_into_parts, make_valid, dissolve_geoms

gdal.UseExceptions()
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-7s  %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("classify")

# --- paths ------------------------------------------------------------
BASE = r"/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/"

SOURCE_GPKG  = os.path.join(BASE, "Hangmuren_Greifensee", "Hangmuren_Greifensee.gpkg")
STREAMS_FILE = os.path.join(BASE, "Fluesse", "ZH_Oeffentliche_Fliesgewaesser_2023.tif")
FOREST_FILE  = os.path.join(BASE, "swissTLM3d", "waelder.shp")
POINTS_FILE  = os.path.join(BASE, "Phaenomene", "KdP.gpkg")
POINTS_LAYER = "KdP_Point"

DTM_FILE    = os.path.join(BASE, "downslope_strip_scratch", "resampled_dtm.tif")
ASPECT_FILE = os.path.join(BASE, "downslope_strip_scratch", "resampled_aspect.tif")

CKPT_DIR = os.path.join(BASE, "classify_checkpoints")
OUT_GPKG = os.path.join(BASE, "Hangmuren_classified.gpkg")
os.makedirs(CKPT_DIR, exist_ok=True)

# --- resume control ---------------------------------------------------
# Set to 2, 3, 4 or 5 to reload that step's checkpoint and continue from the
# next one. 1 (or lower) runs everything from scratch.
START_STEP = 1

# --- identity columns -------------------------------------------------
# An Auslaufstreifen carries the poly_id of the Ausloesungsgebiet it belongs to,
# so both layers share the same key column.
PARENT_ID_COL = "poly_id"
CATEGORY_COL  = "Kategorie"
CAT_AG = "Ausloesungsgebiet"
CAT_AS = "Auslaufstreifen"

# --- STEP 2 (forest) --------------------------------------------------
MIN_PART_AREA_M2 = 50.0        # drop split slivers smaller than this

# --- STEP 3 (points) --------------------------------------------------
POINT_CODE_COLUMN = "code"                 # Column in the phenomenon point layer to match against
POINT_CODE_VALUES = ["Vnaess", "Wulst"]    # Exact values to match in that column
POINT_CODE_CONTAINS = "Abr"                # Substring to match in that column (case-insensitive)

# --- STEP 4 (stream trace) --------------------------------------------
UPSLOPE_TOLERANCE_M = 2.0       # stop a trace once it climbs this far above its low point
HARD_TRACE_LIMIT_M  = 2000.0    # absolute cap so a trace can't run forever
MAX_VERTICES_PER_POLYGON = 200
VERTEX_BATCH = 32               # vertices walked per batch; stop at first batch with a hit
RANDOM_SEED = 42

# --- STEP 5 (classification) ------------------------------------------
IK_HIT  = [1, 2, 2]   # grassland or forest with 
IK_MISS = [0, 1, 1]   # forest without streams, 
IK_COLS = ["IK30", "IK100", "IK300"]

# --- plotting ---------------------------------------------------------
PLOT_XLIM = (2707000, 2708000)
PLOT_YLIM = (1246000, 1247000)
FOREST_CMAP = {True: "#2e7d32", False: "#c8a25a"}                      
IK_CMAP = {0: "#d0d0d0", 1: "#ffd24d", 2: "#e8802b", 3: "#c62828"} 


def ckpt(step, name):
    return os.path.join(CKPT_DIR, f"step{step}_{name}.gpkg")


# %%
# ======================================================================
# HELPERS
# ======================================================================
def raster2grid(
            path: str
        ) -> Tuple[np.ndarray, Tuple, str]:
    """
    Convert a raster file to a grid.
    Nodata -> NaN.
    
    Parameters
    ----------
    path : str
        Path to the raster file.
    
    Returns
    -------
    tuple
        A tuple containing the raster array (as a NumPy array), the geotransform (as a tuple), and the projection (as a string).
    """
    ds = gdal.Open(path)
    band = ds.GetRasterBand(1)
    arr = band.ReadAsArray().astype(np.float32)
    nod = band.GetNoDataValue()
    if nod is not None:
        arr[arr == nod] = np.nan
    gt, proj = ds.GetGeoTransform(), ds.GetProjection()
    ds = None
    return arr, gt, proj


def world_to_pixel(
            xs: ArrayLike,
            ys: ArrayLike,
            gt: Tuple
        ) -> Tuple[np.ndarray, np.ndarray]:
    """
    Convert world coordinates to pixel coordinates using the geotransform.

    Parameters
    ----------
    xs : array-like
        World x-coordinates.
    ys : array-like
        World y-coordinates.
    gt : tuple
        Geotransform tuple.

    Returns
    -------
    rows : np.ndarray
        Pixel row indices.
    cols : np.ndarray
        Pixel column indices.
    """
    cols = ((np.asarray(xs) - gt[0]) / gt[1]).astype(np.int32)
    rows = ((np.asarray(ys) - gt[3]) / gt[5]).astype(np.int32)
    return rows, cols


def outline_vertices(geom, max_n=None, rng=None):
    """Exterior vertices of a (Multi)Polygon, shuffled and optionally capped."""
    coords = []
    for part in split_into_parts(geom):
        coords.extend(list(part.exterior.coords)[:-1])
    if not coords:
        return []
    if rng is not None:
        rng.shuffle(coords)
    if max_n and len(coords) > max_n:
        coords = coords[:max_n]
    return coords


def plot_step(title, ag_g=None, as_g=None, color_by="in_forest",
              points_g=None, stream_mask_arr=None, gt=None, grid_shape=None):
    """One figure, fixed extent and colours, so every step is comparable.
    color_by names a column mapped through a fixed cmap (in_forest or an IK col)."""
    fig, ax = plt.subplots(figsize=(7, 7))
    cmap = FOREST_CMAP if color_by == "in_forest" else IK_CMAP

    if stream_mask_arr is not None and gt is not None:
        ax.imshow(np.where(stream_mask_arr, 1, np.nan),
                  extent=(gt[0], gt[0] + grid_shape[1]*gt[1],
                          gt[3] + grid_shape[0]*gt[5], gt[3]),
                  cmap="cool", alpha=0.6, zorder=1)

    for label, g, alpha, hatch in (("AG", ag_g, 0.85, None), ("AS", as_g, 0.55, "///")):
        if g is None or not len(g):
            continue
        colors = g[color_by].map(cmap).fillna("#999999") if color_by in g.columns else "#999999"
        g.plot(ax=ax, color=colors, edgecolor="black", linewidth=0.3,
               alpha=alpha, hatch=hatch, zorder=2)

    if points_g is not None and len(points_g):
        points_g.plot(ax=ax, color="black", markersize=8, zorder=3)

    ax.set_xlim(*PLOT_XLIM)
    ax.set_ylim(*PLOT_YLIM)
    ax.set_aspect("equal")
    ax.set_title(title)
    plt.tight_layout()
    plt.show()


def split_geometry_on_layer(
            geom: Union[box, List[box], Tuple[box]],
            layer_union: Union[box, List[box], Tuple[box]]
        ) -> List[Tuple[bool, box]]:
    """
    Split a geometry on a layer containing one or more polygons.
    Only splits input geometries into parts that are either inside or outside the union of the layer polygons,
    does not tell you which polygon of the layer a part belongs to.

    Parameters
    ----------
    geom : shapely.geometry.Polygon or shapely.geometry.MultiPolygon
        The geometry to be split.
    layer_union : shapely.geometry.Polygon or shapely.geometry.MultiPolygon
        The union of the layer polygons to split on.
    
    Returns
    -------
    list of tuples
        A list of tuples, each containing a boolean flag indicating whether the part is inside the layer (True) or outside (False),
        and the corresponding geometry part.
    """
    out = []
    for flag, piece in ((True,  geom.intersection(layer_union)),
                        (False, geom.difference(layer_union))):
        if piece.is_empty:
            continue
        for part in split_into_parts(make_valid(piece)):
            if part.area >= MIN_PART_AREA_M2:
                out.append((flag, part))
    return out


def split_layer_on_layer(
            gdf: gpd.GeoDataFrame, 
            layer_union: Union[box, List[box], Tuple[box]],
            crs: Union[dict, str], 
            id_col: str = "id"
        ):
    """
    Split every polygon feature in a layer on the boundary of another layer.
    Returns parts carrying the original polygon ID and a boolean flag indicating whether the part is inside or outside the layer.
    
    Parameters
    ----------
    gdf : geopandas.GeoDataFrame
        The GeoDataFrame containing the polygons to be split.
    layer_union : shapely.geometry.Polygon or shapely.geometry.MultiPolygon
        The union of the layer polygons to split on.
    crs : dict or str
        The coordinate reference system to assign to the resulting GeoDataFrame.
    id_col : str, optional
        The name of the column in gdf that contains the unique identifier for each polygon. Default is "id".

    Returns
    -------
    geopandas.GeoDataFrame
        A new GeoDataFrame containing the split parts, with columns for the original polygon ID, the in_forest flag, and the geometry.
    """
    rows = []
    for _, row in gdf.iterrows():
        parts = split_geometry_on_layer(row.geometry, layer_union)
        if not parts:
            rows.append({id_col: row[id_col], "in_forest": False,
                         "geometry": row.geometry})
            continue
        for flag, part in parts:
            rows.append({id_col: row[id_col], "in_forest": flag,
                         "geometry": part})
            
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=crs)


def resample_raster_to_grid(
            raster_path: str,
            ref_raster_path: str
        ):
    """
    Resample a raster onto the grid of a reference raster.
    Returns a boolean mask array where True indicates the presence of a stream.
    resampleAlg='max' so a thin coloured line is never averaged away.
    
    Parameters
    ----------
    raster_path : str
        Path to the input raster file.
    ref_raster_path : str
        Path to the reference raster file to match the grid.
    
    Returns
    -------
    np.ndarray
        An array with the same shape as the reference grid
    """
    # Open the reference grid and get its geotransform and projection
    ref_ds = gdal.Open(ref_raster_path)
    gt = ref_ds.GetGeoTransform()
    xs, ys = ref_ds.RasterXSize, ref_ds.RasterYSize
    minx, maxy = gt[0], gt[3]
    maxx, miny = minx + xs*gt[1], maxy + ys*gt[5]
    proj = ref_ds.GetProjection()
    ref_ds = None

    # Warp the input raster to match the reference grid
    warped = gdal.Warp("", raster_path, format="MEM", dstSRS=proj,
                       outputBounds=(minx, miny, maxx, maxy),
                       width=xs, height=ys, resampleAlg="max")
    arr = warped.ReadAsArray().astype(np.float32)
    warped = None
    
    return arr 

def detect_lines_in_raster(arr):
    """
    Detect lines in a raster array by checking for non-uniformity across color channels.
    Returns a boolean mask array where True indicates the presence of a line.
    
    Parameters
    ----------
    arr : np.ndarray
        Input raster array, can be single-channel or multi-channel (e.g., RGB).
    
    Returns
    -------
    np.ndarray
        A boolean mask array where True indicates the presence of a line.
    """
    if arr.ndim == 3:
        # For multi-channel images, check if the max and min values across channels differ significantly
        return (arr[:3].max(axis=0) - arr[:3].min(axis=0)) > 30
    else:
        # For single-channel images, consider non-white pixels as lines
        return arr < 250

# %%
# ======================================================================
# STEP 1 -- read inputs, clip forest to the DTM extent
# ======================================================================
if START_STEP <= 1:
    log.info("STEP 1: reading inputs")
    hm = gpd.read_file(SOURCE_GPKG)
    ag = hm[hm[CATEGORY_COL] == CAT_AG].copy()
    aus = hm[hm[CATEGORY_COL] == CAT_AS].copy()
    CRS = ag.crs
    log.info("  %d Ausloesungsgebiet, %d Auslaufstreifen", len(ag), len(aus))

    forest = gpd.read_file(FOREST_FILE)
    points = gpd.read_file(POINTS_FILE, layer=POINTS_LAYER)

    dtm, GT, PROJ = raster2grid(DTM_FILE)
    aspect, _, _ = raster2grid(ASPECT_FILE)
    GRID_SHAPE = dtm.shape
    PIXEL_M = (abs(GT[1]) + abs(GT[5])) / 2.0
    log.info("  DTM grid %s @ %.1f m", GRID_SHAPE, PIXEL_M)

    # match CRS, then clip forest to the DTM footprint (national layer -> local)
    if forest.crs != CRS:
        forest = forest.to_crs(CRS)
    if points.crs != CRS:
        points = points.to_crs(CRS)
    minx, maxy = GT[0], GT[3]
    maxx, miny = minx + GRID_SHAPE[1]*GT[1], maxy + GRID_SHAPE[0]*GT[5]
    extent = box(minx, miny, maxx, maxy)
    n0 = len(forest)
    forest = forest[forest.intersects(extent)].copy()
    log.info("  forest clipped to DTM extent: %d -> %d polygons", n0, len(forest))

    forest.to_file(ckpt(1, "forest"), driver="GPKG")
    ag.to_file(ckpt(1, "ag"), driver="GPKG")
    aus.to_file(ckpt(1, "aus"), driver="GPKG")
    points.to_file(ckpt(1, "points"), driver="GPKG")
    plot_step("STEP 1: inputs", ag_g=ag, as_g=aus)


# %%
# ======================================================================
# STEP 2 -- split AG and AS on the forest boundary; re-attach AS to AG
# ======================================================================
if START_STEP <= 2:
    if START_STEP == 2:      # resuming: reload step 1
        log.info("STEP 2: reloading step 1 checkpoints")
        forest = gpd.read_file(ckpt(1, "forest"))
        ag = gpd.read_file(ckpt(1, "ag"))
        aus = gpd.read_file(ckpt(1, "aus"))
        points = gpd.read_file(ckpt(1, "points"))
        CRS = ag.crs

    log.info("STEP 2: splitting on forest boundary")
    layer_union = make_valid(dissolve_geoms(forest.geometry.values))

    # --- AG parts, each with a unique ag_uid ---
    ag_parts = split_layer_on_forest(ag, layer_union, CRS)
    ag_parts.insert(0, "ag_uid", np.arange(1, len(ag_parts) + 1))
    log.info("  AG %d -> %d parts (%d forest, %d non-forest)",
             len(ag), len(ag_parts),
             int((ag_parts["in_forest"] == True).sum()),
             int((ag_parts["in_forest"] == False).sum()))

    # --- AS parts ---
    as_parts = split_layer_on_forest(aus, layer_union, CRS)
    as_parts.insert(0, "as_uid", np.arange(1, len(as_parts) + 1))
    log.info("  AS %d -> %d parts", len(aus), len(as_parts))

    # --- attach each AS part to its AG part -------------------------------
    # Key on (poly_id, in_forest): same parent, same forest side. If that group
    # holds several disconnected patches, pick the one the AS overlaps most (it
    # was grown downslope FROM its AG, so it sits on it); if it overlaps none,
    # fall back to the nearest patch. link_dist_m == 0 means a clean overlap.
    ag_groups = {k: sub for k, sub in ag_parts.groupby([PARENT_ID_COL, "in_forest"])}
    link_uid, link_dist = [], []
    for _, srow in as_parts.iterrows():
        sub = ag_groups.get((srow[PARENT_ID_COL], srow["in_forest"]))
        if sub is None or len(sub) == 0:
            link_uid.append(pd.NA); link_dist.append(np.nan); continue
        if len(sub) == 1:
            link_uid.append(int(sub["ag_uid"].iloc[0])); link_dist.append(0.0); continue
        overlap = sub.geometry.intersection(srow.geometry).area
        if overlap.max() > 0:                          # grown-from patch = most overlap
            j = int(overlap.values.argmax()); link_dist.append(0.0)
        else:                                          # no overlap -> nearest
            d = sub.geometry.distance(srow.geometry)
            j = int(d.values.argmin()); link_dist.append(float(d.iloc[j]))
        link_uid.append(int(sub["ag_uid"].iloc[j]))

    as_parts["ag_uid"] = link_uid
    as_parts["link_dist_m"] = link_dist
    n_unlinked = int(as_parts["ag_uid"].isna().sum())
    log.info("  AS parts attached: %d, unlinked: %d",
             int(as_parts["ag_uid"].notna().sum()), n_unlinked)
    if n_unlinked:
        overlap_keys = set(ag_parts[PARENT_ID_COL]) & set(as_parts[PARENT_ID_COL])
        log.warning("  %d unlinked -- shared parent ids: %d "
                    "(if 0, PARENT_ID_COL is wrong)", n_unlinked, len(overlap_keys))

    ag_parts.to_file(ckpt(2, "ag_parts"), driver="GPKG")
    as_parts.to_file(ckpt(2, "as_parts"), driver="GPKG")
    plot_step("STEP 2: forest split", ag_g=ag_parts, as_g=as_parts)


# %%
# ======================================================================
# STEP 3 -- flag forest parts that contain a matching phenomenon point
# ======================================================================
if START_STEP <= 3:
    if START_STEP == 3:
        log.info("STEP 3: reloading step 2 checkpoints")
        ag_parts = gpd.read_file(ckpt(2, "ag_parts"))
        as_parts = gpd.read_file(ckpt(2, "as_parts"))
        points = gpd.read_file(ckpt(1, "points"))

    log.info("STEP 3: phenomenon points")
    if POINT_CODE_COLUMN not in points.columns:
        raise SystemExit(f"{POINT_CODE_COLUMN!r} not in points. Have: {list(points.columns)}")

    codes = points[POINT_CODE_COLUMN].astype(str)
    keep = codes.isin(POINT_CODE_VALUES) | codes.str.contains(POINT_CODE_CONTAINS, case=False, na=False)
    points_sel = points[keep]
    log.info("  %d of %d points match %s or contain %r",
             len(points_sel), len(points), POINT_CODE_VALUES, POINT_CODE_CONTAINS)

    ag_parts["has_point"] = False
    forest_parts = ag_parts[ag_parts["in_forest"] == True][["ag_uid", "geometry"]]
    if len(points_sel) and len(forest_parts):
        joined = gpd.sjoin(forest_parts, points_sel[["geometry"]],
                           how="inner", predicate="contains")
        ag_parts.loc[ag_parts["ag_uid"].isin(joined["ag_uid"]), "has_point"] = True
    log.info("  %d forest parts contain a matching point", int(ag_parts["has_point"].sum()))

    ag_parts.to_file(ckpt(3, "ag_parts"), driver="GPKG")
    plot_step("STEP 3: points in forest parts", ag_g=ag_parts, points_g=points_sel)


# %%
# ======================================================================
# STEP 4 -- trace remaining forest parts downslope: do they reach a stream?
# ======================================================================
if START_STEP <= 4:
    if START_STEP == 4:
        log.info("STEP 4: reloading step 3 checkpoints")
        ag_parts = gpd.read_file(ckpt(3, "ag_parts"))
    # rasters aren't checkpointed; reload if resuming
    if "dtm" not in dir():
        dtm, GT, PROJ = raster2grid(DTM_FILE)
        aspect, _, _ = raster2grid(ASPECT_FILE)
        GRID_SHAPE = dtm.shape
        PIXEL_M = (abs(GT[1]) + abs(GT[5])) / 2.0

    log.info("STEP 4: stream trace")
    stream_grid = resample_raster_to_grid(STREAMS_FILE, DTM_FILE)
    stream_mask = detect_lines_in_raster(stream_grid)
    assert stream_mask.shape == GRID_SHAPE, (stream_mask.shape, GRID_SHAPE)
    log.info("  %d stream cells on the grid (%.3f%%)",
             int(stream_mask.sum()), 100 * stream_mask.mean())

    direction_grid = aspect_to_direction_index(aspect)
    max_steps = int(np.ceil(HARD_TRACE_LIMIT_M / PIXEL_M))
    rng = np.random.default_rng(RANDOM_SEED)

    ag_parts["reaches_stream"] = pd.NA
    to_trace = ag_parts.index[(ag_parts["in_forest"] == True) & (~ag_parts["has_point"])]
    log.info("  tracing %d unresolved forest parts", len(to_trace))

    for i in to_trace:
        verts = outline_vertices(ag_parts.geometry.loc[i], MAX_VERTICES_PER_POLYGON, rng)
        if not verts:
            ag_parts.loc[i, "reaches_stream"] = False
            continue
        hit_any = False
        for start in range(0, len(verts), VERTEX_BATCH):
            batch = verts[start:start + VERTEX_BATCH]
            r0, c0 = world_to_pixel([p[0] for p in batch], [p[1] for p in batch], GT)
            ok = (r0 >= 0) & (r0 < GRID_SHAPE[0]) & (c0 >= 0) & (c0 < GRID_SHAPE[1])
            r0, c0 = r0[ok], c0[ok]
            if len(r0) == 0:
                continue
            hit = np.zeros(len(r0), dtype=bool)

            def on_advance(step, idx, nr, nc, ne):
                if len(idx) == 0:
                    return None
                on_stream = stream_mask[nr, nc]
                hit[idx[on_stream]] = True
                return on_stream

            walk_downslope(r0, c0, direction_grid[r0, c0], dtm,
                           GRID_SHAPE[0], GRID_SHAPE[1], max_steps, on_advance,
                           climb_tolerance_m=UPSLOPE_TOLERANCE_M,
                           direction_grid=direction_grid)
            if hit.any():
                hit_any = True
                break
        ag_parts.loc[i, "reaches_stream"] = hit_any

    log.info("  %d of %d traced parts reach a stream",
             int((ag_parts["reaches_stream"] == True).sum()), len(to_trace))

    ag_parts.to_file(ckpt(4, "ag_parts"), driver="GPKG")
    plot_step("STEP 4: streams", ag_g=ag_parts,
              stream_mask_arr=stream_mask, gt=GT, grid_shape=GRID_SHAPE)


# %%
# ======================================================================
# STEP 5 -- assign IK30 / IK100 / IK300 and write the final layers
# ======================================================================
if START_STEP <= 5:
    if START_STEP == 5:
        log.info("STEP 5: reloading step 4 checkpoints")
        ag_parts = gpd.read_file(ckpt(4, "ag_parts"))
        as_parts = gpd.read_file(ckpt(2, "as_parts"))

    log.info("STEP 5: classification")
    for c in IK_COLS:
        ag_parts[c] = pd.NA

    def assign(mask, vals):
        target = mask & ag_parts["IK30"].isna()
        for col, v in zip(IK_COLS, vals):
            ag_parts.loc[target, col] = v
        return int(target.sum())

    n_nf = assign(ag_parts["in_forest"] == False,       IK_HIT)   # 1. non-forest
    n_pt = assign(ag_parts["has_point"] == True,        IK_HIT)   # 2. point
    n_st = assign(ag_parts["reaches_stream"] == True,   IK_HIT)   # 3. stream
    n_ms = assign(ag_parts["IK30"].isna(),              IK_MISS)  # rest
    for c in IK_COLS:
        ag_parts[c] = ag_parts[c].astype(int)
    log.info("  non-forest=%d point=%d stream=%d miss=%d", n_nf, n_pt, n_st, n_ms)
    for c in IK_COLS:
        log.info("  %s: %s", c, ag_parts[c].value_counts().sort_index().to_dict())

    # AS inherits the class of the AG part it is attached to
    ag_parts["ag_uid"] = ag_parts["ag_uid"].astype("int64")
    as_parts["ag_uid"] = as_parts["ag_uid"].astype("Int64")   # nullable: tolerates unlinked NA
    as_parts = as_parts.merge(ag_parts[["ag_uid"] + IK_COLS], on="ag_uid", how="left")

    ag_parts[CATEGORY_COL] = CAT_AG
    as_parts[CATEGORY_COL] = CAT_AS

    if os.path.exists(OUT_GPKG):
        os.remove(OUT_GPKG)
    ag_parts.to_file(OUT_GPKG, layer="ausloesungsgebiet", driver="GPKG")
    as_parts.to_file(OUT_GPKG, layer="auslaufstreifen", driver="GPKG")
    log.info("STEP 5: wrote %s", OUT_GPKG)

    plot_step("STEP 5: IK30", ag_g=ag_parts, as_g=as_parts, color_by="IK30")

# %%
plot_step("STEP 5: IK100", ag_g=ag_parts, as_g=as_parts, color_by="IK100")
plot_step("STEP 5: IK300", ag_g=ag_parts, as_g=as_parts, color_by="IK300")