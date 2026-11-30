"""
classify_mudslides -- classify digitised mudslide polygons into intensity
classes (IK30 / IK100 / IK300).

Reads the digitise_mudslides output (Release Area + Runout Strip) plus a forest
layer, a phenomenon point layer, a rendered stream raster, and the DTM/aspect
grids, then assigns each polygon an intensity class.

Each Release Area (RA) polygon is first split on the forest boundary; every
piece becomes a feature with a unique ra_uid. Runout Strips (RS) are split the
same way and each piece re-attached to the RA piece it was grown from.

Style mirrors digitise_mudslides.MudslideDigitiser: one object, one method per
step, chainable, run each yourself or call run_all(). Results are held on the
object (no checkpoint/skip layer); the only disk write is the final GeoPackage.

Depends on dtm_utils (walk_downslope, aspect_to_direction_index) and geom_utils
(split_into_parts, make_valid, dissolve_geoms).
"""

import os
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as _numpy
import pandas as _pandas
import geopandas as _geopandas
from osgeo import gdal as _gdal
from numpy.typing import ArrayLike
from shapely.geometry import LineString, box as _box
from shapely import force_2d, make_valid
from shapely.geometry import Point, LineString
from shapely.ops import unary_union, polygonize
from shapely.prepared import prep

from dtm_utils import aspect_to_direction_index, walk_downslope
from geom_utils import _shared_edge, _as_lines, split_into_parts, make_valid, dissolve_geoms, split_runout_on_release_split

_gdal.UseExceptions()

log = logging.getLogger("classify")

# Default intensity-class values fand the columns they go in.
IK_COLS: List[str] = ["IK30", "IK100", "IK300"]
IK_A: List[int] = [0, 2, 2]    # Tobel ohne Spuren / Wiesland ohne Spuren / Auslaufstreifen Tobel
IK_B: List[int] = [1, 2, 2]   # Tobel mit Abrissen <0.5 m / Wiesland mit Spuren / Wald ohne Tobel oder Bach
IK_C: List[int] = [2, 2, 2]   # Tobel mit Abrissen >0.5 m (<2.0 m)

# Intensity classes for runout strips
IK_Alpha: List[int] = [0, 1, 1]    # for Kat. kurz 1 and 2
IK_Beta: List[int] = [1, 1, 1]  # unused for now

_SNAP = 1e-6  # metres: tolerance for boundary-contact / zero-length tests

# ======================================================================
# module-level helpers (pure; no object state)
# ======================================================================
def raster_to_grid(
        path: str,
    ) -> Tuple[_numpy.ndarray, Tuple[float, ...], str]:
    """
    Function to read a single-band raster into an array, converting nodata to
    NaN.

    :param path:    path to the raster file
    :type path:     str

    :return:        (array as float32, geotransform, projection WKT)
    :rtype:         tuple of (numpy.ndarray, tuple, str)
    """
    ds = _gdal.Open(path)
    band = ds.GetRasterBand(1)
    arr = band.ReadAsArray().astype(_numpy.float32)
    nod = band.GetNoDataValue()
    if nod is not None:
        arr[arr == nod] = _numpy.nan
    gt, proj = ds.GetGeoTransform(), ds.GetProjection()
    ds = None
    return arr, gt, proj


def world_to_pixel(
        xs: ArrayLike,
        ys: ArrayLike,
        gt: Sequence[float],
    ) -> Tuple[_numpy.ndarray, _numpy.ndarray]:
    """
    Function to convert world coordinates to integer pixel (row, col) indices
    via a geotransform.

    :param xs:  world x-coordinates
    :type xs:   array-like
    :param ys:  world y-coordinates
    :type ys:   array-like
    :param gt:  GDAL-style geotransform (6 coefficients)
    :type gt:   sequence of float

    :return:    (rows, cols) integer index arrays
    :rtype:     tuple of (numpy.ndarray, numpy.ndarray)
    """
    cols = ((_numpy.asarray(xs) - gt[0]) / gt[1]).astype(_numpy.int32)
    rows = ((_numpy.asarray(ys) - gt[3]) / gt[5]).astype(_numpy.int32)
    return rows, cols


def outline_vertices(
        geom: Any,
        max_n: Optional[int] = None,
        rng: Optional[_numpy.random.Generator] = None,
    ) -> List[Tuple[float, float]]:
    """
    Function to collect the exterior vertices of a (Multi)Polygon, optionally
    shuffled and capped.

    :param geom:    polygon or multipolygon to read vertices from
    :type geom:     shapely.geometry.Polygon or shapely.geometry.MultiPolygon
    :param max_n:   cap on the number of vertices returned, or None for all
                    (default: None)
    :type max_n:    int or None
    :param rng:     random generator used to shuffle before capping, or None to
                    keep source order (default: None)
    :type rng:      numpy.random.Generator or None

    :return:        list of (x, y) vertex coordinates
    :rtype:         list of tuple of (float, float)
    """
    coords: List[Tuple[float, float]] = []
    for part in split_into_parts(geom):
        coords.extend(list(part.exterior.coords)[:-1])
    if not coords:
        return []
    if rng is not None:
        rng.shuffle(coords)
    if max_n and len(coords) > max_n:
        coords = coords[:max_n]
    return coords


