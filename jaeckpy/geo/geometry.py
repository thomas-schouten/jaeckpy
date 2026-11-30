"""
Polygon geometry primitives, gap-closing and simplification (pure shapely, no GDAL).

This is the leaf module of ``jaeckpy.geo``: it imports nothing else of ours, which
keeps the dependency graph one-way::

    geometry  <-  raster  <-  terrain
    pipeline                            (independent of all three)
    scripts/hangmuren/*.py              (orchestration; imports all four)

The one non-obvious routine is simplify_flush_to_source: simplifying a
polygon on its own can pull its boundary away from the neighbouring
polygon it was grown from, opening a thin sliver between them. That
function simplifies while guaranteeing the result stays flush against a
given source polygon set (no gap).
"""

# Standard libraries
import logging
from typing import Any, List, Optional, Sequence, Tuple

# Third-party libraries
from shapely.geometry import Polygon, MultiPolygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

try:
    from shapely.validation import make_valid as _shapely_make_valid
except ImportError:  # shapely < 2.0
    def _shapely_make_valid(geom):
        return geom.buffer(0)

log = logging.getLogger("downslope_strip.geom")

# Type aliases
Geom = BaseGeometry


# ----------------------------------------------------------------------
# Primitives.
# ----------------------------------------------------------------------
def make_valid(geom: Geom) -> Geom:
    """
    Function to repair an invalid geometry (``shapely.make_valid``, or ``buffer(0)`` on shapely < 2).

    :param geom:        geometry
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            the geometry itself if valid, else a repaired copy
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    return geom if geom.is_valid else _shapely_make_valid(geom)


def dissolve_geoms(geoms: Sequence[Geom]) -> Geom:
    """
    Function to union any mix of Polygon/MultiPolygon geometries.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry

    :return:            union
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    return unary_union(geoms)


def split_into_parts(geom: Geom) -> List[Geom]:
    """
    Function to split a (Multi)Polygon into single parts.

    :param geom:        geometry
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            parts; empty for an empty geometry, [geom] for anything that is not a MultiPolygon
    :rtype:             list of shapely.geometry.Polygon
    """
    if geom.is_empty:
        return []
    if geom.geom_type == "MultiPolygon":
        return list(geom.geoms)
    if geom.geom_type == "Polygon":
        return [geom]
    return [geom]


def remove_holes(geom: Geom) -> Geom:
    """
    Function to drop all interior rings from a Polygon or MultiPolygon.

    :param geom:        geometry
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            geometry without holes (other geometry types unchanged)
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    if geom.geom_type == "Polygon":
        return Polygon(geom.exterior)
    elif geom.geom_type == "MultiPolygon":
        return MultiPolygon([Polygon(p.exterior) for p in geom.geoms])
    return geom


def collect_vertices(geom: Geom) -> List[Tuple[float, ...]]:
    """
    Function to collect all vertex coordinates of a Polygon/MultiPolygon (exterior and interior rings).

    :param geom:        geometry
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            vertex coordinates
    :rtype:             list of tuple
    """
    coords = []
    if geom.geom_type == "Polygon":
        coords.extend(geom.exterior.coords)
        for interior in geom.interiors:
            coords.extend(interior.coords)
    elif geom.geom_type == "MultiPolygon":
        for part in geom.geoms:
            coords.extend(collect_vertices(part))
    return coords


def count_vertices(geoms: Sequence[Geom]) -> int:
    """
    Function to count the vertices of a list of geometries (the before/after number the
    simplification steps log).

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry

    :return:            total number of vertices
    :rtype:             int
    """
    return sum(len(collect_vertices(g)) for g in geoms)


def morphological_open(
        geom: Geom,
        min_width: float,
    ) -> Geom:
    """
    Function to erode by min_width/2 and dilate back: deletes spikes and slivers narrower than
    `min_width`, leaving the bulk of the shape intact. Rounds convex corners by ~min_width/2.

    :param geom:        geometry
    :type geom:         shapely.geometry.base.BaseGeometry
    :param min_width:   width in m below which parts are removed; 0 or None is a no-op
    :type min_width:    float

    :return:            opened geometry
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    if not min_width:
        return geom
    r = min_width / 2.0
    return make_valid(geom.buffer(-r).buffer(r))


