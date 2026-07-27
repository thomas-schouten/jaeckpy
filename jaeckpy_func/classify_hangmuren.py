"""
classify_hangmuren -- post-processing / classification workflow.

Reads the pipeline output (Ausloesungsgebiet + Auslaufstreifen) plus three
context layers, runs a sequence of tests, and accumulates the answers in one
matrix that drives the final IK30/IK100/IK300 classification.

Steps (numbering follows the spec):
   6  downslope trace from the outline vertices -> does it reach a stream
   7  buffer + point-code lookup                -> known phenomenon nearby
   8  forest split: every AG is cut on the forest boundary and each piece
      becomes its own feature with a new unique ag_uid; the matrix is
      re-indexed onto those ids and the Auslaufstreifen are re-attached
   9  matrix -> IK30 / IK100 / IK300
  10  any step can be restricted to a subset of rows via STEP_FILTERS

>>> HERE <<< marks the settings you fill in.

Depends on the pipeline modules: dtm_utils, geom_utils.
"""

# %%
# ----------------------------------------------------------------------
# 0. IMPORTS
# ----------------------------------------------------------------------
import os
import logging

import numpy as np
import pandas as pd
import geopandas as gpd
from osgeo import gdal, ogr, osr

from dtm_utils import aspect_to_direction_index, walk_downslope
from geom_utils import split_into_parts, make_valid, dissolve_geoms

gdal.UseExceptions()
ogr.UseExceptions()

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-7s  %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("classify")


# %%
# ----------------------------------------------------------------------
# 1. CONFIGURATION
# ----------------------------------------------------------------------
BASE = r"."

SOURCE_GPKG   = os.path.join(BASE, "Hangmuren_Greifensee.gpkg")
LAYER_AG      = "ausloesungsgebiet"
LAYER_AS      = "auslaufstreifen"

STREAMS_FILE  = os.path.join(BASE, "fliessgewaesser.gpkg")   # polylines
FOREST_FILE   = os.path.join(BASE, "waelder.gpkg")           # polygons
POINTS_FILE   = os.path.join(BASE, "phaenomene.gpkg")        # points

DTM_FILE      = os.path.join(BASE, "resampled_dtm.tif")
SLOPE_FILE    = os.path.join(BASE, "resampled_slope.tif")
ASPECT_FILE   = os.path.join(BASE, "resampled_aspect.tif")

OUT_GPKG       = os.path.join(BASE, "Hangmuren_classified.gpkg")
OUT_MATRIX_CSV = os.path.join(BASE, "classification_matrix.csv")

# --- identity columns already written by the pipeline -----------------
AG_ID_COL   = "poly_id"       # id of an Ausloesungsgebiet in the source layer
AS_LINK_COL = "src_poly_id"   # the AG each Auslaufstreifen belongs to

# --- STEP 6: downslope trace ------------------------------------------
UPSLOPE_TOLERANCE_M = 2.0      # abandon a trace once it has climbed this much
                               # above the lowest point it reached
HARD_TRACE_LIMIT_M = 2000.0    # safety net so a trace can't run forever
MAX_VERTICES_PER_POLYGON = 200 # subsample long outlines
VERTEX_BATCH = 32              # vertices walked per batch; the search stops at
                               # the first batch that produces a hit, so a
                               # polygon sitting on a stream costs one batch
                               # while a hopeless one still walks vectorised.
                               # 1 = strictly sequential, large = all at once.
RANDOM_SEED = 42

# --- STEP 7: phenomenon points ----------------------------------------
POINT_BUFFER_M    = 25.0                        # >>> HERE <<< buffer distance
POINT_CODE_COLUMN = "Code"                      # >>> HERE <<< column to test
POINT_CODE_VALUES = ["Hangmure", "Rutschung"]   # >>> HERE <<< strings to match
POINT_CODE_MATCH  = "exact"                     # "exact" | "contains"

# --- STEP 8: forest ----------------------------------------------------
MIN_PART_AREA_M2 = 50.0          # discard slivers created by the split
FOREST_LINK_REQUIRE_SAME = True  # an AS part prefers the AG part with the same
                                 # in/out-of-forest status

# --- STEP 10: per-step row filters ------------------------------------
# pandas .query() strings, evaluated against the matrix as it stands *before*
# that step. None = run on every row; filtered-out rows keep NA.
STEP_FILTERS = {
    "stream": None,     # e.g. "area_m2 > 500"
    "points": None,     # e.g. "reaches_stream == False"
    "forest": None,     # e.g. "reaches_stream or near_phenomenon"
}