def split_geometry_on_layer(
        geom: Any,
        layer_union: Any,
        min_part_area_m2: float = 50.0,
    ) -> List[Tuple[bool, Any]]:
    """
    Function to split a geometry into the parts inside and outside a layer
    union, dropping slivers below a minimum area.

    Only tells you which side of the union each part falls on (True = inside),
    not which individual layer polygon it belongs to.

    :param geom:                geometry to split
    :type geom:                 shapely.geometry.Polygon or MultiPolygon
    :param layer_union:         dissolved union of the layer polygons to split on
    :type layer_union:          shapely.geometry.Polygon or MultiPolygon
    :param min_part_area_m2:    drop resulting parts smaller than this, in square
                                metres (default: 50.0)
    :type min_part_area_m2:     float

    :return:                    list of (inside_flag, part) tuples
    :rtype:                     list of tuple of (bool, shapely geometry)
    """
    out: List[Tuple[bool, Any]] = []
    for flag, piece in ((True,  geom.intersection(layer_union)),
                        (False, geom.difference(layer_union))):
        if piece.is_empty:
            continue
        for part in split_into_parts(make_valid(piece)):
            if part.area >= min_part_area_m2:
                out.append((flag, part))
    return out


def split_layer_on_forest(
        gdf: "_geopandas.GeoDataFrame",
        layer_union: Any,
        crs: Any,
        id_col: str,
        min_part_area_m2: float = 50.0,
    ) -> "_geopandas.GeoDataFrame":
    """
    Function to split every polygon in a layer on the boundary of another layer,
    tagging each part with its parent id and an in_forest flag.

    Parts fully outside the union (or geometries that fail to split) keep the
    original geometry with in_forest False.

    :param gdf:                 layer whose polygons are split
    :type gdf:                  geopandas.GeoDataFrame
    :param layer_union:         dissolved union to split on (the forest)
    :type layer_union:          shapely.geometry.Polygon or MultiPolygon
    :param crs:                 CRS assigned to the returned GeoDataFrame
    :type crs:                  any CRS accepted by geopandas
    :param id_col:              name of the parent-id column carried onto parts
    :type id_col:               str
    :param min_part_area_m2:    drop split parts smaller than this (default: 50.0)
    :type min_part_area_m2:     float

    :return:                    parts with the parent id, in_forest flag and geometry
    :rtype:                     geopandas.GeoDataFrame
    """
    rows: List[Dict[str, Any]] = []
    for _, row in gdf.iterrows():
        parts = split_geometry_on_layer(row.geometry, layer_union, min_part_area_m2)
        if not parts:
            rows.append({id_col: row[id_col], "in_forest": False, "geometry": row.geometry})
            continue
        for flag, part in parts:
            rows.append({id_col: row[id_col], "in_forest": flag, "geometry": part})
    return _geopandas.GeoDataFrame(rows, geometry="geometry", crs=crs)


def resample_raster_to_grid(
        raster_path: str,
        ref_raster_path: str,
    ) -> _numpy.ndarray:
    """
    Function to warp a raster onto the grid of a reference raster.

    Uses resampleAlg='max' so a thin coloured line is never averaged away.

    :param raster_path:     raster to resample
    :type raster_path:      str
    :param ref_raster_path: reference raster whose grid is matched
    :type ref_raster_path:  str

    :return:                array on the reference grid
    :rtype:                 numpy.ndarray
    """
    ref_ds = _gdal.Open(ref_raster_path)
    gt = ref_ds.GetGeoTransform()
    xs, ys = ref_ds.RasterXSize, ref_ds.RasterYSize
    minx, maxy = gt[0], gt[3]
    maxx, miny = minx + xs * gt[1], maxy + ys * gt[5]
    proj = ref_ds.GetProjection()
    ref_ds = None

    warped = _gdal.Warp("", raster_path, format="MEM", dstSRS=proj,
                        outputBounds=(minx, miny, maxx, maxy),
                        width=xs, height=ys, resampleAlg="max")
    arr = warped.ReadAsArray().astype(_numpy.float32)
    warped = None
    return arr


def detect_lines_in_raster(
        arr: _numpy.ndarray,
    ) -> _numpy.ndarray:
    """
    Function to detect coloured lines in a raster as a boolean mask.

    For a multi-channel image, a pixel is a line where the channels differ
    strongly (a coloured stroke on a white background); for single-channel
    input, any non-white pixel counts.

    :param arr: raster array, single- or multi-channel (channels first)
    :type arr:  numpy.ndarray

    :return:    boolean mask, True where a line is present
    :rtype:     numpy.ndarray
    """
    if arr.ndim == 3:
        return (arr[:3].max(axis=0) - arr[:3].min(axis=0)) > 30
    return arr < 250


