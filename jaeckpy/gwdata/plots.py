"""
Plots of groundwater time series (levels and pumped volumes).
"""

# Standard libraries
import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

# Third-party libraries
import numpy as _numpy
import pandas as _pandas
import matplotlib.dates as _mdates
import matplotlib.pyplot as _plt
from matplotlib.axes import Axes
from matplotlib.figure import Figure

# Type aliases
DateLike = Union[datetime.datetime, _pandas.Timestamp]


def plot_groundwater(
        start_time: DateLike,
        end_time: DateLike,
        line_data: Sequence[Dict[str, Any]],
        bar_data: Sequence[Dict[str, Any]] = (),
        title: str = "",
        ylabel_left: str = "Grundwasserspiegel (m ü.M.)",
        ylabel_right: str = "Volumen (m³)",
        figsize: Tuple[float, float] = (14, 7),
        show: bool = True,
    ) -> Tuple[Figure, Axes, Optional[Axes]]:
    """
    Function to plot groundwater levels as lines (left axis) and pumped volumes as bars
    hanging from the top (right axis, inverted).

    :param start_time:      start of the x axis
    :type start_time:       datetime.datetime, pandas.Timestamp
    :param end_time:        end of the x axis
    :type end_time:         datetime.datetime, pandas.Timestamp
    :param line_data:       one dict per line: {"x": series, "y": series, "label": str, "color": str (optional)}
    :type line_data:        list of dict
    :param bar_data:        one dict per bar series: {"start": series, "end": series, "height": series,
                            "label": str, "color": str (optional)} (default: (), no bars)
    :type bar_data:         list of dict
    :param title:           figure title (default: "")
    :type title:            str
    :param ylabel_left:     label of the left axis (default: "Grundwasserspiegel (m ü.M.)")
    :type ylabel_left:      str
    :param ylabel_right:    label of the right axis (default: "Volumen (m³)")
    :type ylabel_right:     str
    :param figsize:         figure size in inches (default: (14, 7))
    :type figsize:          tuple of float
    :param show:            whether to call plt.show() (default: True)
    :type show:             bool

    :return:                figure, level axes and volume axes (None without bars)
    :rtype:                 tuple of (matplotlib.figure.Figure, matplotlib.axes.Axes, matplotlib.axes.Axes)
    """
    fig, ax_levels = _plt.subplots(figsize=figsize)
    fig.suptitle(title)

    # Lines on the left axis
    for d in line_data:
        ax_levels.plot(d["x"], d["y"], label=d["label"], color=d.get("color"), linewidth=0.8)

    ax_levels.set_xlim(start_time, end_time)  # type: ignore[arg-type]
    ax_levels.set_ylabel(ylabel_left)
    ax_levels.xaxis.set_major_formatter(_mdates.DateFormatter("%d.%m"))
    ax_levels.legend(loc="upper left")
    ax_levels.grid(True, which="both", linestyle="--", linewidth=0.4, color="lightgray")

    # Bars on the right axis, hanging from the top
    ax_volume: Optional[Axes] = None
    if bar_data:
        ax_volume = ax_levels.twinx()
        for d in bar_data:
            for i, (start, end, height) in enumerate(zip(d["start"], d["end"], d["height"])):
                ax_volume.bar(
                    start,
                    height,
                    width = (end - start).total_seconds() / 86400,
                    align = "edge",
                    color = d.get("color", "steelblue"),
                    alpha = 0.7,
                    label = d["label"] if i == 0 else None,     # one legend entry per series
                )
        ax_volume.set_ylabel(ylabel_right)
        ax_volume.invert_yaxis()

    fig.tight_layout()
    if show:
        _plt.show()

    return fig, ax_levels, ax_volume


#: Centimetres to inches.
CM: float = 1 / 2.54


