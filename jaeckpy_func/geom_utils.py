"""
geom_utils -- gap-closing and simplification of polygon geometries.

These are the two cleanup families the pipeline reuses in several
places (the steep-area pass, and now the runout-strip pass). They build
on the low-level geometry primitives in dtm_utils.

The one non-obvious routine here is simplify_flush_to_source: simplifying
a polygon on its own can pull its boundary away from the neighbouring
polygon it was grown from, opening a thin sliver between them. That
function simplifies while guaranteeing the result stays flush against a
given source polygon set (no gap).
"""

import logging
from shapely.geometry import Polygon

from dtm_utils import make_valid, split_into_parts, dissolve_geoms

log = logging.getLogger("downslope_strip")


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
    """Morphological opening: erode by min_width/2 then dilate back, deleting
    spikes and sliver polygons narrower than min_width while leaving the bulk
    of each polygon intact. Rounds convex corners by ~min_width/2, so keep
    min_width near the width of the spikes you actually want gone."""
    if not geoms:
        return []
    r = min_width / 2.0
    opened = make_valid(dissolve_geoms(geoms).buffer(-r).buffer(r))
    return split_into_parts(opened)


def simplify_polygons(geoms, tolerance, spike_min_width=0.0):
    """Douglas-Peucker simplify each geometry (preserving topology), keep it
    valid, optionally open it to drop spikes/slivers narrower than
    spike_min_width, and split any resulting multipart into single polygons.
    Returns a flat list of polygons."""
    out = []
    r = spike_min_width / 2.0
    for g in geoms:
        simplified = make_valid(g.simplify(tolerance, preserve_topology=True))
        if spike_min_width > 0:
            simplified = make_valid(simplified.buffer(-r).buffer(r))  # morphological opening
        out.extend(split_into_parts(simplified))
    return out


def close_gaps(geoms, distance):
    """Symmetric buffer-close: union the geometries, buffer out then back
    in by distance/2 to bridge gaps up to `distance` wide, and split the
    result back into single polygons. A general safety net for small
    gaps between polygons in any direction."""
    if not geoms:
        return []
    union = dissolve_geoms(geoms)
    d = distance / 2.0
    closed = make_valid(union.buffer(d).buffer(-d))
    return split_into_parts(closed)


def dissolve_polygons(geoms):
    """Union touching/overlapping polygons into merged wholes and split the
    result back into single polygons. Empty-safe. Use this to fold newly
    created pieces (e.g. enclosed-gap fills) into an existing set so they
    come out as one polygon rather than sitting on top as separate features."""
    if not geoms:
        return []
    return split_into_parts(make_valid(dissolve_geoms(geoms)))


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
        d = gap_close_distance / 2.0
        combined = make_valid(combined.buffer(d).buffer(-d))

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