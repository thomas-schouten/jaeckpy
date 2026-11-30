"""
Liest das N10-Profil (Schläge pro 10 cm) aus einer Rammdiagramm-Seite (PDF), mit der festen
Kalibrierung der Jäckli-Zeichnungsvorlage:

- Tiefenachse: top = 153.7 + Tiefe_m · 28.3465 (Massstab 1:100)
- N10-Achse: N10 = 10 + (x - 127.6) / 35.4 · 10
"""

# Standard libraries
from typing import Any, List, Optional, Sequence, Tuple

PX_PER_M   = 28.3465   # 1:100 scale -> 1 m = 1 cm = 28.3465 pt
DEPTH0_TOP = 153.7      # y-coordinate of the depth=0 (OK Terrain) gridline
X10        = 127.6      # x-coordinate of the N10=10 gridline
PX_PER_N10 = 35.4       # x-spacing per 10 units of N10


def top_to_depth(top: float) -> float:
    """Seitenkoordinate (top, pt) -> Tiefe in m."""
    return (top - DEPTH0_TOP) / PX_PER_M


def x_to_n10(x: float) -> float:
    """Seitenkoordinate (x, pt) -> N10."""
    return (x - X10) / PX_PER_N10 * 10 + 10


def extract_n10_profile(page: Any) -> Optional[List[Tuple[float, float]]]:
    """
    Liest das N10-Profil (Rammwiderstand) aus einer Rammdiagramm-Seite.

    :param page:    PDF-Seite (pdfplumber)
    :type page:     pdfplumber.page.Page

    :return:        Stufenpunkte (Tiefe in m, N10), oder None ohne Profil (z.B. nur vorgebohrt)
    :rtype:         list of tuple
    """
    candidates = [c for c in page.curves
                  if c.get('pts') and 120 <= c['x0'] <= 130 and c['x1'] > 300]
    if not candidates:
        return None

    # The real profile is the widest closed curve starting at the N10=10 axis
    # (other candidates may be the page-closing/fill artifact with the same
    # x0 but a much larger x1 reaching off-page; filtering x1 < 600 avoids that)
    candidates = [c for c in candidates if c['x1'] < 600]
    if not candidates:
        return None
    zigzag = max(candidates, key=lambda c: c['x1'] - c['x0'])

    pts = zigzag['pts']
    profile = [(round(top_to_depth(y), 3), round(x_to_n10(x), 1)) for x, y in pts]

    # Collapse consecutive near-duplicate N10 readings into clean steps
    steps = []
    for d, n in profile:
        if not steps or abs(steps[-1][1] - n) > 0.5:
            steps.append((d, n))
    return steps


def layer_mean_n10(
        n10_profile: Optional[Sequence[Tuple[float, float]]],
        depth_start: float,
        depth_end: float,
    ) -> Optional[float]:
    """
    Tiefengewichtetes mittleres N10 zwischen zwei Tiefen.

    :param n10_profile:     Profil (aus :func:`extract_n10_profile`)
    :type n10_profile:      list of tuple
    :param depth_start:     obere Tiefe in m
    :type depth_start:      float
    :param depth_end:       untere Tiefe in m
    :type depth_end:        float

    :return:                mittleres N10, oder None
    :rtype:                 float
    """
    if not n10_profile:
        return None
    pts = sorted(n10_profile)
    total_weight, total_value = 0.0, 0.0
    for i in range(len(pts) - 1):
        d0, n = pts[i]
        d1, _ = pts[i + 1]
        lo, hi = max(d0, depth_start), min(d1, depth_end)
        if hi > lo:
            total_weight += (hi - lo)
            total_value += n * (hi - lo)
    if total_weight == 0:
        return None
    return total_value / total_weight
