"""
geom_utils -- polygon geometry primitives, gap-closing and simplification.

Leaf module of the package: pure shapely, no GDAL, and it imports nothing
else of ours. That is what keeps the dependency graph one-way:

    geom_utils  <-  raster_utils  <-  dtm_utils
    pipeline_utils                     (independent of all three)
    digitise_hangmuren.py              (orchestration; imports all four)

The low-level primitives at the top (make_valid, dissolve_geoms,
split_into_parts, remove_holes, collect_vertices) used to live in
dtm_utils, which meant geom_utils imported *up* into a GDAL module to get
them even though none of them has ever touched a raster. They belong here.

The one non-obvious routine is simplify_flush_to_source: simplifying a
polygon on its own can pull its boundary away from the neighbouring
polygon it was grown from, opening a thin sliver between them. That
function simplifies while guaranteeing the result stays flush against a
given source polygon set (no gap).
"""

import logging

from shapely.geometry import Polygon, MultiPolygon, box
from shapely.ops import unary_union
from scipy.ndimage import distance_transform_edt
from skimage.graph import route_through_array

try:
    from shapely.validation import make_valid as _shapely_make_valid
except ImportError:  # shapely < 2.0
    def _shapely_make_valid(geom):
        return geom.buffer(0)

log = logging.getLogger("downslope_strip.geom")


# ----------------------------------------------------------------------
# Primitives.
# ----------------------------------------------------------------------
def make_valid(geom):
    return geom if geom.is_valid else _shapely_make_valid(geom)


def dissolve_geoms(geoms):
    """Union any mix of Polygon/MultiPolygon shapely geometries."""
    return unary_union(geoms)


def split_into_parts(geom):
    """Split a (Multi)Polygon into a list of Polygon geometries."""
    if geom.is_empty:
        return []
    if geom.geom_type == "MultiPolygon":
        return list(geom.geoms)
    if geom.geom_type == "Polygon":
        return [geom]
    return [geom]


def remove_holes(geom):
    """Drop all interior rings from a Polygon or MultiPolygon."""
    if geom.geom_type == "Polygon":
        return Polygon(geom.exterior)
    elif geom.geom_type == "MultiPolygon":
        return MultiPolygon([Polygon(p.exterior) for p in geom.geoms])
    return geom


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


def count_vertices(geoms):
    """Total vertex count across a list of geometries -- the before/after
    number the simplify steps log."""
    return sum(len(collect_vertices(g)) for g in geoms)


def morphological_open(geom, min_width):
    """Erode by min_width/2 then dilate back: deletes spikes and slivers
    narrower than min_width, leaving the bulk of the shape intact. Rounds
    convex corners by ~min_width/2.

    Shared by remove_spikes() and the spike_min_width branch of
    simplify_polygons(), which each used to inline this buffer pair."""
    if not min_width:
        return geom
    r = min_width / 2.0
    return make_valid(geom.buffer(-r).buffer(r))


def morphological_close(geom, distance):
    """Dilate by distance/2 then erode back: bridges gaps up to `distance`
    wide. Shared by close_gaps() and simplify_flush_to_source()."""
    if not distance:
        return geom
    d = distance / 2.0
    return make_valid(geom.buffer(d).buffer(-d))


# ----------------------------------------------------------------------
# Cleanup families.
# ----------------------------------------------------------------------
def buffer_geoms(geoms, distance):
    """Buffer each geometry outward (or inward, if distance < 0), keep it valid,
    and split any resulting multipart back into single polygons. distance == 0
    is a no-op pass-through. Returns a flat list of polygons."""
    if not geoms or not distance:
        return list(geoms)
    out = []
    for g in geoms:
        buffered = make_valid(g.buffer(distance))
        out.extend(split_into_parts(buffered))
    return out


def remove_spikes(geoms, min_width):
    """Morphological opening of the dissolved set: deletes spikes and sliver
    polygons narrower than min_width while leaving the bulk of each polygon
    intact. Keep min_width near the width of the spikes you actually want gone,
    since it also rounds convex corners by ~min_width/2."""
    if not geoms:
        return []
    return split_into_parts(morphological_open(dissolve_geoms(geoms), min_width))