# %%
# ----------------------------------------------------------------------
# 2. HELPERS
# ----------------------------------------------------------------------
def read_layer(path, layer=None):
    gdf = gpd.read_file(path, layer=layer) if layer else gpd.read_file(path)
    log.info("Read %s%s: %d features, CRS %s", os.path.basename(path),
             f" [{layer}]" if layer else "", len(gdf), gdf.crs)
    return gdf


def select_rows(matrix, expr, step_name):
    """STEP 10 -- which rows does this step run on?"""
    if not expr:
        return matrix.index
    idx = matrix.query(expr).index
    log.info("  filter for '%s' (%s): %d of %d rows", step_name, expr, len(idx), len(matrix))
    return idx


def read_grid(path):
    ds = gdal.Open(path)
    band = ds.GetRasterBand(1)
    arr = band.ReadAsArray().astype(np.float32)
    nod = band.GetNoDataValue()
    if nod is not None:
        arr[arr == nod] = np.nan
    gt, proj = ds.GetGeoTransform(), ds.GetProjection()
    ds = None
    return arr, gt, proj


def world_to_pixel(xs, ys, gt):
    cols = ((np.asarray(xs) - gt[0]) / gt[1]).astype(np.int32)
    rows = ((np.asarray(ys) - gt[3]) / gt[5]).astype(np.int32)
    return rows, cols


def rasterize_to_grid(gdf, shape, gt, proj, all_touched=True):
    """Burn any geometry type onto the DTM grid as a boolean mask."""
    rows, cols = shape
    mem = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    mem.SetGeoTransform(gt)
    mem.SetProjection(proj)

    srs = osr.SpatialReference()
    srs.ImportFromWkt(proj)
    vec = ogr.GetDriverByName("Memory").CreateDataSource("tmp")
    layer = vec.CreateLayer("tmp", srs=srs, geom_type=ogr.wkbUnknown)
    defn = layer.GetLayerDefn()
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        feat = ogr.Feature(defn)
        feat.SetGeometry(ogr.CreateGeometryFromWkb(geom.wkb))
        layer.CreateFeature(feat)
        feat = None

    gdal.RasterizeLayer(mem, [1], layer, burn_values=[1],
                        options=["ALL_TOUCHED=TRUE"] if all_touched else [])
    mask = mem.GetRasterBand(1).ReadAsArray().astype(bool)
    mem = None
    vec = None
    return mask


def outline_vertices(geom, max_n=None, rng=None):
    """Exterior vertices of a (Multi)Polygon, shuffled and optionally capped."""
    coords = []
    for part in split_into_parts(geom):
        coords.extend(list(part.exterior.coords)[:-1])   # drop the closing repeat
    if not coords:
        return []
    if rng is not None:
        rng.shuffle(coords)
    if max_n and len(coords) > max_n:
        coords = coords[:max_n]
    return coords


def shared_edge_m(a, b):
    """Length of boundary shared by a and b (0 if they only touch at a point)."""
    t = a.intersection(b)
    return t.length if not t.is_empty else 0.0


# %%
# ----------------------------------------------------------------------
# 3. READ EVERYTHING  (steps 1-5)
# ----------------------------------------------------------------------
ag = read_layer(SOURCE_GPKG, LAYER_AG)
aus = read_layer(SOURCE_GPKG, LAYER_AS)
streams = read_layer(STREAMS_FILE)
forest = read_layer(FOREST_FILE)
points = read_layer(POINTS_FILE)

dtm, GT, PROJ = read_grid(DTM_FILE)
slope, _, _ = read_grid(SLOPE_FILE)
aspect, _, _ = read_grid(ASPECT_FILE)
GRID_SHAPE = dtm.shape
PIXEL_M = (abs(GT[1]) + abs(GT[5])) / 2.0
log.info("Grid %s @ %.1f m", GRID_SHAPE, PIXEL_M)
# The three rasters must share one grid, and the whole DTM is held in RAM.
# For a canton-sized 2 m DTM, tile this the way the pipeline does.

CRS = ag.crs
for name in ("aus", "streams", "forest", "points"):
    gdf = globals()[name]
    if gdf.crs != CRS:
        log.info("Reprojecting %s -> %s", name, CRS)
        globals()[name] = gdf.to_crs(CRS)

