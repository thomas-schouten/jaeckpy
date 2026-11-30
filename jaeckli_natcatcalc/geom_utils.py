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
import math
from typing import List, Any

import numpy as np
import pandas as _pandas

from shapely.geometry import Point, LineString, GeometryCollection, Polygon, MultiPolygon
from shapely.ops import unary_union, nearest_points, polygonize
from shapely import force_2d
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
    geoms = [g if g.is_valid else make_valid(g) for g in geoms]
    return unary_union(geoms)


def split_into_parts(geoms):
    """Split Polygon/MultiPolygon geometries into individual Polygon geometries."""

    if not isinstance(geoms, (list, tuple)):
        geoms = [geoms]

    parts = []

    for geom in geoms:
        if geom.is_empty:
            continue

        if geom.geom_type == "MultiPolygon":
            parts.extend(geom.geoms)

        elif geom.geom_type == "Polygon":
            parts.append(geom)

        else:
            parts.append(geom)

    return parts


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
    """Return total coordinate vertices for a Polygon/MultiPolygon or list."""

    # Normalize single geometry -> list
    if hasattr(geoms, "geom_type"):
        geoms = [geoms]

    count = 0

    for geom in geoms:
        if geom.is_empty:
            continue

        if geom.geom_type == "Polygon":
            count += len(geom.exterior.coords)
            count += sum(len(ring.coords) for ring in geom.interiors)

        elif geom.geom_type == "MultiPolygon":
            for poly in geom.geoms:
                count += len(poly.exterior.coords)
                count += sum(len(ring.coords) for ring in poly.interiors)

    return count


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


def circular_true_runs(mask):
    """Return connected True runs from a circular boolean array."""

    n = len(mask)

    if n == 0 or not mask.any():
        return []

    if mask.all():
        return [list(range(n))]

    # Start after a False so wrapping runs are not split.
    start = int(np.where(~mask)[0][0])

    runs = []
    current = []

    for k in range(n):
        i = (start + k) % n

        if mask[i]:
            current.append(i)
        elif current:
            runs.append(current)
            current = []

    if current:
        runs.append(current)

    return runs


def _shared_edge(a_geom, b_geom, snap=0.0):
    """1-D interface between two adjacent polygons; snap tolerates tiny gaps."""
    lines = _as_lines(a_geom.boundary.intersection(b_geom.boundary))
    if not lines and snap > 0:
        lines = _as_lines(a_geom.boundary.intersection(b_geom.buffer(snap)))
    return unary_union(lines) if lines else LineString()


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
        if spike_min_width > 0.0:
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
    return split_into_parts(morphological_close(make_valid(dissolve_geoms(geoms)), distance))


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


def smooth_polygons(geoms, offset=0.25, max_angle=math.pi, iterations=1):
    """Round off hard corners with Chaikin corner-cutting — the same algorithm
    QGIS's native:smoothgeometry runs internally — driven by the module-level
    SMOOTH_* settings. There is no Shapely/OGR built-in for this, so it's done
    by hand here. When SMOOTH is off (or there's nothing to smooth) the
    geometries pass straight through untouched, so callers can invoke this
    unconditionally. Empty-safe. Run this last, after dissolving, so you smooth
    the merged wholes rather than the individual pieces before they're folded
    together."""
    if not buffer_geoms:
        return geoms
    offset = offset
    max_angle = math.radians(max_angle)
    return [_smooth_polygon(g, offset, max_angle, iterations) for g in geoms]


def _smooth_polygon(poly, offset, max_angle_rad, iterations):
    def smooth_ring(ring):
        coords = list(ring.coords)[:-1]
        for _ in range(iterations):
            coords = _chaikin_ring(coords, offset, max_angle_rad)
        return coords
    shell = smooth_ring(poly.exterior)
    holes = [smooth_ring(r) for r in poly.interiors]
    result = Polygon(shell, holes)
    if not result.is_valid:            # Chaikin on slivers can self-intersect
        result = make_valid(result)
    return result


def _chaikin_ring(coords, offset, max_angle):
    """One Chaikin pass over a closed ring of (x, y) tuples (no closing point).
    Each vertex is replaced by two cut points, at `offset` and `1 - offset`
    along its edges — offset=0.25 is the classic Chaikin. Vertices whose corner
    is sharper than max_angle (measured as deviation from straight, 0..pi) are
    kept intact rather than cut, so sharp spikes survive; max_angle = pi (180°)
    cuts everything, matching QGIS's default."""
    n = len(coords)
    out = []
    for i in range(n):
        p0 = coords[i - 1]              # previous (wraps)
        p1 = coords[i]                  # current node
        p2 = coords[(i + 1) % n]        # next (wraps)
        if _deviation(p0, p1, p2) > max_angle:
            out.append(p1)             # too sharp -> leave the corner alone
            continue
        out.append((p1[0] + offset * (p0[0] - p1[0]),
                    p1[1] + offset * (p0[1] - p1[1])))
        out.append((p1[0] + offset * (p2[0] - p1[0]),
                    p1[1] + offset * (p2[1] - p1[1])))
    return out


