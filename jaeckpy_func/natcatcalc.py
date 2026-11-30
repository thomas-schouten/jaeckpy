import numpy as np
from scipy.ndimage import gaussian_filter

def calc_landslide_geom(geom, dtm_band, dtm_nodata, ctx,
                        crown_deg=45.0, boundary_step=None, smooth_pts=3):
    """
    Surface width (along the crown/décollement) and surface length
    (crown->toe centreline) of a release-area polygon.

    A boundary point is 'crown' when its OUTWARD NORMAL faces upslope within
    `crown_deg`, 'toe' when it faces downslope. The crown is the longest
    connected run of crown points; its two ends are the corners. Width and
    length are 3-D path lengths, so they follow curves and account for slope.

    Returns (width_m, slope_length_m) or None.
    """
    win = polygon_pixel_window(geom, ctx.x_size, ctx.y_size, ctx.geotransform)
    if win is None:
        return None
    col_min, row_min, w, h, sub_gt = win
    sub = dtm_band.ReadAsArray(col_min, row_min, w, h).astype(np.float32)
    if dtm_nodata is not None:
        sub = np.where(sub == dtm_nodata, np.nan, sub)

    mask = rasterize_polygon_mask(geom, w, h, sub_gt, ctx) == 1
    if mask.sum() < 8:
        return None

    # local upslope field from a smoothed DEM gradient (grad(z) points uphill)
    zf = sub.copy()
    zf[np.isnan(zf)] = np.nanmean(zf)
    zf = gaussian_filter(zf, sigma=1.0)
    gy, gx = np.gradient(zf, sub_gt[5], sub_gt[1])      # note dy uses sub_gt[5]<0

    # boundary, resampled + z-sampled
    cell = abs(sub_gt[1])
    B = _resample_closed(_exterior_xy(geom), boundary_step or cell)
    z = _bilin(sub, sub_gt, B)
    ux = _bilin(gx, sub_gt, B)
    uy = _bilin(gy, sub_gt, B)
    ok = ~(np.isnan(z) | np.isnan(ux) | np.isnan(uy))
    if ok.sum() < 8:
        return None
    B, z, ux, uy = B[ok], z[ok], ux[ok], uy[ok]
    N = len(B)

    un = np.hypot(ux, uy)
    un[un == 0] = 1.0
    u = np.c_[ux, uy] / un[:, None]                     # upslope unit vectors

    # outward normal (orientation from signed area)
    t = np.roll(B, -1, 0) - np.roll(B, 1, 0)            # central tangent
    t /= (np.hypot(t[:, 0], t[:, 1])[:, None] + 1e-12)
    area2 = np.sum(B[:, 0] * np.roll(B[:, 1], -1) - np.roll(B[:, 0], -1) * B[:, 1])
    nrm = np.c_[t[:, 1], -t[:, 0]] if area2 < 0 else np.c_[-t[:, 1], t[:, 0]]

    score = (nrm * u).sum(1)                            # +1 crown, -1 toe
    k = max(1, smooth_pts)
    score = np.convolve(np.r_[score[-k:], score, score[:k]],
                        np.ones(2*k+1)/(2*k+1), 'same')[k:-k]

    thr = np.cos(np.deg2rad(crown_deg))
    crown = _longest_run(score > thr)
    toe = np.where(score < -thr)[0]
    if len(crown) < 2:
        return None

    C = np.c_[B, z]                                     # 3-D boundary points
    # width = 3-D arc length along the crown run
    cp = C[crown]
    width_m = float(np.hypot.reduce  # noqa: keeps intent explicit below
                    if False else
                    np.sqrt((np.diff(cp, axis=0) ** 2).sum(1)).sum())

    # length = 3-D centreline from crown-mid to toe-mid (or lowest point)
    p_top = B[crown[len(crown) // 2]]
    p_bot = B[toe[len(toe) // 2]] if len(toe) else B[int(np.argmax(z))]
    slope_length_m = _centerline_len_3d(mask, sub, sub_gt, p_top, p_bot, dtm_nodata)
    if slope_length_m is None:
        return None

    return width_m, slope_length_m