for col, layer_name in ((AG_ID_COL, LAYER_AG), (AS_LINK_COL, LAYER_AS)):
    src = ag if layer_name == LAYER_AG else aus
    if col not in src.columns:
        raise SystemExit(f"{col!r} missing from layer {layer_name!r}. "
                         f"Available: {list(src.columns)}")


# %%
# ----------------------------------------------------------------------
# 4. THE MATRIX -- one row per Ausloesungsgebiet (re-indexed in step 8)
# ----------------------------------------------------------------------
matrix = pd.DataFrame(index=pd.Index(ag[AG_ID_COL].values, name=AG_ID_COL))
matrix["area_m2"] = ag.geometry.area.values
log.info("Matrix initialised: %d Ausloesungsgebiete", len(matrix))


# %%
# ----------------------------------------------------------------------
# 5. STEP 6 -- downslope trace to a stream
#
# From each outline vertex, step downslope along the local aspect direction.
# A trace ends when it has climbed UPSLOPE_TOLERANCE_M above the lowest point
# it reached, when it leaves the grid, or at the hard limit. Landing on a
# stream pixel is a hit and stops that trace.
#
# Vertices are shuffled and walked in batches of VERTEX_BATCH; the search
# stops at the first batch containing a hit, so polygons that drain straight
# into a stream cost one batch instead of a full outline.
# ----------------------------------------------------------------------
stream_mask = rasterize_to_grid(streams, GRID_SHAPE, GT, PROJ, all_touched=True)
log.info("STEP 6: %d stream pixels on the grid", int(stream_mask.sum()))

max_steps = int(np.ceil(HARD_TRACE_LIMIT_M / PIXEL_M))
rng = np.random.default_rng(RANDOM_SEED)
rows_to_run = select_rows(matrix, STEP_FILTERS["stream"], "stream")

res = {}
for ag_id, geom in zip(ag[AG_ID_COL], ag.geometry):
    if ag_id not in rows_to_run:
        continue
    verts = outline_vertices(geom, MAX_VERTICES_PER_POLYGON, rng)
    if not verts:
        continue

    tried = 0
    hit_any = False
    best_dist = np.nan
    n_hit = 0

    for start in range(0, len(verts), VERTEX_BATCH):
        batch = verts[start:start + VERTEX_BATCH]
        r0, c0 = world_to_pixel([p[0] for p in batch], [p[1] for p in batch], GT)
        inside = (r0 >= 0) & (r0 < GRID_SHAPE[0]) & (c0 >= 0) & (c0 < GRID_SHAPE[1])
        r0, c0 = r0[inside], c0[inside]
        if len(r0) == 0:
            continue

        direction = aspect_to_direction_index(aspect[r0, c0])
        hit = np.zeros(len(r0), dtype=bool)
        steps_taken = np.zeros(len(r0), dtype=np.int32)

        def on_advance(step, idx, next_rows, next_cols, next_elev):
            if len(idx) == 0:
                return None
            steps_taken[idx] = step + 1
            on_stream = stream_mask[next_rows, next_cols]
            hit[idx[on_stream]] = True
            return on_stream          # a trace stops as soon as it reaches water

        walk_downslope(r0, c0, direction, dtm, GRID_SHAPE[0], GRID_SHAPE[1],
                       max_steps, on_advance,
                       climb_tolerance_m=UPSLOPE_TOLERANCE_M)

        tried += int(len(r0))
        if hit.any():
            hit_any = True
            n_hit = int(hit.sum())
            best_dist = float(steps_taken[hit].min() * PIXEL_M)
            break                     # early exit -- don't walk the rest

    res[ag_id] = (hit_any, tried, n_hit, best_dist)

if res:
    got = pd.DataFrame.from_dict(
        res, orient="index",
        columns=["reaches_stream", "n_vertices_tried", "n_vertices_hit", "stream_dist_m"])
    matrix = matrix.join(got)
matrix["reaches_stream"] = matrix["reaches_stream"].astype("boolean")
log.info("STEP 6: %d of %d polygons reach a stream; %.0f vertices walked on average",
         int(matrix["reaches_stream"].fillna(False).sum()), len(rows_to_run),
         matrix["n_vertices_tried"].mean())


# %%
# ----------------------------------------------------------------------
# 6. STEP 7 -- known phenomenon within POINT_BUFFER_M
# ----------------------------------------------------------------------
rows_to_run = select_rows(matrix, STEP_FILTERS["points"], "points")