def morphological_close(
        geom: Geom,
        distance: float,
    ) -> Geom:
    """
    Function to dilate by distance/2 and erode back: bridges gaps up to `distance` wide.

    :param geom:        geometry
    :type geom:         shapely.geometry.base.BaseGeometry
    :param distance:    maximum gap width in m; 0 or None is a no-op
    :type distance:     float

    :return:            closed geometry
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    if not distance:
        return geom
    d = distance / 2.0
    return make_valid(geom.buffer(d).buffer(-d))


# ----------------------------------------------------------------------
# Cleanup families.
# ----------------------------------------------------------------------
def buffer_geoms(
        geoms: Sequence[Geom],
        distance: float,
    ) -> List[Geom]:
    """
    Function to buffer each geometry outward (or inward if distance < 0), keep it valid and
    split multiparts into single polygons. distance == 0 is a pass-through.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param distance:    buffer distance in m
    :type distance:     float

    :return:            flat list of polygons
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms or not distance:
        return list(geoms)
    out = []
    for g in geoms:
        buffered = make_valid(g.buffer(distance))
        out.extend(split_into_parts(buffered))
    return out


def remove_spikes(
        geoms: Sequence[Geom],
        min_width: float,
    ) -> List[Geom]:
    """
    Function to apply a morphological opening to the dissolved set: deletes spikes and sliver
    polygons narrower than `min_width` while leaving the bulk of each polygon intact. Keep
    `min_width` near the width of the spikes you want gone, since it also rounds convex
    corners by ~min_width/2.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param min_width:   width in m below which parts are removed
    :type min_width:    float

    :return:            flat list of polygons
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms:
        return []
    return split_into_parts(morphological_open(dissolve_geoms(geoms), min_width))


def simplify_polygons(
        geoms: Sequence[Geom],
        tolerance: float,
        spike_min_width: float = 0.0,
    ) -> List[Geom]:
    """
    Function to Douglas-Peucker simplify each geometry (preserving topology), keep it valid,
    optionally open it to drop spikes/slivers narrower than `spike_min_width`, and split
    multiparts into single polygons.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param tolerance:       simplification tolerance in m
    :type tolerance:        float
    :param spike_min_width: width in m below which spikes are removed; 0 to skip (default: 0.0)
    :type spike_min_width:  float

    :return:                flat list of polygons
    :rtype:                 list of shapely.geometry.Polygon
    """
    out = []
    for g in geoms:
        simplified = make_valid(g.simplify(tolerance, preserve_topology=True))
        if spike_min_width > 0:
            simplified = morphological_open(simplified, spike_min_width)
        out.extend(split_into_parts(simplified))
    return out


def close_gaps(
        geoms: Sequence[Geom],
        distance: float,
    ) -> List[Geom]:
    """
    Function to close small gaps between polygons: union, buffer out and back in by distance/2
    (bridging gaps up to `distance` wide), and split into single polygons. A general safety net
    for small gaps in any direction.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param distance:    maximum gap width in m
    :type distance:     float

    :return:            flat list of polygons
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms:
        return []
    return split_into_parts(morphological_close(dissolve_geoms(geoms), distance))


