"""
natcatcalc.py -- domain calculations for the downslope-hazard pipeline that
don't belong in the generic util modules.

Currently this is the landslide release-area geometry: the surface WIDTH along
the crown (decollement) and the surface LENGTH down the slope (crown -> toe).
Both are measured as 3-D path lengths, so slope is already folded in and the
paths follow curves (a bent channel, a crown that curves downhill).

Depends on two helpers that already live in raster_utils and are also used by
polygon_zonal_values: polygon_pixel_window and rasterize_polygon_mask. If those
are module-private in your raster_utils, expose them (drop the leading
underscore) or re-import them here under whatever name they carry.
"""

from typing import Any, List, Optional, Sequence, Tuple

import numpy as np
from scipy.ndimage import gaussian_filter
from scipy.ndimage import distance_transform_edt
from skimage.graph import route_through_array
from shapely.ops import unary_union

from raster_utils import polygon_pixel_window, rasterize_polygon_mask
from geom_utils import circular_true_runs, split_into_parts

# ---------------------------------------------------------------------------
# geometry helpers (pure)
# ---------------------------------------------------------------------------
def exterior_xy(
        geom: Any,
    ) -> np.ndarray:
    """
    Function to extract the exterior-ring vertices of a single-part polygon as
    an Nx2 array, with the closing duplicate vertex removed.

    Works for both shapely and OGR polygon geometries. MultiPolygons are not
    handled: explode them upstream before calling.

    :param geom:    single-part polygon whose exterior ring is extracted
    :type geom:     shapely.geometry.Polygon or osgeo.ogr.Geometry

    :return:        exterior-ring vertices, shape (N, 2), closing point dropped
    :rtype:         numpy.ndarray

    :raises TypeError:  if the vertices cannot be extracted from `geom`
    """
    # Extract the raw ring coordinates, branching on geometry backend
    if hasattr(geom, "exterior") and geom.exterior is not None:          # shapely
        xy = np.asarray(geom.exterior.coords, dtype=float)
    elif hasattr(geom, "GetGeometryRef"):                                # OGR
        ring = geom.GetGeometryRef(0)
        xy = np.array([ring.GetPoint_2D(i) for i in range(ring.GetPointCount())], float)
    else:
        raise TypeError(f"cannot extract vertices from {type(geom)}")

    # Drop the closing duplicate vertex if present
    if len(xy) > 1 and np.allclose(xy[0], xy[-1]):
        xy = xy[:-1]

    return xy[:, :2]


def polygon_rings(geom):
    """Return all rings of a Shapely Polygon, including holes."""
    if geom.is_empty:
        return []

    if geom.geom_type == "Polygon":
        return [geom.exterior, *geom.interiors]

    if geom.geom_type == "MultiPolygon":
        rings = []
        for poly in geom.geoms:
            rings.extend([poly.exterior, *poly.interiors])
        return rings

    return []


def resample_closed(
        xy: np.ndarray,
        step: float,
    ) -> np.ndarray:
    """
    Function to resample a closed ring to a uniform arc-length spacing.

    The ring is treated as closed (the first vertex follows the last); the
    returned array carries no closing duplicate vertex.

    :param xy:      ring vertices, shape (N, 2), without a closing duplicate
    :type xy:       numpy.ndarray
    :param step:    target spacing between resampled vertices (map units)
    :type step:     float

    :return:        resampled ring vertices, shape (M, 2)
    :rtype:         numpy.ndarray
    """
    # Close the loop and accumulate arc length along it
    loop = np.vstack([xy, xy[0]])
    d = np.r_[0.0, np.cumsum(np.hypot(*np.diff(loop, axis=0).T))]

    # Degenerate ring (zero perimeter): nothing to resample
    if d[-1] == 0:
        return xy

    # Sample at uniform arc-length stations and interpolate x and y
    n = max(12, int(np.ceil(d[-1] / step)))
    s = np.linspace(0, d[-1], n, endpoint=False)
    return np.c_[np.interp(s, d, loop[:, 0]), np.interp(s, d, loop[:, 1])]