def simplify_polygons(geoms, tolerance, spike_min_width=0.0):
    """Douglas-Peucker simplify each geometry (preserving topology), keep it
    valid, optionally open it to drop spikes/slivers narrower than
    spike_min_width, and split any resulting multipart into single polygons.
    Returns a flat list of polygons."""
    out = []
    for g in geoms:
        simplified = make_valid(g.simplify(tolerance, preserve_topology=True))
        if spike_min_width > 0:
            simplified = morphological_open(simplified, spike_min_width)
        out.extend(split_into_parts(simplified))
    return out


def close_gaps(geoms, distance):
    """Symmetric buffer-close: union the geometries, buffer out then back
    in by distance/2 to bridge gaps up to `distance` wide, and split the
    result back into single polygons. A general safety net for small
    gaps between polygons in any direction."""
    if not geoms:
        return []
    return split_into_parts(morphological_close(dissolve_geoms(geoms), distance))


def dissolve_polygons(geoms):
    """Union touching/overlapping polygons into merged wholes and split the
    result back into single polygons. Empty-safe. Use this to fold newly
    created pieces (e.g. enclosed-gap fills) into an existing set so they
    come out as one polygon rather than sitting on top as separate features."""
    if not geoms:
        return []
    return split_into_parts(make_valid(dissolve_geoms(geoms)))


# dtm_utils used to export an identical function under this name, so the
# pipeline imported the same operation twice from two modules. Kept as an
# alias so any other script in the repo that imports it keeps working;
# prefer dissolve_polygons in new code.
dissolve_and_split = dissolve_polygons


def simplify_flush_to_source(geoms, source_geoms, simplify_tolerance, gap_close_distance, spike_min_width=0):
    """Simplify `geoms` while keeping them flush against `source_geoms`
    (leaving no gap between the two sets).

    Simplifying `geoms` independently can move a boundary shared with
    `source_geoms` by up to the tolerance, opening a sliver gap. To avoid
    that:

        1. simplify the geometries (cheaper outlines, fewer vertices),
        2. union them with the source areas,
        3. close any residual gap between the two with a symmetric
           buffer (up to gap_close_distance wide), then
        4. subtract the source areas back out.

    Step 4 makes the shared edge coincide exactly with the (unsimplified)
    source boundary, so the two sets stay perfectly adjacent, while the
    *outer* edges of `geoms` keep the benefit of simplification. Returns
    a flat list of polygons.
    """
    if not geoms:
        return []
    simplified = simplify_polygons(geoms, simplify_tolerance)
    if not source_geoms:
        return remove_spikes(simplified, spike_min_width) if spike_min_width > 0 else simplified

    source_union = dissolve_geoms(source_geoms)
    combined = make_valid(dissolve_geoms(simplified + list(source_geoms)))

    if gap_close_distance and gap_close_distance > 0:
        combined = morphological_close(combined, gap_close_distance)

    flush = make_valid(combined.difference(source_union))
    return split_into_parts(flush)


def enclosed_gap_fills(all_geoms, subtract_geoms=None):
    """Return a polygon for every area fully enclosed by the union of all_geoms
    -- i.e. the interior rings (holes) of the dissolved combined layer. These
    are the gaps that would show up as holes if you dissolved everything into
    one layer. If subtract_geoms is given, the fills are clipped so they don't
    overlap it (used to keep the fills clear of the other category). Returns a
    flat list of polygons; each fill is flush with whatever bounds it, so no
    new gap is introduced."""
    if not all_geoms:
        return []
    union = dissolve_geoms(all_geoms)
    parts = union.geoms if union.geom_type == "MultiPolygon" else [union]
    fills = [make_valid(Polygon(ring)) for part in parts for ring in part.interiors]
    fills = [f for f in fills if not f.is_empty]
    if subtract_geoms and fills:
        sub = dissolve_geoms(subtract_geoms)
        fills = [gg for f in fills for gg in split_into_parts(make_valid(f.difference(sub)))]
    return fills


def _sliver_index(geoms):
    """STRtree over geoms returning positional indices, with a linear-scan
    fallback for shapely < 2.0 (whose query returns geometries)."""
    try:
        from shapely.strtree import STRtree
    except ImportError:
        return None
    try:
        tree = STRtree(geoms)
        probe = tree.query(geoms[0])
        if len(probe) and not isinstance(probe[0], (int, np.integer if False else int)):
            return None                      # shapely 1.x: geometries, not indices
        return tree
    except Exception:
        return None