def dissolve_polygons(geoms: Sequence[Geom]) -> List[Geom]:
    """
    Function to union touching/overlapping polygons into merged wholes and split the result into
    single polygons. Use it to fold new pieces (e.g. enclosed-gap fills) into an existing set so
    they come out as one polygon instead of separate features on top. Empty-safe.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry

    :return:            flat list of polygons
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms:
        return []
    return split_into_parts(make_valid(dissolve_geoms(geoms)))


# dtm_utils used to export an identical function under this name, so the
# pipeline imported the same operation twice from two modules. Kept as an
# alias so any other script in the repo that imports it keeps working;
# prefer dissolve_polygons in new code.
dissolve_and_split = dissolve_polygons


def simplify_flush_to_source(
        geoms: Sequence[Geom],
        source_geoms: Sequence[Geom],
        simplify_tolerance: float,
        gap_close_distance: float,
        spike_min_width: float = 0,
    ) -> List[Geom]:
    """
    Function to simplify `geoms` while keeping them flush against `source_geoms` (no gap
    between the two sets).

    Simplifying `geoms` on their own can move a boundary shared with `source_geoms` by up to
    the tolerance and open a sliver gap. To avoid that:

    1.  simplify the geometries (cheaper outlines, fewer vertices),
    2.  union them with the source areas,
    3.  close any residual gap between the two with a symmetric buffer (up to
        `gap_close_distance` wide),
    4.  subtract the source areas back out.

    Step 4 makes the shared edge coincide exactly with the (unsimplified) source boundary,
    while the outer edges of `geoms` keep the benefit of simplification.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param source_geoms:        geometries the result must stay flush with
    :type source_geoms:         list of shapely.geometry.base.BaseGeometry
    :param simplify_tolerance:  simplification tolerance in m
    :type simplify_tolerance:   float
    :param gap_close_distance:  maximum gap width to close in m; 0 to skip
    :type gap_close_distance:   float
    :param spike_min_width:     width in m below which spikes are removed when there are no
                                source geometries; 0 to skip (default: 0)
    :type spike_min_width:      float

    :return:                    flat list of polygons
    :rtype:                     list of shapely.geometry.Polygon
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


def enclosed_gap_fills(
        all_geoms: Sequence[Geom],
        subtract_geoms: Optional[Sequence[Geom]] = None,
    ) -> List[Geom]:
    """
    Function to return a polygon for every area fully enclosed by the union of `all_geoms`,
    i.e. the holes that would appear if everything were dissolved into one layer. Each fill
    is flush with whatever bounds it, so no new gap is introduced.

    :param all_geoms:       geometries
    :type all_geoms:        list of shapely.geometry.base.BaseGeometry
    :param subtract_geoms:  geometries the fills must not overlap, e.g. the other category
                            (default: None)
    :type subtract_geoms:   list of shapely.geometry.base.BaseGeometry

    :return:                flat list of fill polygons
    :rtype:                 list of shapely.geometry.Polygon
    """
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


def _sliver_index(geoms: Sequence[Geom]) -> Optional[Any]:
    """
    Function to build an STRtree over `geoms` that returns positional indices; None for
    shapely < 2.0 (whose query returns geometries), in which case callers scan linearly.
    """
    try:
        from shapely.strtree import STRtree
    except ImportError:
        return None
    try:
        tree = STRtree(geoms)
        probe = tree.query(geoms[0])
        if len(probe) and not isinstance(probe[0], int):
            return None                      # shapely 1.x: geometries, not indices
        return tree
    except Exception:
        return None


def close_gaps_to_perimeter(
        geoms: Sequence[Geom],
        perimeter: Optional[Geom],
        distance: float,
        only_at_perimeter: bool = True,
    ) -> List[Geom]:
    """
    Function to close gaps between the polygons and the outer boundary of `perimeter`.

    Same semantics as :func:`close_gaps`, applied to the void instead of the polygons: any
    empty area inside `perimeter` narrower than `distance` is a sliver, and each sliver is
    merged into the polygon it shares the longest edge with. Wide open areas are untouched,
    so polygons that merely sit near the edge are not inflated (which a plain buffer towards
    the boundary would do). The thin parts of the void are exactly what a morphological
    opening deletes, so ``void - open(void, distance)`` is the sliver set.

    Polygon count and order are preserved, so per-feature attributes (poly_id) stay aligned
    with the returned list.

    :param geoms:       geometries
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param perimeter:           outer boundary polygon; None returns `geoms` unchanged
    :type perimeter:            shapely.geometry.Polygon
    :param distance:            maximum sliver width in m
    :type distance:             float
    :param only_at_perimeter:   only fill slivers that touch the perimeter boundary; interior
                                gaps between polygons are left to :func:`close_gaps` (default: True)
    :type only_at_perimeter:    bool

    :return:                    polygons in the input order, with slivers merged in
    :rtype:                     list of shapely.geometry.Polygon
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
