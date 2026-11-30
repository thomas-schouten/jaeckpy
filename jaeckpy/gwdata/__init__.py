"""
GWData: groundwater monitoring data (hand measurements, loggers), pump tests and plots.

Typical use::

    import jaeckpy as jp

    gw = jp.GWData.GroundwaterData("241049 GWSP Messungen.xlsx")
    gw.load_loggers("Logger/Rohdaten", gw.well_names())
    gw.correct_depth("21.05.2026 15:30")
    gw.plot_isohypsen_map("21.05.2026 15:30", method="rbf")
"""
from .excel import base_well_name, extract_code_from_filename, load_sheet, safe, to_datetime
from .groundwater_data import GroundwaterData
from .plots import CM, plot_groundwater, plot_pump_volumes, pump_volume_timeseries, stacked_fig
from .pump_test import PumpTestFitting, log_curve_through_two_points

__all__ = [
    "CM",
    "GroundwaterData",
    "PumpTestFitting",
    "base_well_name",
    "extract_code_from_filename",
    "load_sheet",
    "log_curve_through_two_points",
    "plot_groundwater",
    "plot_pump_volumes",
    "pump_volume_timeseries",
    "safe",
    "stacked_fig",
    "to_datetime",
]