def longest_run(
        mask: np.ndarray,
    ) -> List[int]:
    """
    Function to find the longest circular run of True values in a boolean array.

    The array is treated as circular (the last element is adjacent to the
    first). The search starts just after a guaranteed False so a run that wraps
    the array boundary is measured correctly.

    :param mask:    boolean array to scan
    :type mask:     numpy.ndarray

    :return:        indices of the longest connected run of True values
    :rtype:         list of int
    """
    n = len(mask)

    # Trivial cases: no True, or all True
    if not mask.any():
        return []
    if mask.all():
        return list(range(n))

    # Start after a guaranteed False so a wrapping run isn't split
    start = int(np.argmin(mask))
    best: List[int] = []
    cur: List[int] = []
    for k in range(n):
        idx = (start + k) % n
        if mask[idx]:
            cur.append(idx)
        else:
            best, cur = (cur if len(cur) > len(best) else best), []

    return cur if len(cur) > len(best) else best


# ---------------------------------------------------------------------------
# raster sampling / cost-path helpers
# ---------------------------------------------------------------------------
def bilinear_sample(
        field: np.ndarray,
        sub_gt: Sequence[float],
        xy: np.ndarray,
    ) -> np.ndarray:
    """
    Function to bilinearly sample a 2-D raster at a set of world coordinates.

    Coordinates are mapped to fractional pixel positions via the (sub-window)
    geotransform. Samples whose four neighbours are all NaN return NaN.

    :param field:   2-D array to sample from
    :type field:    numpy.ndarray
    :param sub_gt:  GDAL-style geotransform of `field` (6 coefficients)
    :type sub_gt:   sequence of float
    :param xy:      world coordinates to sample, shape (N, 2)
    :type xy:       numpy.ndarray

    :return:        sampled values, shape (N,), NaN where undefined
    :rtype:         numpy.ndarray
    """
    H, W = field.shape

    # World -> fractional (col, row), shifted to cell-centre convention
    c = (xy[:, 0] - sub_gt[0]) / sub_gt[1] - 0.5
    r = (xy[:, 1] - sub_gt[3]) / sub_gt[5] - 0.5
    c0, r0 = np.floor(c).astype(int), np.floor(r).astype(int)

    out = np.full(len(xy), np.nan)
    for i, (ci, ri, fc, fr) in enumerate(zip(c0, r0, c - c0, r - r0)):
        # Clamp the 2x2 neighbourhood to the array bounds
        cc = np.clip([ci, ci + 1], 0, W - 1)
        rr = np.clip([ri, ri + 1], 0, H - 1)
        v = np.array([field[rr[0], cc[0]], field[rr[0], cc[1]],
                          field[rr[1], cc[0]], field[rr[1], cc[1]]], float)

        # Bilinear weights, renormalised over the non-NaN neighbours
        w = np.array([(1 - fc) * (1 - fr), fc * (1 - fr),
                          (1 - fc) * fr,       fc * fr])
        m = ~np.isnan(v)
        if m.any():
            out[i] = (v[m] * w[m]).sum() / w[m].sum()

    return out


def centerline_length_3d(
        mask: np.ndarray,
        sub: np.ndarray,
        sub_gt: Sequence[float],
        p_top: np.ndarray,
        p_bot: np.ndarray,
        nodata: Optional[float],
    ) -> Optional[float]:
    """
    Function to measure the 3-D length of the medial-axis geodesic between two
    points inside a polygon mask.

    A least-cost path is routed through the mask on a cost surface that is cheap
    along the medial axis (the distance transform), so the path hugs the centre
    rather than cutting corners. Its length is then accumulated in 3-D using the
    sampled elevations, so slope is included.

    :param mask:    boolean interior mask of the polygon
    :type mask:     numpy.ndarray
    :param sub:     elevation window aligned with `mask`
    :type sub:      numpy.ndarray
    :param sub_gt:  GDAL-style geotransform of the window (6 coefficients)
    :type sub_gt:   sequence of float
    :param p_top:   world coordinate of the start point (crown side)
    :type p_top:    numpy.ndarray
    :param p_bot:   world coordinate of the end point (toe side)
    :type p_bot:    numpy.ndarray
    :param nodata:  elevation nodata value to mask out, or None
    :type nodata:   float or None

    :return:        3-D geodesic length (map units), or None if no path exists
    :rtype:         float or None
    """
    # Build a cost surface that is cheap along the medial axis
    edt = distance_transform_edt(mask)
    cost = (edt.max() - edt) + 1.0
    cost[~mask] = 1e6
    rc = np.argwhere(mask)

    def _snap(pt: np.ndarray) -> Tuple[int, int]:
        # Snap a world point to the nearest in-mask pixel (row, col)
        c = (pt[0] - sub_gt[0]) / sub_gt[1] - 0.5
        r = (pt[1] - sub_gt[3]) / sub_gt[5] - 0.5
        j = np.argmin((rc[:, 0] - r) ** 2 + (rc[:, 1] - c) ** 2)
        return tuple(rc[j])

    # Route the least-cost path between the snapped endpoints
    try:
        path, _ = route_through_array(cost, _snap(p_top), _snap(p_bot),
                                       fully_connected=True, geometric=True)
    except ValueError:
        return None

    # Convert the pixel path back to world coordinates + elevation
    path = np.asarray(path)
    px = sub_gt[0] + (path[:, 1] + 0.5) * sub_gt[1]
    py = sub_gt[3] + (path[:, 0] + 0.5) * sub_gt[5]
    pz = sub[path[:, 0], path[:, 1]].astype(float)
    if nodata is not None:
        pz[pz == nodata] = np.nan

    # Sum the 3-D step lengths (NaN elevation steps contribute planimetric only)
    seg = np.sqrt(np.diff(px) ** 2 + np.diff(py) ** 2
                      + np.nan_to_num(np.diff(pz)) ** 2)
    return float(seg.sum())