if POINT_CODE_COLUMN not in points.columns:
    raise SystemExit(f"{POINT_CODE_COLUMN!r} not in the point layer. "
                     f"Available: {list(points.columns)}")

codes = points[POINT_CODE_COLUMN].astype(str)
if POINT_CODE_MATCH == "exact":
    keep = codes.isin(POINT_CODE_VALUES)
else:
    keep = codes.str.contains("|".join(POINT_CODE_VALUES), case=False, na=False)
points_sel = points[keep]
log.info("STEP 7: %d of %d points match %s in %r",
         len(points_sel), len(points), POINT_CODE_VALUES, POINT_CODE_COLUMN)

ag_buf = ag.loc[ag[AG_ID_COL].isin(rows_to_run), [AG_ID_COL, "geometry"]].copy()
ag_buf["geometry"] = ag_buf.geometry.buffer(POINT_BUFFER_M)

joined = gpd.sjoin(ag_buf, points_sel[[POINT_CODE_COLUMN, "geometry"]],
                   how="left", predicate="intersects")
hits = joined.groupby(AG_ID_COL)[POINT_CODE_COLUMN].agg(
    near_phenomenon=lambda s: bool(s.notna().any()),
    n_phenomena=lambda s: int(s.notna().sum()),
)
matrix = matrix.join(hits)
matrix["near_phenomenon"] = matrix["near_phenomenon"].astype("boolean")
log.info("STEP 7: %d polygons have a matching point within %s m",
         int(matrix["near_phenomenon"].fillna(False).sum()), POINT_BUFFER_M)


# %%
# ----------------------------------------------------------------------
# 7. STEP 8 -- split on the forest boundary; every piece becomes its own
#    feature with a new unique ag_uid, and the matrix is re-indexed onto it.
#
#    Auslaufstreifen are re-attached using the link the pipeline already
#    wrote (src_poly_id): only the parts of *that* AG are candidates, and
#    among them the one with the same forest status and the longest shared
#    edge wins. AS parts that end up with no AG part are dropped.
# ----------------------------------------------------------------------
rows_to_run = select_rows(matrix, STEP_FILTERS["forest"], "forest")
forest_union = make_valid(dissolve_geoms(forest.geometry.values))


def split_on_forest(geom):
    """[(in_forest, part_geom), ...]"""
    out = []
    for flag, piece in ((True, geom.intersection(forest_union)),
                        (False, geom.difference(forest_union))):
        if piece.is_empty:
            continue
        for part in split_into_parts(make_valid(piece)):
            if part.area >= MIN_PART_AREA_M2:
                out.append((flag, part))
    return out


ag_rows = []
for ag_id, geom in zip(ag[AG_ID_COL], ag.geometry):
    if ag_id not in rows_to_run:                       # not processed: kept whole
        ag_rows.append({"parent_poly_id": ag_id, "in_forest": pd.NA, "geometry": geom})
        continue
    for flag, part in split_on_forest(geom):
        ag_rows.append({"parent_poly_id": ag_id, "in_forest": flag, "geometry": part})

ag_parts = gpd.GeoDataFrame(ag_rows, geometry="geometry", crs=CRS)
ag_parts.insert(0, "ag_uid", np.arange(1, len(ag_parts) + 1))    # the new unique id
log.info("STEP 8: Ausloesungsgebiet %d -> %d parts", len(ag), len(ag_parts))

as_rows = []
for i, row in aus.iterrows():
    for flag, part in split_on_forest(row.geometry):
        as_rows.append({"parent_poly_id": row[AS_LINK_COL], "in_forest": flag,
                        "geometry": part})
as_parts = gpd.GeoDataFrame(as_rows, geometry="geometry", crs=CRS)
as_parts.insert(0, "as_uid", np.arange(1, len(as_parts) + 1))
log.info("STEP 8: Auslaufstreifen %d -> %d parts", len(aus), len(as_parts))

# --- re-attach each AS part to one AG part ----------------------------
parts_by_parent = {pid: idxs for pid, idxs in
                   ag_parts.groupby("parent_poly_id").groups.items()}