def stacked_fig(
        width_cm: float,
        panel_heights_cm: Sequence[float],
        gap_cm: float = 0.6,
        left_cm: float = 1.8,
        right_cm: float = 0.9,
        top_cm: float = 0.4,
        bottom_cm: float = 1.3,
    ) -> Tuple[Figure, List[Axes]]:
    """
    Function to create a figure with vertically stacked panels whose sizes are fixed in
    centimetres, so panels keep the same size across figures (e.g. for a report).

    :param width_cm:            figure width in cm
    :type width_cm:             float
    :param panel_heights_cm:    height of each panel in cm, top to bottom
    :type panel_heights_cm:     list of float
    :param gap_cm:              vertical gap between panels in cm (default: 0.6)
    :type gap_cm:               float
    :param left_cm:             left margin in cm (default: 1.8)
    :type left_cm:              float
    :param right_cm:            right margin in cm (default: 0.9)
    :type right_cm:             float
    :param top_cm:              top margin in cm (default: 0.4)
    :type top_cm:               float
    :param bottom_cm:           bottom margin in cm (default: 1.3)
    :type bottom_cm:            float

    :return:                    figure and list of axes, top to bottom
    :rtype:                     tuple of (matplotlib.figure.Figure, list of matplotlib.axes.Axes)
    """
    n = len(panel_heights_cm)
    height_cm = top_cm + sum(panel_heights_cm) + gap_cm * (n - 1) + bottom_cm
    fig = _plt.figure(figsize=(width_cm * CM, height_cm * CM))

    axes: List[Axes] = []
    y = height_cm - top_cm
    for h in panel_heights_cm:
        y -= h
        axes.append(fig.add_axes((
            left_cm / width_cm,
            y / height_cm,
            (width_cm - left_cm - right_cm) / width_cm,
            h / height_cm,
        )))
        y -= gap_cm

    return fig, axes


def pump_volume_timeseries(
        pump_data: _pandas.DataFrame,
        points_per_interval: int = 50,
        station_col: str = "Pumpstelle",
        start_col: str = "Start",
        end_col: str = "End",
        volume_col: str = "Volumen",
    ) -> Tuple[_pandas.DatetimeIndex, Dict[str, _numpy.ndarray]]:
    """
    Function to turn a table of pumping intervals (station, start, end, rate) into a rate
    time series per pumping station on a common time grid, e.g. for a stacked plot.

    :param pump_data:           one row per pumping interval
    :type pump_data:            pandas.DataFrame
    :param points_per_interval: grid points between consecutive start/end times (default: 50)
    :type points_per_interval:  int
    :param station_col:         column with the pumping station (default: "Pumpstelle")
    :type station_col:          str
    :param start_col:           column with the interval start (default: "Start")
    :type start_col:            str
    :param end_col:             column with the interval end (default: "End")
    :type end_col:              str
    :param volume_col:          column with the pumping rate (default: "Volumen")
    :type volume_col:           str

    :return:                    time grid and {station: rate at each grid time}
    :rtype:                     tuple of (pandas.DatetimeIndex, dict of numpy.ndarray)
    """
    breakpoints = sorted(set(pump_data[start_col].tolist() + pump_data[end_col].tolist()))
    grid: List[Any] = []
    for t0, t1 in zip(breakpoints[:-1], breakpoints[1:]):
        grid += list(_pandas.date_range(t0, t1, periods=points_per_interval))
    t_grid = _pandas.DatetimeIndex(sorted(set(grid)))

    rates: Dict[str, Any] = {}
    for station, rows in pump_data.groupby(station_col, sort=False):
        rate = _numpy.zeros(len(t_grid))
        for _, row in rows.iterrows():
            active = (t_grid >= row[start_col]) & (t_grid < row[end_col])
            rate[active & (rate == 0)] = row[volume_col]       # first matching interval wins
        rates[str(station)] = rate

    return t_grid, rates


def plot_pump_volumes(
        ax: Axes,
        t_grid: _pandas.DatetimeIndex,
        rates: Dict[str, _numpy.ndarray],
        colors: Optional[Sequence[Any]] = None,
        ylabel: str = "Pumpvolumen [l/min]",
    ) -> Axes:
    """
    Function to plot pumping rates per station as a stacked step area.

    :param ax:          axes to plot on
    :type ax:           matplotlib.axes.Axes
    :param t_grid:      time grid (from :func:`pump_volume_timeseries`)
    :type t_grid:       pandas.DatetimeIndex
    :param rates:       {station: rate at each grid time} (from :func:`pump_volume_timeseries`)
    :type rates:        dict of numpy.ndarray
    :param colors:      one colour per station (default: None, matplotlib cycle)
    :type colors:       list
    :param ylabel:      y-axis label (default: "Pumpvolumen [l/min]")
    :type ylabel:       str

    :return:            the axes
    :rtype:             matplotlib.axes.Axes
    """
    bottom = _numpy.zeros(len(t_grid))
    for i, (station, rate) in enumerate(rates.items()):
        top = bottom + rate
        color = colors[i] if colors is not None else None
        ax.fill_between(t_grid, bottom, top, step="pre", color=color, label=station)
        bottom = top

    ax.set_ylabel(ylabel)
    return ax