# ======================================================================
# CLASSIFIER
# ======================================================================
class MudslideClassifier:
    """Classify digitised mudslide polygons into IK30 / IK100 / IK300."""

    # ------------------------------------------------------------------
    # setup: rasters + config go in here
    # ------------------------------------------------------------------
    def __init__(
            self,
            source_file: str,
            streams_file: str,
            forest_file: str,
            points_file: str,
            elevation_file: str,
            slope_file: str,
            aspect_file: str,
            output_file: str,
            *,
            points_layer: Optional[str] = None,
            category_field: str = "Category",
            release_label: str = "Release Area",
            runout_label: str = "Runout Strip",
            parent_id_col: str = "poly_id",
            min_part_area_m2: float = 50.0,
            point_code_column: str = "code",
            point_code_values: Optional[Sequence[str]] = None,
            point_code_contains: Optional[str] = "Abr",
            upslope_tolerance_m: float = 2.0,
            hard_trace_limit_m: float = 2000.0,
            max_vertices_per_polygon: int = 200,
            vertex_batch: int = 32,
            random_seed: int = 42,
            ik_hit: Optional[Sequence[int]] = None,
            ik_miss: Optional[Sequence[int]] = None,
            enable_plots: bool = False,
        ):
        """
        Function to initialise the classifier: store paths and config, and load
        the DTM/aspect grids that define the working raster grid.

        :param source_file:            digitise_mudslides output GeoPackage
        :type source_file:             str
        :param streams_file:           rendered stream raster (coloured lines)
        :type streams_file:            str
        :param forest_file:            forest polygon layer
        :type forest_file:             str
        :param points_file:            phenomenon point layer
        :type points_file:             str
        :param elevation_file:               DTM (elevation) raster
        :type elevation_file:                str
        :param aspect_file:            aspect raster aligned with the DTM
        :type aspect_file:             str
        :param output_file:            output GeoPackage to write
        :type output_file:             str
        :param points_layer:           layer name inside points_file, or None
                                       for the default layer (default: None)
        :type points_layer:            str or None
        :param category_field:         attribute naming the category in the
                                       source (default: "Category")
        :type category_field:          str
        :param release_label:          category value for Release Area polygons
                                       (default: "Release Area")
        :type release_label:           str
        :param runout_label:           category value for Runout Strip polygons
                                       (default: "Runout Strip")
        :type runout_label:            str
        :param parent_id_col:          shared key linking a strip to its release
                                       area; the digitise output populates
                                       src_poly_id for both (default: "src_poly_id")
        :type parent_id_col:           str
        :param min_part_area_m2:       drop forest-split slivers below this, in
                                       square metres (default: 50.0)
        :type min_part_area_m2:        float
        :param point_code_column:      column in the point layer to match on
                                       (default: "code")
        :type point_code_column:       str
        :param point_code_values:      exact values that count as a match;
                                       defaults to ["Vnaess", "Wulst"] when None
        :type point_code_values:       sequence of str or None
        :param point_code_contains:    case-insensitive substring that also
                                       counts as a match, or None (default: "Abr")
        :type point_code_contains:     str or None
        :param upslope_tolerance_m:    how far a stream trace may climb above its
                                       running low point before stopping (default: 2.0)
        :type upslope_tolerance_m:     float
        :param hard_trace_limit_m:     absolute cap on trace length, in metres
                                       (default: 2000.0)
        :type hard_trace_limit_m:      float
        :param max_vertices_per_polygon: cap on outline vertices traced per
                                       polygon (default: 200)
        :type max_vertices_per_polygon: int
        :param vertex_batch:           vertices walked per batch; stop at the
                                       first batch with a hit (default: 32)
        :type vertex_batch:            int
        :param random_seed:            seed for the vertex shuffle (default: 42)
        :type random_seed:             int
        :param ik_hit:                 intensity values for a HIT; defaults to
                                       IK_HIT when None
        :type ik_hit:                  sequence of int or None
        :param ik_miss:                intensity values for a MISS; defaults to
                                       IK_MISS when None
        :type ik_miss:                 sequence of int or None
        :param enable_plots:           draw a matplotlib figure after each step
                                       when True (default: False)
        :type enable_plots:            bool
        """
        self.source_file = source_file
        self.streams_file = streams_file
        self.forest_file = forest_file
        self.points_file = points_file
        self.points_layer = points_layer
        self.elevation_file = elevation_file
        self.aspect_file = aspect_file
        self.output_file = output_file

        self.category_field = category_field
        self.release_label = release_label
        self.runout_label = runout_label
        self.parent_id_col = parent_id_col
        self.min_part_area_m2 = min_part_area_m2

        self.point_code_column = point_code_column
        self.point_code_values = list(point_code_values) if point_code_values is not None else ["Vnaess", "Wulst"]
        self.point_code_contains = point_code_contains

        self.upslope_tolerance_m = upslope_tolerance_m
        self.hard_trace_limit_m = hard_trace_limit_m
        self.max_vertices_per_polygon = max_vertices_per_polygon
        self.vertex_batch = vertex_batch
        self.random_seed = random_seed

        self.enable_plots = enable_plots

        # --- load the DTM / aspect grids (define the working grid) -----
        self.dtm, self.gt, self.proj = raster_to_grid(elevation_file)
        self.aspect, _, _ = raster_to_grid(aspect_file)
        self.grid_shape = self.dtm.shape
        self.pixel_m = (abs(self.gt[1]) + abs(self.gt[5])) / 2.0
        log.info("DTM grid %s @ %.1f m", self.grid_shape, self.pixel_m)

        # --- step results (populated as you go) ------------------------
        self.crs: Any = None
        self.release: Optional["_geopandas.GeoDataFrame"] = None   # Release Area rows
        self.runout: Optional["_geopandas.GeoDataFrame"] = None    # Runout Strip rows
        self.forest: Optional["_geopandas.GeoDataFrame"] = None
        self.points: Optional["_geopandas.GeoDataFrame"] = None
        self.ra_parts: Optional["_geopandas.GeoDataFrame"] = None  # split Release Area
        self.rs_parts: Optional["_geopandas.GeoDataFrame"] = None  # split Runout Strip
        self.stream_mask: Optional[_numpy.ndarray] = None

    def _require(self, value: Any, what: str, step: str) -> Any:
        """
        Function to guard a step's prerequisite, raising a clear error when an
        earlier step has not populated the value it depends on.

        :param value:   attribute the step needs; None means "not set yet"
        :type value:    object
        :param what:    human-readable name of the missing prerequisite
        :type what:     str
        :param step:    name of the step performing the check
        :type step:     str

        :return:        `value` unchanged, when it is not None
        :rtype:         object

        :raises RuntimeError:   if `value` is None
        """
        if value is None:
            raise RuntimeError(f"{step}() needs {what} first -- call the earlier step.")
        return value

    # ------------------------------------------------------------------
    # STEP 1 -- read inputs, clip forest to the DTM extent
    # ------------------------------------------------------------------
    def read_inputs(self) -> "MudslideClassifier":
        """
        Function to read the source polygons (split into Release Area and Runout
        Strip), the forest and point layers, reproject them to the source CRS,
        and clip the forest to the DTM extent.

        :return:                self, for chaining
        :rtype:                 MudslideClassifier
        """
        log.info("STEP 1: reading inputs")
        src = _geopandas.read_file(self.source_file)
        self.release = src[src[self.category_field] == self.release_label].copy()
        self.runout = src[src[self.category_field] == self.runout_label].copy()
        self.crs = self.release.crs
        log.info("  %d Release Area, %d Runout Strip", len(self.release), len(self.runout))

        forest = _geopandas.read_file(self.forest_file)
        points = (_geopandas.read_file(self.points_file, layer=self.points_layer)
                  if self.points_layer else _geopandas.read_file(self.points_file))

        if forest.crs != self.crs:
            forest = forest.to_crs(self.crs)
        if points.crs != self.crs:
            points = points.to_crs(self.crs)

        minx, maxy = self.gt[0], self.gt[3]
        maxx, miny = minx + self.grid_shape[1] * self.gt[1], maxy + self.grid_shape[0] * self.gt[5]
        extent = _box(minx, miny, maxx, maxy)
        n0 = len(forest)
        forest = forest[forest.intersects(extent)].copy()
        log.info("  forest clipped to DTM extent: %d -> %d polygons", n0, len(forest))

        self.forest = forest
        self.points = points
        if self.enable_plots:
            self.plot_step("STEP 1: inputs", ra_g=self.release, rs_g=self.runout)
        return self


    # ------------------------------------------------------------------
    # STEP 2 -- split on the forest boundary; re-attach strips to areas
    # ------------------------------------------------------------------
    def _downslope_cut(self, p, prep_runout, direction_grid, max_steps):
        """Walk downslope from p until the track leaves the strip; return that track."""
        r0, c0 = world_to_pixel([p.x], [p.y], self.gt)
        r0 = _numpy.atleast_1d(_numpy.asarray(r0, dtype=int))
        c0 = _numpy.atleast_1d(_numpy.asarray(c0, dtype=int))
        nr_g, nc_g = self.grid_shape
        if not (0 <= r0[0] < nr_g and 0 <= c0[0] < nc_g):
            return None

        coords = [(p.x, p.y)]           # start exactly on the boundary vertex
        state = {"inside": False, "done": False}

        def on_advance(step, idx, nr, nc, ne):
            if len(idx) == 0 or state["done"]:
                return None
            rr, cc = int(nr[0]), int(nc[0])
            x = self.gt[0] + (cc + 0.5) * self.gt[1] + (rr + 0.5) * self.gt[2]
            y = self.gt[3] + (cc + 0.5) * self.gt[4] + (rr + 0.5) * self.gt[5]
            coords.append((x, y))
            inside = prep_runout.contains(Point(x, y))
            if inside:
                state["inside"] = True
                return _numpy.array([False])       # keep walking
            state["done"] = True                    # crossed the lower edge -> stop
            return _numpy.array([True])             # (True = terminate this walker)

        walk_downslope(
            r0, c0, direction_grid[r0, c0], self.dtm,
            nr_g, nc_g, max_steps, on_advance,
            climb_tolerance_m=self.upslope_tolerance_m,
            direction_grid=direction_grid,
        )

        if not state["inside"] or len(coords) < 2:
            return None
        return LineString(coords)

    def _split_runout_downslope(self, runout_geom, parts, direction_grid):
        runout_geom = force_2d(make_valid(runout_geom))
        prep_runout = prep(runout_geom)
        snap = getattr(self, "edge_snap_m", 0.5)

        # Which release parts does this strip relate to? Prefer shared edge,
        # but fall back to overlap / proximity so overlapping strips still link.
        touched = []
        for _, prow in parts.iterrows():
            pgeom = force_2d(prow.geometry)
            edge = _shared_edge(runout_geom, pgeom, snap=snap)
            edge_len = edge.length if not edge.is_empty else 0.0
            overlap = runout_geom.intersection(pgeom).area
            touched.append((prow["ra_uid"], prow["in_forest"], pgeom, edge, edge_len, overlap))

        # Keep only parts with a real relationship (edge OR overlap).
        related = [t for t in touched if t[4] > _SNAP or t[5] > 0.0]

        if not related:
            # Nothing overlaps/abuts -> nearest part wins (never leave it NA).
            nearest = min(
                touched,
                key=lambda t: runout_geom.distance(t[2]),
            )
            return [(runout_geom, nearest[0], nearest[1], False)]

        if len(related) == 1:
            t = related[0]
            return [(runout_geom, t[0], t[1], False)]

        # ---- multiple related parts: try to cut, as before ----
        split_pts = []
        edged = [t for t in related if t[4] > _SNAP]
        for i in range(len(edged)):
            for j in range(i + 1, len(edged)):
                meet = edged[i][3].intersection(edged[j][3])
                for g in getattr(meet, "geoms", [meet]):
                    if g.geom_type == "Point" and not g.is_empty:
                        split_pts.append(g)

        max_steps = int(_numpy.ceil(self.hard_trace_limit_m / self.pixel_m))
        cuts = [ln for p in split_pts
                if (ln := self._downslope_cut(p, prep_runout, direction_grid,
                                            max_steps)) is not None
                and ln.length > _SNAP]

        def assign(geom):
            # greatest overlap, then nearest -- your original rule
            best = max(related, key=lambda t: geom.intersection(t[2]).area)
            if geom.intersection(best[2]).area > 0:
                return best[0], best[1]
            best = min(related, key=lambda t: geom.distance(t[2]))
            return best[0], best[1]

        if not cuts:
            uid, inf = assign(runout_geom)
            return [(runout_geom, uid, inf, False)]

        net = unary_union([runout_geom.boundary] + cuts)
        pieces = [g for g in polygonize(net) if g.area >= self.min_part_area_m2]
        if len(pieces) <= 1:
            uid, inf = assign(runout_geom)
            return [(runout_geom, uid, inf, False)]

        out = []
        for piece in pieces:
            uid, inf = assign(piece)
            out.append((piece, uid, inf, True))
        return out

    
    def split_on_forest(self) -> "MudslideClassifier":
        """
        Split release-area polygons on the forest boundary and give each part a
        unique UID. Then split each runout strip so it follows the release-area
        split: where a parent release area divides at the edge shared with its
        runout, the runout is cut from that shared vertex by walking downslope
        (per the DEM aspect) until the track leaves the strip. Each runout piece
        is linked to the release-area part it borders.

        :return: self, for chaining
        :raises RuntimeError: if inputs have not been read yet
        """
        self._require(self.release, "inputs", "split_on_forest")
        log.info("STEP 2: splitting on forest boundary")

        layer_union = make_valid(dissolve_geoms(self.forest.geometry.values))
        pid = self.parent_id_col
        geom_col = self.runout.geometry.name

        # 1) Split RELEASE AREAS on the forest boundary; assign unique ids.
        ra_parts = split_layer_on_forest(
            self.release, layer_union, self.crs, pid, self.min_part_area_m2,
        )
        ra_parts.insert(0, "ra_uid", _numpy.arange(1, len(ra_parts) + 1))

        log.info(
            "  RA %d -> %d parts (%d forest, %d non-forest)",
            len(self.release), len(ra_parts),
            int((ra_parts["in_forest"] == True).sum()),
            int((ra_parts["in_forest"] == False).sum()),
        )

        # 2) Split each runout to follow its parent's release-area split,
        #    walking downslope from each triple point.
        direction_grid = aspect_to_direction_index(self.aspect)
        self.direction_grid = direction_grid  # reuse in STEP 4

        ra_by_parent = {k: sub for k, sub in ra_parts.groupby(pid)}
        split_parents = {k for k, sub in ra_by_parent.items() if len(sub) > 1}
        n_candidates = int(self.runout[pid].isin(split_parents).sum())
        log.info("  %d runouts belong to a split release area (candidates)",
                n_candidates)

        rows: List[dict] = []
        n_split = 0

        for _, srow in self.runout.iterrows():
            base = srow.drop(labels=geom_col).to_dict()
            parts = ra_by_parent.get(srow[pid])

            if parts is None or len(parts) == 0:
                pieces = [(srow.geometry, _pandas.NA, _pandas.NA, False)]
            else:
                pieces = self._split_runout_downslope(
                    srow.geometry, parts, direction_grid,
                )

            if len(pieces) > 1:
                n_split += 1

            for geom, uid, inf, was_split in pieces:
                r = dict(base)
                r[geom_col] = geom
                r["ra_uid"] = uid
                r["in_forest"] = inf
                r["link_dist_m"] = _numpy.nan if _pandas.isna(uid) else 0.0
                r["was_split"] = was_split
                rows.append(r)

        rs_parts = _geopandas.GeoDataFrame(rows, geometry=geom_col, crs=self.crs)
        rs_parts.insert(0, "rs_uid", _numpy.arange(1, len(rs_parts) + 1))

        # 3) Report.
        n_unlinked = int(rs_parts["ra_uid"].isna().sum())
        log.info(
            "  RS %d -> %d parts (%d strips split), attached: %d, unlinked: %d",
            len(self.runout), len(rs_parts), n_split,
            int(rs_parts["ra_uid"].notna().sum()), n_unlinked,
        )
        if n_unlinked:
            shared = set(ra_parts[pid]) & set(rs_parts[pid])
            log.warning(
                "  %d unlinked -- shared parent ids: %d "
                "(if 0, parent_id_col is wrong)",
                n_unlinked, len(shared),
            )

        self.ra_parts = ra_parts
        self.rs_parts = rs_parts

        if self.enable_plots:
            self.plot_step("STEP 2: forest split", ra_g=ra_parts, rs_g=rs_parts)

        return self

    # ------------------------------------------------------------------
    # STEP 3 -- flag forest parts that contain a matching point
    # ------------------------------------------------------------------
    def flag_points(self) -> "MudslideClassifier":
        """
        Function to flag forest parts that contain a matching phenomenon point.

        A point matches when its code is in point_code_values or contains
        point_code_contains (case-insensitive). Sets a has_point column on the
        release-area parts.

        :return:                self, for chaining
        :rtype:                 MudslideClassifier

        :raises RuntimeError:   if the forest split has not run yet
        :raises SystemExit:     if the point-code column is missing
        """
        self._require(self.ra_parts, "the forest split", "flag_points")
        log.info("STEP 3: phenomenon points")
        if self.point_code_column not in self.points.columns:
            raise SystemExit(f"{self.point_code_column!r} not in points. "
                             f"Have: {list(self.points.columns)}")

        codes = self.points[self.point_code_column].astype(str)
        keep = codes.isin(self.point_code_values)
        if self.point_code_contains:
            keep = keep | codes.str.contains(self.point_code_contains, case=False, na=False)
        points_sel = self.points[keep]
        log.info("  %d of %d points match %s or contain %r",
                 len(points_sel), len(self.points), self.point_code_values, self.point_code_contains)

        self.ra_parts["has_point"] = False
        forest_parts = self.ra_parts[self.ra_parts["in_forest"] == True][["ra_uid", "geometry"]]
        if len(points_sel) and len(forest_parts):
            joined = _geopandas.sjoin(forest_parts, points_sel[["geometry"]],
                                      how="inner", predicate="contains")
            self.ra_parts.loc[self.ra_parts["ra_uid"].isin(joined["ra_uid"]), "has_point"] = True
        log.info("  %d forest parts contain a matching point", int(self.ra_parts["has_point"].sum()))

        if self.enable_plots:
            self.plot_step("STEP 3: points in forest parts", ra_g=self.ra_parts, points_g=points_sel)
        return self

    # ------------------------------------------------------------------
    # STEP 4 -- trace remaining forest parts downslope to a stream
    # ------------------------------------------------------------------
    def trace_streams(self) -> "MudslideClassifier":
        """
        Function to trace unresolved forest parts downslope and flag those that
        reach a stream.

        Rasterises the stream layer onto the DTM grid, then from each polygon's
        outline vertices walks downslope (following the flow, tolerating small
        climbs) until a stream cell is hit or the trace limit is reached. Sets a
        reaches_stream column on the release-area parts.

        :return:                self, for chaining
        :rtype:                 MudslideClassifier

        :raises RuntimeError:   if the point flagging has not run yet
        """
        self._require(self.ra_parts, "flagged parts", "trace_streams")
        if "has_point" not in self.ra_parts.columns:
            raise RuntimeError("trace_streams() needs flag_points() first.")
        log.info("STEP 4: stream trace")

        stream_grid = resample_raster_to_grid(self.streams_file, self.elevation_file)
        stream_mask = detect_lines_in_raster(stream_grid)
        assert stream_mask.shape == self.grid_shape, (stream_mask.shape, self.grid_shape)
        log.info("  %d stream cells on the grid (%.3f%%)",
                 int(stream_mask.sum()), 100 * stream_mask.mean())
        self.stream_mask = stream_mask

        direction_grid = aspect_to_direction_index(self.aspect)
        max_steps = int(_numpy.ceil(self.hard_trace_limit_m / self.pixel_m))
        rng = _numpy.random.default_rng(self.random_seed)

        self.ra_parts["reaches_stream"] = _pandas.NA
        to_trace = self.ra_parts.index[(self.ra_parts["in_forest"] == True)
                                       & (~self.ra_parts["has_point"])]
        log.info("  tracing %d unresolved forest parts", len(to_trace))

        for i in to_trace:
            verts = outline_vertices(self.ra_parts.geometry.loc[i],
                                     self.max_vertices_per_polygon, rng)
            if not verts:
                self.ra_parts.loc[i, "reaches_stream"] = False
                continue
            hit_any = False
            for start in range(0, len(verts), self.vertex_batch):
                batch = verts[start:start + self.vertex_batch]
                r0, c0 = world_to_pixel([p[0] for p in batch], [p[1] for p in batch], self.gt)
                ok = (r0 >= 0) & (r0 < self.grid_shape[0]) & (c0 >= 0) & (c0 < self.grid_shape[1])
                r0, c0 = r0[ok], c0[ok]
                if len(r0) == 0:
                    continue
                hit = _numpy.zeros(len(r0), dtype=bool)

                def on_advance(step, idx, nr, nc, ne):
                    if len(idx) == 0:
                        return None
                    on_stream = stream_mask[nr, nc]
                    hit[idx[on_stream]] = True
                    return on_stream

                walk_downslope(r0, c0, direction_grid[r0, c0], self.dtm,
                               self.grid_shape[0], self.grid_shape[1], max_steps, on_advance,
                               climb_tolerance_m=self.upslope_tolerance_m,
                               direction_grid=direction_grid)
                if hit.any():
                    hit_any = True
                    break
            self.ra_parts.loc[i, "reaches_stream"] = hit_any

        log.info("  %d of %d traced parts reach a stream",
                 int((self.ra_parts["reaches_stream"] == True).sum()), len(to_trace))

        if self.enable_plots:
            self.plot_step("STEP 4: streams", ra_g=self.ra_parts,
                           stream_mask_arr=stream_mask, gt=self.gt, grid_shape=self.grid_shape)
        return self

    # ------------------------------------------------------------------
    # STEP 5 -- assign IK classes and write the output layers
    # ------------------------------------------------------------------
    def classify(self, output_file: Optional[str] = None) -> str:
        """
        Function to assign IK30 / IK100 / IK300 by the precedence cascade and
        write the release-area and runout-strip layers to a GeoPackage.

        Precedence: 
        1. Check for a matching point: any polygon with point -> B, else continue
        2. Check for a forest part without point: no forest, no point -> A, else continue
        3. Check for a stream trace for forest without point -> forest, no point, stream trace -> B

        The runout strip is then linked to the release-area part it grew from, and inherits its IK class.
        Release area classes A and B -> Runout strip class Alpha
        Release area class C -> Runout strip class Beta

        :param output_file:     output path; falls back to the one set on the
                                object when None (default: None)
        :type output_file:      str or None

        :return:                path to the written GeoPackage
        :rtype:                 str

        :raises RuntimeError:   if the stream trace has not run yet
        """
        self._require(self.ra_parts, "traced parts", "classify")
        for col in ("has_point", "in_forest", "reaches_stream"):
            if col not in self.ra_parts.columns:
                raise RuntimeError(
                    f"classify() needs '{col}' -- run the earlier steps."
                )
        out = output_file or self.output_file
        log.info("STEP 5: classification")

        ra = self.ra_parts
        for c in IK_COLS:
            ra[c] = _pandas.NA

                # ------------------------------------------------------------------
        # Assign categories first, then map categories to IK intensities.
        # ------------------------------------------------------------------

        ra["Kat. kurz"] = _pandas.NA
        ra["Kat. lang"] = _pandas.NA

        # 1. Forest + point -> Tobel mit Anrissen <0.5 m
        ra.loc[
            (ra["in_forest"] == True)
            & (ra["has_point"] == True),
            ["Kat. kurz", "Kat. lang"],
        ] = [2, "Tobel mit Anrissen <0.5 m"]

        # 2. Non-forest + point -> Wiesland mit Spuren
        ra.loc[
            (ra["in_forest"] == False)
            & (ra["has_point"] == True),
            ["Kat. kurz", "Kat. lang"],
        ] = [5, "Wiesland mit Spuren"]

        # 3. Non-forest + no point -> Wiesland ohne Spuren
        ra.loc[
            (ra["in_forest"] == False)
            & (ra["has_point"] == False),
            ["Kat. kurz", "Kat. lang"],
        ] = [4, "Wiesland ohne Spuren"]

        # 4. Forest + no point + stream trace -> Tobel ohne Spuren
        ra.loc[
            (ra["in_forest"] == True)
            & (ra["has_point"] == False)
            & (ra["reaches_stream"] == True),
            ["Kat. kurz", "Kat. lang"],
        ] = [1, "Tobel ohne Spuren"]

        # 5. Forest + no point + no stream trace -> Wald
        ra.loc[
            (ra["in_forest"] == True)
            & (ra["has_point"] == False)
            & (ra["reaches_stream"] == False),
            ["Kat. kurz", "Kat. lang"],
        ] = [6, "Wald"]

        # ------------------------------------------------------------------
        # Map categories to IK30 / IK100 / IK300.
        # Category 3 is intentionally not assigned here.
        # ------------------------------------------------------------------

        category_to_ik = {
            1: IK_A,  # Tobel ohne Spuren
            2: IK_B,  # Tobel mit Anrissen <0.5 m
            4: IK_A,  # Wiesland ohne Spuren
            5: IK_B,  # Wiesland mit Spuren
            6: IK_B,  # Wald
        }

        for category, intensities in category_to_ik.items():
            mask = ra["Kat. kurz"] == category
            for col, value in zip(IK_COLS, intensities):
                ra.loc[mask, col] = value

        for c in IK_COLS:
            log.info("  %s: %s", c, ra[c].value_counts().sort_index().to_dict())

        # ------------------------------------------------------------------
        # Validate that every release-area part has been classified.
        # ------------------------------------------------------------------
        if ra["Kat. kurz"].isna().any():
            n_unclassified = int(ra["Kat. kurz"].isna().sum())
            raise RuntimeError(
                f"{n_unclassified} release-area parts could not be assigned a category."
            )

        # ------------------------------------------------------------------
        # Link each runout strip to its release-area part and inherit
        # category + IK classification.
        # ------------------------------------------------------------------
        rs = self.rs_parts

        ra["ra_uid"] = ra["ra_uid"].astype("int64")
        rs["ra_uid"] = rs["ra_uid"].astype("Int64")  # nullable: tolerates unlinked NA

        inherited_cols = ["ra_uid", "Kat. kurz", "Kat. lang"] + IK_COLS

        rs = rs.merge(
            ra[inherited_cols],
            on="ra_uid",
            how="left",
        )

        # For Kat. kurz 1 and 2, override inherited IK values with the runout-strip
        # defaults (IK_Alpha) rather than keeping the release area's classification.
        mask = rs["Kat. kurz"].isin([1, 2])
        rs.loc[mask, IK_COLS] = IK_Alpha

        # ------------------------------------------------------------------
        # Assign layer/category labels.
        # ------------------------------------------------------------------
        ra[self.category_field] = self.release_label
        rs[self.category_field] = self.runout_label

        self.ra_parts, self.rs_parts = ra, rs

        # ------------------------------------------------------------------
        # Calculate the hazard level for each release area or runout strip
        # based on the IK classification.
        # ------------------------------------------------------------------

        # Calculate hazard level for release areas
        map_30  = {0: 0, 1: 3, 2: 6, 3: 9}   # hoch    (30-year)
        map_100 = {0: 0, 1: 2, 2: 5, 3: 8}   # mittel  (100-year)
        map_300 = {0: 0, 1: 1, 2: 4, 3: 7}   # gering  (300-year)

        for polygons in [ra, rs]:
            v30  = polygons["IK30"].fillna(0).astype(int).map(map_30)
            v100 = polygons["IK100"].fillna(0).astype(int).map(map_100)
            v300 = polygons["IK300"].fillna(0).astype(int).map(map_300)

            polygons["hazard_level"] = _numpy.maximum.reduce([v30.values, v100.values, v300.values])

        # ------------------------------------------------------------------
        # Write output GeoPackage.
        # ------------------------------------------------------------------
        if os.path.exists(out):
            os.remove(out)

        ra.to_file(out, layer="release_area", driver="GPKG")
        rs.to_file(out, layer="runout_strip", driver="GPKG")

        log.info("STEP 5: wrote %s", out)

        if self.enable_plots:
            self.plot_step(
                "STEP 5: IK100",
                ra_g=ra,
                rs_g=rs,
                color_by="IK100",
            )

        return out

    # ------------------------------------------------------------------
    # optional QA plot
    # ------------------------------------------------------------------
    def plot_step(
            self,
            title: str,
            ra_g: Optional["_geopandas.GeoDataFrame"] = None,
            rs_g: Optional["_geopandas.GeoDataFrame"] = None,
            color_by: str = "in_forest",
            points_g: Optional["_geopandas.GeoDataFrame"] = None,
            stream_mask_arr: Optional[_numpy.ndarray] = None,
            gt: Optional[Sequence[float]] = None,
            grid_shape: Optional[Tuple[int, int]] = None,
            xlim: Optional[Tuple[float, float]] = None,
            ylim: Optional[Tuple[float, float]] = None,
        ) -> None:
        """
        Function to draw one comparison figure for a step, with fixed colours so
        every step is visually comparable.

        :param title:           figure title
        :type title:            str
        :param ra_g:            release-area layer to draw, or None
        :type ra_g:             geopandas.GeoDataFrame or None
        :param rs_g:            runout-strip layer to draw, or None
        :type rs_g:             geopandas.GeoDataFrame or None
        :param color_by:        column mapped through the fixed cmap
                                (in_forest or an IK column) (default: "in_forest")
        :type color_by:         str
        :param points_g:        point layer to overplot, or None
        :type points_g:         geopandas.GeoDataFrame or None
        :param stream_mask_arr: stream mask to underplot, or None
        :type stream_mask_arr:  numpy.ndarray or None
        :param gt:              geotransform for the stream mask extent, or None
        :type gt:               sequence of float or None
        :param grid_shape:      (rows, cols) of the stream mask, or None
        :type grid_shape:       tuple of (int, int) or None
        :param xlim:            x-axis limits, or None for auto (default: None)
        :type xlim:             tuple of (float, float) or None
        :param ylim:            y-axis limits, or None for auto (default: None)
        :type ylim:             tuple of (float, float) or None

        :return:                None
        :rtype:                 None
        """
        import matplotlib.pyplot as _pyplot

        forest_cmap = {True: "#2e7d32", False: "#c8a25a"}
        ik_cmap = {0: "#d0d0d0", 1: "#ffd24d", 2: "#e8802b", 3: "#c62828"}
        cmap = forest_cmap if color_by == "in_forest" else ik_cmap

        fig, ax = _pyplot.subplots(figsize=(7, 7))
        if stream_mask_arr is not None and gt is not None:
            ax.imshow(_numpy.where(stream_mask_arr, 1, _numpy.nan),
                      extent=(gt[0], gt[0] + grid_shape[1] * gt[1],
                              gt[3] + grid_shape[0] * gt[5], gt[3]),
                      cmap="cool", alpha=0.6, zorder=1)

        for _label, g, alpha, hatch in (("RA", ra_g, 0.85, None), ("RS", rs_g, 0.55, "///")):
            if g is None or not len(g):
                continue
            colors = g[color_by].map(cmap).fillna("#999999") if color_by in g.columns else "#999999"
            g.plot(ax=ax, color=colors, edgecolor="black", linewidth=0.3,
                   alpha=alpha, hatch=hatch, zorder=2)

        if points_g is not None and len(points_g):
            points_g.plot(ax=ax, color="black", markersize=8, zorder=3)

        if xlim:
            ax.set_xlim(*xlim)
        if ylim:
            ax.set_ylim(*ylim)
        ax.set_aspect("equal")
        ax.set_title(title)
        _pyplot.tight_layout()
        _pyplot.show()

    # ------------------------------------------------------------------
    # convenience
    # ------------------------------------------------------------------
    def run_all(self) -> str:
        """
        Function to run the whole classification in order and write the output.

        :return:    path to the written GeoPackage
        :rtype:     str
        """
        self.read_inputs()
        self.split_on_forest()
        self.flag_points()
        self.trace_streams()
        return self.classify()