link_uid, link_same = [], []
for _, srow in as_parts.iterrows():
    candidates = parts_by_parent.get(srow["parent_poly_id"], [])
    scored = [(shared_edge_m(srow.geometry, ag_parts.geometry.loc[j]), j) for j in candidates]
    scored = [(s, j) for s, j in scored if s > 0]

    same = [(s, j) for s, j in scored
            if ag_parts["in_forest"].loc[j] is not pd.NA
            and ag_parts["in_forest"].loc[j] == srow["in_forest"]]
    pool = same if (FOREST_LINK_REQUIRE_SAME and same) else scored

    if pool:
        _, j = max(pool)
        link_uid.append(int(ag_parts["ag_uid"].loc[j]))
        link_same.append(bool(same))
    else:
        link_uid.append(pd.NA)
        link_same.append(False)

as_parts["ag_uid"] = link_uid
as_parts["same_forest_status"] = link_same

n_dropped = int(as_parts["ag_uid"].isna().sum())
as_parts = as_parts[as_parts["ag_uid"].notna()].copy()
as_parts["ag_uid"] = as_parts["ag_uid"].astype(int)
log.info("STEP 8: %d AS parts attached (%d by matching forest status), %d dropped as unlinked",
         len(as_parts), int(as_parts["same_forest_status"].sum()), n_dropped)

# --- re-index the matrix onto ag_uid ----------------------------------
# Each part inherits its parent's steps 6-7 results, then gains its own
# forest columns. From here on ag_uid is the identity everything uses.
matrix = (ag_parts[["ag_uid", "parent_poly_id", "in_forest"]]
          .merge(matrix.reset_index(), left_on="parent_poly_id", right_on=AG_ID_COL,
                 how="left")
          .drop(columns=[AG_ID_COL])
          .set_index("ag_uid"))
matrix["part_area_m2"] = ag_parts.set_index("ag_uid").geometry.area
matrix["n_siblings"] = matrix.groupby("parent_poly_id")["parent_poly_id"].transform("size")
matrix["straddles_forest"] = matrix["n_siblings"] > 1
matrix["n_auslaufstreifen"] = (as_parts.groupby("ag_uid").size()
                               .reindex(matrix.index).fillna(0).astype(int))
log.info("STEP 8: matrix re-indexed onto ag_uid -- %d rows", len(matrix))


# %%
# ----------------------------------------------------------------------
# 8. STEP 9 -- IK30 / IK100 / IK300
# ----------------------------------------------------------------------
def classify_ik(row):
    """>>> HERE <<< your combination table goes in this function.

    `row` carries every matrix column: reaches_stream, stream_dist_m,
    near_phenomenon, n_phenomena, in_forest, straddles_forest, part_area_m2,
    n_auslaufstreifen, parent_poly_id, ...

    Returns (IK30, IK100, IK300), each 0-3. The placeholder below only exists
    so the columns are populated end to end -- replace it wholesale.
    """
    if row.get("reaches_stream") and row.get("near_phenomenon"):
        return 3, 3, 2
    if row.get("reaches_stream"):
        return 2, 2, 1
    if row.get("near_phenomenon"):
        return 1, 1, 1
    return 0, 0, 0


ik = matrix.apply(lambda r: pd.Series(classify_ik(r), index=["IK30", "IK100", "IK300"]),
                  axis=1)
matrix = matrix.join(ik)

ag_parts = ag_parts.merge(matrix[["IK30", "IK100", "IK300"]],
                          left_on="ag_uid", right_index=True, how="left")
# an Auslaufstreifen inherits the class of the AG part it is attached to
as_parts = as_parts.merge(matrix[["IK30", "IK100", "IK300"]],
                          left_on="ag_uid", right_index=True, how="left")

for col in ("IK30", "IK100", "IK300"):
    log.info("STEP 9: %s distribution: %s", col,
             matrix[col].value_counts().sort_index().to_dict())


# %%
# ----------------------------------------------------------------------
# 9. WRITE OUT
# ----------------------------------------------------------------------
ag_parts["Kategorie"] = "Ausloesungsgebiet"
as_parts["Kategorie"] = "Auslaufstreifen"

if os.path.exists(OUT_GPKG):
    os.remove(OUT_GPKG)
ag_parts.to_file(OUT_GPKG, layer="ausloesungsgebiet", driver="GPKG")
as_parts.to_file(OUT_GPKG, layer="auslaufstreifen", driver="GPKG")
matrix.to_csv(OUT_MATRIX_CSV)

log.info("Wrote %s (2 layers) and %s", OUT_GPKG, OUT_MATRIX_CSV)
print(matrix.head(20))
