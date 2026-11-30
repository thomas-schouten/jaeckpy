"""
Grafiken von Grundwasser-Zeitreihen (Wasserspiegel und Pumpmengen).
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
    Zeichnet Grundwasserspiegel als Linien (linke Achse) und Pumpmengen als von oben
    hängende Balken (rechte Achse).

    :param start_time:      Beginn der Zeitachse
    :type start_time:       datetime.datetime, pandas.Timestamp
    :param end_time:        Ende der Zeitachse
    :type end_time:         datetime.datetime, pandas.Timestamp
    :param line_data:       pro Linie ein dict: {"x", "y", "label", "color" (optional)}
    :type line_data:        list of dict
    :param bar_data:        pro Balkenreihe ein dict: {"start", "end", "height", "label",
                            "color" (optional)} (Standard: keine Balken)
    :type bar_data:         list of dict
    :param title:           Titel (Standard: "")
    :type title:            str
    :param ylabel_left:     Beschriftung links (Standard: "Grundwasserspiegel (m ü.M.)")
    :type ylabel_left:      str
    :param ylabel_right:    Beschriftung rechts (Standard: "Volumen (m³)")
    :type ylabel_right:     str
    :param figsize:         Grösse in Zoll (Standard: (14, 7))
    :type figsize:          tuple of float
    :param show:            plt.show() aufrufen (Standard: True)
    :type show:             bool

    :return:                Figur, Achse Wasserspiegel, Achse Pumpmengen (None ohne Balken)
    :rtype:                 tuple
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
    Erstellt eine Figur mit übereinander liegenden Feldern, deren Grösse in Zentimetern
    festgelegt ist. So sind die Felder in allen Figuren eines Berichts gleich gross.

    :param width_cm:            Breite der Figur in cm
    :type width_cm:             float
    :param panel_heights_cm:    Höhe jedes Felds in cm, von oben nach unten
    :type panel_heights_cm:     list of float
    :param gap_cm:              Abstand zwischen den Feldern in cm (Standard: 0.6)
    :type gap_cm:               float
    :param left_cm:             Rand links in cm (Standard: 1.8)
    :type left_cm:              float
    :param right_cm:            Rand rechts in cm (Standard: 0.9)
    :type right_cm:             float
    :param top_cm:              Rand oben in cm (Standard: 0.4)
    :type top_cm:               float
    :param bottom_cm:           Rand unten in cm (Standard: 1.3)
    :type bottom_cm:            float

    :return:                    Figur und Liste der Achsen (von oben nach unten)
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
    Wandelt eine Tabelle von Pumpintervallen (Pumpstelle, Beginn, Ende, Menge) in eine
    Zeitreihe der Pumpmenge pro Pumpstelle auf einem gemeinsamen Zeitraster um,
    z.B. für eine gestapelte Darstellung.

    :param pump_data:           eine Zeile pro Pumpintervall
    :type pump_data:            pandas.DataFrame
    :param points_per_interval: Rasterpunkte zwischen zwei Zeitpunkten (Standard: 50)
    :type points_per_interval:  int
    :param station_col:         Spalte mit der Pumpstelle (Standard: "Pumpstelle")
    :type station_col:          str
    :param start_col:           Spalte mit dem Beginn (Standard: "Start")
    :type start_col:            str
    :param end_col:             Spalte mit dem Ende (Standard: "End")
    :type end_col:              str
    :param volume_col:          Spalte mit der Pumpmenge (Standard: "Volumen")
    :type volume_col:           str

    :return:                    Zeitraster und {Pumpstelle: Pumpmenge pro Zeitpunkt}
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
    Zeichnet die Pumpmengen pro Pumpstelle als gestapelte Stufenfläche.

    :param ax:          Achse
    :type ax:           matplotlib.axes.Axes
    :param t_grid:      Zeitraster (aus :func:`pump_volume_timeseries`)
    :type t_grid:       pandas.DatetimeIndex
    :param rates:       {Pumpstelle: Pumpmenge} (aus :func:`pump_volume_timeseries`)
    :type rates:        dict of numpy.ndarray
    :param colors:      eine Farbe pro Pumpstelle (Standard: matplotlib-Farben)
    :type colors:       list
    :param ylabel:      Beschriftung der y-Achse (Standard: "Pumpvolumen [l/min]")
    :type ylabel:       str

    :return:            die Achse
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
