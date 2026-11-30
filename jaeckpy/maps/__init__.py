"""
Maps: fit surfaces (groundwater tables, layer tops, ...) through measured points and
draw them as isohypses on true-to-scale maps with Swiss WMS backgrounds; geocoding
and simple map prints.

Coordinates are Swiss LV95 (EPSG:2056) in metres; z is an elevation (m ü.M.).

Typical use::

    import jaeckpy as jp

    points = jp.Maps.load_points("messpunkte.xlsx")
    surface = jp.Maps.fit_surface(points, method="rbf", kernel="thin_plate_spline")

    map_plot = jp.Maps.MapPlot.from_points(points, scale=2500)
    map_plot.add_backgrounds(["cadastral", "gw_zh"])
    map_plot.plot_isohypses(surface, interval=1.0)
    map_plot.plot_points(points)
    map_plot.add_legend()
    map_plot.save("isohypsen.pdf")
"""
from .points import (
    COLUMN_ALIASES,
    GW_STATISTICS,
    load_points,
    points_from_gwdata,
    prepare_points,
)
from .surface import Surface, cross_validate, fit_surface
from .wms import BACKGROUNDS, Background, get_background, get_wms
from .plot import MapPlot, default_label, extent_from_points, isohypsen_map
from .wms_print import (
    PrintClient,
    bbox_from_center,
    build_wms_url,
    geocode,
    load_print_template,
    render_address_to_pdf,
    wms_to_pdf,
)

__all__ = [
    "BACKGROUNDS",
    "COLUMN_ALIASES",
    "GW_STATISTICS",
    "Background",
    "MapPlot",
    "PrintClient",
    "Surface",
    "bbox_from_center",
    "build_wms_url",
    "cross_validate",
    "default_label",
    "extent_from_points",
    "fit_surface",
    "geocode",
    "get_background",
    "get_wms",
    "isohypsen_map",
    "load_points",
    "load_print_template",
    "points_from_gwdata",
    "prepare_points",
    "render_address_to_pdf",
    "wms_to_pdf",
]