def lowest_boundary_points(
        geom,
        dtm_band,
        dtm_nodata,
        ctx,
        boundary_step=None,
        elevation_tolerance_m=1.0,
    ):
    """
    Return world-coordinate points along the lowest boundary section of
    a Polygon/MultiPolygon, including interior rings.
    """
    win = polygon_pixel_window(
        geom,
        ctx.x_size,
        ctx.y_size,
        ctx.geotransform,
    )

    if win is None:
        return None

    col_min, row_min, w, h, sub_gt = win

    sub = dtm_band.ReadAsArray(
        col_min, row_min, w, h
    ).astype(np.float32)

    if dtm_nodata is not None:
        sub = np.where(sub == dtm_nodata, np.nan, sub)

    # Smooth DEM exactly as calc_landslide_geom() does
    zf = sub.copy()

    if np.all(np.isnan(zf)):
        return None

    zf[np.isnan(zf)] = np.nanmean(zf)
    zf = gaussian_filter(zf, sigma=1.0)

    gy, gx = np.gradient(
        zf,
        sub_gt[5],
        sub_gt[1],
    )

    cell = abs(sub_gt[1])
    step = boundary_step or cell

    points = []

    for ring in polygon_rings(geom):

        # exterior_xy already understands Shapely rings only through a
        # polygon, so extract the ring coordinates directly here.
        xy = np.asarray(ring.coords, dtype=float)

        if len(xy) > 1 and np.allclose(xy[0], xy[-1]):
            xy = xy[:-1]

        B = resample_closed(xy[:, :2], step)

        z = bilinear_sample(sub, sub_gt, B)
        ux = bilinear_sample(gx, sub_gt, B)
        uy = bilinear_sample(gy, sub_gt, B)

        ok = ~(
            np.isnan(z)
            | np.isnan(ux)
            | np.isnan(uy)
        )

        if np.any(ok):
            points.append(
                np.c_[
                    B[ok],
                    z[ok],
                    ux[ok],
                    uy[ok],
                ]
            )

    if not points:
        return None

    points = np.vstack(points)

    z = points[:, 2]
    zmin = np.nanmin(z)

    # Keep the whole low edge, rather than a single lowest pixel.
    low = z <= zmin + elevation_tolerance_m

    return points[low]