def close_gaps_to_perimeter(geoms, perimeter, distance, only_at_perimeter=True):
    """Close gaps between the polygons and the outer boundary of `perimeter`.

    Same semantics as close_gaps, applied to the void rather than to the
    polygons: any empty area inside `perimeter` that is narrower than
    `distance` is a sliver, and each sliver is merged into the polygon it
    shares the longest edge with. Wide-open areas are untouched, so this
    does not inflate polygons that merely happen to sit near the edge --
    which a plain buffer toward the boundary would.

    The void's thin parts are exactly what a morphological opening deletes,
    so `void - open(void, distance)` is the sliver set.

    Polygon count and order are preserved, so per-feature attributes
    (poly_id) stay aligned with the returned list. With
    only_at_perimeter=True only slivers actually touching the perimeter
    boundary are filled; interior gaps between polygons are close_gaps' job.
    """
    if not geoms or perimeter is None or not distance:
        return list(geoms)

    covered = make_valid(dissolve_geoms(geoms))
    void = make_valid(perimeter.difference(covered))
    if void.is_empty:
        return list(geoms)

    slivers = [s for s in split_into_parts(make_valid(void.difference(morphological_open(void, distance))))
               if not s.is_empty and s.area > 0]

    if only_at_perimeter:
        edge = perimeter.boundary
        slivers = [s for s in slivers if s.intersection(edge).length > 0]
    if not slivers:
        return list(geoms)

    out = list(geoms)
    tree = _sliver_index(list(geoms))

    for sliver in slivers:
        if tree is not None:
            candidates = [int(i) for i in tree.query(sliver)]
        else:
            candidates = range(len(geoms))

        best_i, best_len = None, 0.0
        for i in candidates:
            shared = sliver.intersection(geoms[i])
            if not shared.is_empty and shared.length > best_len:
                best_i, best_len = i, shared.length
        if best_i is not None:
            out[best_i] = make_valid(unary_union([out[best_i], sliver]))

    return out

# ----------------------------------------------------------------------
# Geometrical calculations on polygons
# ----------------------------------------------------------------------

def _exterior_xy(geom):
    """Nx2 array of exterior-ring vertices (closing duplicate removed).
    Works for shapely and OGR polygons."""
    if hasattr(geom, "exterior") and geom.exterior is not None:          # shapely
        xy = np.asarray(geom.exterior.coords, dtype=float)
    elif hasattr(geom, "GetGeometryRef"):                               # OGR
        ring = geom.GetGeometryRef(0)
        xy = np.array([ring.GetPoint_2D(i) for i in range(ring.GetPointCount())], float)
    else:
        raise TypeError(f"cannot extract vertices from {type(geom)}")
    if len(xy) > 1 and np.allclose(xy[0], xy[-1]):
        xy = xy[:-1]
    return xy[:, :2]


def _longest_run(mask):
    """Indices of the longest circular run of True (starting after a False)."""
    n = len(mask)
    if not mask.any():
        return []
    if mask.all():
        return list(range(n))
    start = int(np.argmin(mask))                       # a guaranteed False
    best, cur = [], []
    for k in range(n):
        idx = (start + k) % n
        if mask[idx]:
            cur.append(idx)
        else:
            best, cur = (cur if len(cur) > len(best) else best), []
    return cur if len(cur) > len(best) else best


def _centerline_len_3d(mask, sub, sub_gt, p_top, p_bot, nodata):
    """3-D length of the medial-axis geodesic from p_top to p_bot inside mask."""
    edt = distance_transform_edt(mask)
    cost = (edt.max() - edt) + 1.0                     # cheap = central
    cost[~mask] = 1e6
    rc = np.argwhere(mask)

    def snap(pt):
        c = (pt[0] - sub_gt[0]) / sub_gt[1] - 0.5
        r = (pt[1] - sub_gt[3]) / sub_gt[5] - 0.5
        j = np.argmin((rc[:, 0] - r) ** 2 + (rc[:, 1] - c) ** 2)
        return tuple(rc[j])

    try:
        path, _ = route_through_array(cost, snap(p_top), snap(p_bot),
                                      fully_connected=True, geometric=True)
    except ValueError:
        return None
    path = np.asarray(path)
    px = sub_gt[0] + (path[:, 1] + 0.5) * sub_gt[1]
    py = sub_gt[3] + (path[:, 0] + 0.5) * sub_gt[5]
    pz = sub[path[:, 0], path[:, 1]].astype(float)
    if nodata is not None:
        pz[pz == nodata] = np.nan
    seg = np.sqrt(np.diff(px) ** 2 + np.diff(py) ** 2
                  + np.nan_to_num(np.diff(pz)) ** 2)
    return float(seg.sum())