def _deviation(p0, p1, p2):
    """Deviation from a straight line at p1, in [0, pi]. 0 = colinear pass-
    through, pi = full reversal (spike)."""
    ax, ay = p0[0] - p1[0], p0[1] - p1[1]
    bx, by = p2[0] - p1[0], p2[1] - p1[1]
    la, lb = math.hypot(ax, ay), math.hypot(bx, by)
    if la == 0 or lb == 0:
        return 0.0
    cosang = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
    return math.pi - math.acos(cosang)


def simplify_flush_to_source(
        geoms,
        source_geoms,
        simplify_tolerance,
        gap_close_distance,
        spike_min_width=0,
        offset=0.25,
        max_angle=math.pi,
        iterations=1,
        SMOOTH=False
        ):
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
    if SMOOTH:
        smoothed = smooth_polygons(simplified, offset=offset, max_angle=max_angle, iterations=iterations)
    else:
        smoothed = simplified

    source_union = dissolve_geoms(source_geoms)
    combined = make_valid(dissolve_geoms(smoothed + list(source_geoms)))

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
    parts = split_into_parts(union)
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
        if len(probe) and not hasattr(probe[0], "__index__"):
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
# Cutting and assigning runout strips to release parts.
# ----------------------------------------------------------------------

def _as_lines(geom):
    if geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if geom.geom_type in ("MultiLineString", "GeometryCollection"):
        return [g for g in geom.geoms
                if g.geom_type == "LineString" and not g.is_empty]
    return []


def _shared_edge(a_geom, b_geom, snap=0.0):
    """1-D interface between two adjacent polygons; snap tolerates tiny gaps."""
    lines = _as_lines(a_geom.boundary.intersection(b_geom.boundary))
    if not lines and snap > 0:
        lines = _as_lines(a_geom.boundary.intersection(b_geom.buffer(snap)))
    return unary_union(lines) if lines else LineString()


def split_runout_on_release_split(
    runout_geom,
    parts,                       # GeoDataFrame: release parts of THIS parent
    uid_col: str = "ra_uid",
    forest_col: str = "in_forest",
    min_piece_area_m2: float = 1.0,
):
    """
    Split one runout strip so every piece belongs to exactly one release part.

    Cuts start at the vertex where two adjacent release parts meet on the
    runout's upper edge (the A/B1/B2 triple point) and run along the SHORTEST
    line across the strip to its free (non-shared) boundary.

    Returns list of (geom, ra_uid, in_forest, was_split).
    """
    runout_geom = force_2d(make_valid(runout_geom))

    # Which release parts does this runout actually touch (share an edge with)?
    touched = []
    for _, prow in parts.iterrows():
        pgeom = force_2d(prow.geometry)
        edge = _shared_edge(runout_geom, pgeom, snap=1e-6)
        if not edge.is_empty and edge.length > 1e-6:
            touched.append((prow[uid_col], prow[forest_col], pgeom, edge))

    if len(touched) <= 1:
        if touched:
            uid, inf, _, _ = touched[0]
            return [(runout_geom, uid, inf, False)]
        return [(runout_geom, _pandas.NA, _pandas.NA, False)]  # unlinked

    # Split points = where two touched parts meet ON the runout's edge.
    split_pts = []
    for i in range(len(touched)):
        for j in range(i + 1, len(touched)):
            meet = touched[i][3].intersection(touched[j][3], snap=1e-6)
            for g in getattr(meet, "geoms", [meet]):
                if g.geom_type == "Point" and not g.is_empty:
                    split_pts.append(g)

    if not split_pts:
        # touch both but no common vertex -> give it to the longest contact
        uid, inf, _, _ = max(touched, key=lambda t: t[3].length)
        return [(runout_geom, uid, inf, False)]

    # Shortest chord from each split point to the free boundary.
    shared_all = unary_union([t[3] for t in touched])
    free_boundary = runout_geom.boundary.difference(shared_all.buffer(1e-6))

    cuts = []
    for p in split_pts:
        if free_boundary.is_empty:
            continue
        q = nearest_points(p, free_boundary)[1]
        chord = LineString([p, q])
        if chord.length > 1e-6:
            cuts.append(chord)

    if not cuts:
        uid, inf, _, _ = max(touched, key=lambda t: t[3].length)
        return [(runout_geom, uid, inf, False)]

    # polygonize(boundary + chords) is robust to multiple cuts.
    net = unary_union([runout_geom.boundary] + cuts)
    pieces = [g for g in polygonize(net) if g.area >= min_piece_area_m2]
    if not pieces:
        pieces = [runout_geom]

    # Assign each piece to the release part it shares the longest edge with.
    out = []
    is_split = len(pieces) > 1
    for piece in pieces:
        best_uid, best_inf, best_len = _pandas.NA, _pandas.NA, -1.0
        for uid, inf, pgeom, _ in touched:
            L = _shared_edge(piece, pgeom).length
            if L > best_len:
                best_uid, best_inf, best_len = uid, inf, L
        out.append((piece, best_uid, best_inf, is_split))
    return out