def find_downslope_boundary(
        geom,
        dtm_band,
        dtm_nodata,
        ctx,
        boundary_step=None,
        downslope_angle_deg=45.0,
    ):
    """
    Return LineStrings representing the downslope-facing portions of all
    exterior and interior rings of a Polygon/MultiPolygon.
    """
    from shapely.geometry import LineString

    if geom.is_empty:
        return []

    if geom.geom_type == "Polygon":
        polygons = [geom]
    elif geom.geom_type == "MultiPolygon":
        polygons = list(geom.geoms)
    else:
        return []

    parts = []

    threshold = np.cos(
        np.deg2rad(downslope_angle_deg)
    )

    for poly in polygons:
        win = polygon_pixel_window(
            poly,
            ctx.x_size,
            ctx.y_size,
            ctx.geotransform,
        )

        if win is None:
            continue

        col_min, row_min, w, h, sub_gt = win

        z = dtm_band.ReadAsArray(
            col_min,
            row_min,
            w,
            h,
        ).astype(np.float32)

        if dtm_nodata is not None:
            z = np.where(
                z == dtm_nodata,
                np.nan,
                z,
            )

        if np.all(np.isnan(z)):
            continue

        zf = z.copy()
        zf[np.isnan(zf)] = np.nanmean(zf)
        zf = gaussian_filter(zf, sigma=1.0)

        gy, gx = np.gradient(
            zf,
            sub_gt[5],
            sub_gt[1],
        )

        step = boundary_step or abs(sub_gt[1])

        for ring in [poly.exterior, *poly.interiors]:

            xy = np.asarray(
                ring.coords,
                dtype=float,
            )

            if len(xy) < 3:
                continue

            if np.allclose(xy[0], xy[-1]):
                xy = xy[:-1]

            B = resample_closed(xy, step)

            if len(B) < 3:
                continue

            ux = bilinear_sample(gx, sub_gt, B)
            uy = bilinear_sample(gy, sub_gt, B)

            ok = ~(
                np.isnan(ux)
                | np.isnan(uy)
            )

            if ok.sum() < 3:
                continue

            B = B[ok]
            ux = ux[ok]
            uy = uy[ok]

            # Uphill unit vector.
            norm = np.hypot(ux, uy)
            norm[norm == 0] = 1.0

            uphill = np.c_[
                ux / norm,
                uy / norm,
            ]

            # Tangent along boundary.
            tangent = (
                np.roll(B, -1, axis=0)
                - np.roll(B, 1, axis=0)
            )

            tangent_norm = np.hypot(
                tangent[:, 0],
                tangent[:, 1],
            )
            tangent_norm[tangent_norm == 0] = 1.0

            tangent /= tangent_norm[:, None]

            # Resolve outward normal from ring orientation.
            area2 = np.sum(
                B[:, 0] * np.roll(B[:, 1], -1)
                - np.roll(B[:, 0], -1) * B[:, 1]
            )

            if area2 < 0:
                outward = np.c_[
                    tangent[:, 1],
                    -tangent[:, 0],
                ]
            else:
                outward = np.c_[
                    -tangent[:, 1],
                    tangent[:, 0],
                ]

            # Negative means outward normal points downhill.
            score = (outward * uphill).sum(axis=1)
            downhill = score < -threshold

            if not downhill.any():
                continue

            # Extract connected downhill runs.
            runs = circular_true_runs(downhill)

            for run in runs:
                if len(run) < 2:
                    continue

                line = LineString(B[run])

                if line.length > 0:
                    parts.append(line)

    return parts


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def calc_landslide_geom(
        geom: Any,
        dtm_band: Any,
        dtm_nodata: Optional[float],
        ctx: Any,
        crown_deg: float = 45.0,
        boundary_step: Optional[float] = None,
        smooth_pts: int = 3,
    ) -> Optional[Tuple[float, float]]:
    """
    Function to calculate the surface width and surface length of a release-area
    polygon.

    The WIDTH is measured along the crown (decollement) and the LENGTH from the
    crown to the toe down the slope. Both are 3-D path lengths, so slope is
    already accounted for and the paths follow curves.

    A boundary point is classed as 'crown' when its outward normal faces upslope
    within `crown_deg`, and 'toe' when it faces downslope. The crown is taken to
    be the longest connected run of crown points, and its two ends are the
    corners. The width is the 3-D arc length along that crown run; the length is
    the 3-D medial-axis geodesic from the crown midpoint to the toe midpoint.

    :param geom:            single-part release-area polygon to measure
    :type geom:             shapely.geometry.Polygon or osgeo.ogr.Geometry
    :param dtm_band:        elevation raster band to sample from
    :type dtm_band:         osgeo.gdal.Band
    :param dtm_nodata:      elevation nodata value to mask out, or None
    :type dtm_nodata:       float or None
    :param ctx:             terrain context carrying grid size and geotransform
    :type ctx:              object
    :param crown_deg:       max angle (deg) between the outward normal and the
                            upslope direction for a point to count as crown
                            (default: 45.0)
    :type crown_deg:        float
    :param boundary_step:   boundary resampling spacing in map units; defaults
                            to one cell size when None (default: None)
    :type boundary_step:    float or None
    :param smooth_pts:      half-window (in boundary points) used to smooth the
                            crown/toe classification score (default: 3)
    :type smooth_pts:       int

    :return:                (width_m, slope_length_m), or None if the geometry is
                            undefined (flat polygon, too few resolvable
                            vertices, or no traceable centreline)
    :rtype:                 tuple of (float, float) or None
    """
    # Read the elevation window covering the polygon
    win = polygon_pixel_window(geom, ctx.x_size, ctx.y_size, ctx.geotransform)
    if win is None:
        return None
    col_min, row_min, w, h, sub_gt = win
    sub = dtm_band.ReadAsArray(col_min, row_min, w, h).astype(np.float32)
    if dtm_nodata is not None:
        sub = np.where(sub == dtm_nodata, np.nan, sub)

    # Rasterise the polygon interior; bail on a near-degenerate footprint
    mask = rasterize_polygon_mask(geom, w, h, sub_gt, ctx) == 1
    if mask.sum() < 8:
        return None

    # Local upslope field from a smoothed DEM gradient (grad(z) points uphill)
    zf = sub.copy()
    zf[np.isnan(zf)] = np.nanmean(zf)
    zf = gaussian_filter(zf, sigma=1.0)
    gy, gx = np.gradient(zf, sub_gt[5], sub_gt[1])     # dy uses sub_gt[5] (<0)

    # Resample the boundary to ~1 cell spacing and sample z + gradient on it
    cell = abs(sub_gt[1])
    B = resample_closed(exterior_xy(geom), boundary_step or cell)
    z = bilinear_sample(sub, sub_gt, B)
    ux = bilinear_sample(gx, sub_gt, B)
    uy = bilinear_sample(gy, sub_gt, B)
    ok = ~(np.isnan(z) | np.isnan(ux) | np.isnan(uy))
    if ok.sum() < 8:
        return None
    B, z, ux, uy = B[ok], z[ok], ux[ok], uy[ok]

    # Upslope unit vectors at each boundary point
    un = np.hypot(ux, uy)
    un[un == 0] = 1.0
    u = np.c_[ux, uy] / un[:, None]

    # Outward normal at each point (orientation resolved from signed area)
    t = np.roll(B, -1, 0) - np.roll(B, 1, 0)       # central tangent
    t /= (np.hypot(t[:, 0], t[:, 1])[:, None] + 1e-12)
    area2 = np.sum(B[:, 0] * np.roll(B[:, 1], -1) - np.roll(B[:, 0], -1) * B[:, 1])
    nrm = np.c_[t[:, 1], -t[:, 0]] if area2 < 0 else np.c_[-t[:, 1], t[:, 0]]

    # Classify each point: +1 crown (normal faces uphill), -1 toe
    score = (nrm * u).sum(1)
    k = max(1, smooth_pts)
    score = np.convolve(np.r_[score[-k:], score, score[:k]],
                            np.ones(2 * k + 1) / (2 * k + 1), 'same')[k:-k]

    thr = np.cos(np.deg2rad(crown_deg))
    crown = longest_run(score > thr)
    toe = np.where(score < -thr)[0]
    if len(crown) < 2:
        return None

    # 3-D boundary points
    C = np.c_[B, z]

    # Width = 3-D arc length along the crown run
    cp = C[crown]
    width_m = float(np.sqrt((np.diff(cp, axis=0) ** 2).sum(1)).sum())

    # Length = 3-D medial-axis centreline from crown-mid to toe-mid
    p_top = B[crown[len(crown) // 2]]
    p_bot = B[toe[len(toe) // 2]] if len(toe) else B[int(np.argmax(z))]
    slope_length_m = centerline_length_3d(mask, sub, sub_gt, p_top, p_bot, dtm_nodata)
    if slope_length_m is None:
        return None

    return width_m, slope_length_m

def make_downslope_strip(
        geom,
        dtm_band,
        dtm_nodata,
        ctx,
        distance_m=5.0,
        boundary_step=None,
        downslope_angle_deg=45.0,
    ):
    """
    Create a strip extending outward from the downslope-facing boundary
    of a Polygon/MultiPolygon.
    """
    lines = find_downslope_boundary(
        geom,
        dtm_band,
        dtm_nodata,
        ctx,
        boundary_step=boundary_step,
        downslope_angle_deg=downslope_angle_deg,
    )

    if not lines:
        return []

    buffered = unary_union([
        line.buffer(
            distance_m,
            cap_style=2,
            join_style=2,
        )
        for line in lines
    ])

    # Never allow the strip to occupy release-area pixels.
    strip = buffered.difference(geom)

    return split_into_parts(strip)
