# Standard libraries
import warnings
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple, Union

# Third-party libraries
import numpy as _numpy
import pandas as _pandas
import matplotlib.pyplot as _plt
from matplotlib.axes import Axes
from matplotlib.contour import QuadContourSet
from matplotlib.figure import Figure
from matplotlib.image import AxesImage
from matplotlib.legend import Legend
from matplotlib.lines import Line2D
from matplotlib.collections import PathCollection

# Local libraries
from .surface import Method, Surface, fit_surface
from . import wms

# Type aliases
PathLike = Union[str, Path]
Extent = Tuple[float, float, float, float]                    # xmin, xmax, ymin, ymax
Pad = Union[float, Tuple[float, float, float, float]]          # m, or (left, right, bottom, top)
Corner = Literal["lower left", "lower right", "upper left", "upper right"]
LabelSpec = Union[Callable[[_pandas.Series], str], str, None]
LineStyle = Literal["-", "--", "-.", ":", "solid", "dashed", "dashdot", "dotted"]
LegendLoc = Literal["best", "upper right", "upper left", "lower left", "lower right", "right",
                    "center left", "center right", "lower center", "upper center", "center"]

#: Default margin around the points [m]: room on the right and top for the point labels.
DEFAULT_PAD: Tuple[float, float, float, float] = (15, 60, 15, 25)

#: Default margins around the map on the sheet [mm]: left, right, bottom, top.
DEFAULT_MARGINS: Tuple[float, float, float, float] = (25, 10, 20, 15)

#: Default backgrounds for a groundwater map.
DEFAULT_BACKGROUNDS: Tuple[str, ...] = ("cadastral", "gw_zh")


def extent_from_points(
        points: _pandas.DataFrame,
        pad: Pad = DEFAULT_PAD,
    ) -> Extent:
    """
    Function to get a map extent around a set of points.

    :param points:      points table with columns x, y
    :type points:       pandas.DataFrame
    :param pad:         margin in m, either one value for all sides or (left, right, bottom, top)
                        (default: (15, 60, 15, 25))
    :type pad:          float, tuple of float

    :return:            extent (xmin, xmax, ymin, ymax)
    :rtype:             tuple of float
    """
    if isinstance(pad, (int, float)):
        left = right = bottom = top = float(pad)
    else:
        left, right, bottom, top = pad

    return (
        float(points["x"].min() - left), float(points["x"].max() + right),
        float(points["y"].min() - bottom), float(points["y"].max() + top),
    )


def default_label(row: _pandas.Series) -> str:
    """
    Function to make a point label "name / z m ü.M. / date" from whatever columns exist.

    :param row:     row of a points table
    :type row:      pandas.Series

    :return:        label text
    :rtype:         str
    """
    parts = []
    if "label" in row and _pandas.notna(row["label"]):
        parts.append(str(row["label"]))
    parts.append(f"{row['z']:.2f} m ü.M.")
    if "date" in row and _pandas.notna(row["date"]):
        parts.append(_pandas.Timestamp(row["date"]).strftime("%d.%m.%Y"))

    return "\n".join(parts)


class MapPlot:
    """
    Class to make a map at a true scale (1:scale when printed at 100 %) with WMS
    backgrounds, isohypses and labelled points. All drawing methods return the
    matplotlib artist they create; the figure and axes are available as
    ``map.fig`` and ``map.ax`` for anything else.

    :param extent:      map extent (xmin, xmax, ymin, ymax) in m (LV95)
    :type extent:       tuple of float
    :param scale:       map scale denominator, e.g. 2500 for 1:2500 (default: 2500)
    :type scale:        int
    :param margins:     margins around the map on the sheet in mm: left, right, bottom, top
                        (default: (25, 10, 20, 15))
    :type margins:      tuple of float
    :param title:       title at the top of the sheet (default: None)
    :type title:        str
    :param verbose:     whether to print the paper size (default: True)
    :type verbose:      bool
    """
    def __init__(
            self,
            extent: Extent,
            scale: int = 2500,
            margins: Tuple[float, float, float, float] = DEFAULT_MARGINS,
            title: Optional[str] = None,
            verbose: bool = True,
        ):
        xmin, xmax, ymin, ymax = (float(v) for v in extent)
        self.extent: Extent = (xmin, xmax, ymin, ymax)
        self.scale = scale
        self.margins = margins
        self.attributions: List[str] = []
        self.legend_handles: List[Line2D] = []

        # Size on paper
        mm_per_m = 1000 / scale
        self.map_mm: Tuple[float, float] = ((xmax - xmin) * mm_per_m, (ymax - ymin) * mm_per_m)
        left, right, bottom, top = margins
        self.paper_mm: Tuple[float, float] = (self.map_mm[0] + left + right, self.map_mm[1] + bottom + top)

        # Figure with the axes sized to the exact map area
        paper_w, paper_h = self.paper_mm
        self.fig: Figure = _plt.figure(figsize=(paper_w / 25.4, paper_h / 25.4))
        self.ax: Axes = self.fig.add_axes(
            (left / paper_w, bottom / paper_h, self.map_mm[0] / paper_w, self.map_mm[1] / paper_h)
        )
        self._reset_limits()
        self.ax.ticklabel_format(useOffset=False, style="plain")
        self.ax.tick_params(labelsize=6)
        self.ax.set_xlabel("E [m]", fontsize=7)
        self.ax.set_ylabel("N [m]", fontsize=7)

        if title:
            self.set_title(title)

        if verbose:
            print(f"Map 1:{scale}, area {xmax - xmin:.0f} × {ymax - ymin:.0f} m, "
                  f"paper {paper_w:.0f} × {paper_h:.0f} mm")

    def __repr__(self) -> str:
        return f"MapPlot(extent={self.extent}, scale={self.scale}, paper_mm={tuple(round(v) for v in self.paper_mm)})"

    @classmethod
    def from_points(
            cls,
            points: _pandas.DataFrame,
            pad: Pad = DEFAULT_PAD,
            **kwargs: Any,
        ) -> "MapPlot":
        """
        Function to create a map around a set of points.

        :param points:  points table with columns x, y
        :type points:   pandas.DataFrame
        :param pad:     margin around the points in m, one value or (left, right, bottom, top)
                        (default: (15, 60, 15, 25))
        :type pad:      float, tuple of float
        :param kwargs:  keyword arguments for :class:`MapPlot` (scale, margins, title, ...)
        :type kwargs:   Any

        :return:        map
        :rtype:         MapPlot
        """
        return cls(extent_from_points(points, pad), **kwargs)

    # ------------------------------------------------------------------
    # Backgrounds
    # ------------------------------------------------------------------

    def add_background(
            self,
            background: Union[str, wms.Background] = "cadastral",
            dpi: int = 200,
            **changes: Any,
        ) -> AxesImage:
        """
        Function to draw a WMS background.

        :param background:  name of a preset in ``jaeckpy.Maps.BACKGROUNDS`` ("cadastral", "gw_zh",
                            "gw_zh_isohypsen", "orthophoto", "lk25") or a `Background` (default: "cadastral")
        :type background:   str, jaeckpy.Maps.Background
        :param dpi:         resolution of the background on paper (default: 200)
        :type dpi:          int
        :param changes:     fields of the background to change, e.g. ``alpha=0.3``, ``layers=[...]``
        :type changes:      Any

        :return:            image object
        :rtype:             matplotlib.image.AxesImage
        """
        bg = wms.get_background(background, **changes)
        width = round(self.map_mm[0] / 25.4 * dpi)
        height = round(self.map_mm[1] / 25.4 * dpi)
        image = wms.get_wms(bg, self.extent, width, height)

        xmin, xmax, ymin, ymax = self.extent
        artist = self.ax.imshow(
            image,
            extent = (xmin, xmax, ymin, ymax),
            origin = "upper",
            zorder = bg.zorder,
            alpha = bg.alpha,
            interpolation = "none",
        )
        artist.set_gid(f"background_{background if isinstance(background, str) else 'custom'}")
        self._reset_limits()                           # imshow may change the limits

        if bg.attribution and bg.attribution not in self.attributions:
            self.attributions.append(bg.attribution)

        return artist

    def add_backgrounds(
            self,
            backgrounds: Sequence[Union[str, wms.Background]] = DEFAULT_BACKGROUNDS,
            dpi: int = 200,
            skip_errors: bool = True,
        ) -> List[AxesImage]:
        """
        Function to draw several WMS backgrounds in order.

        :param backgrounds: preset names or `Background` objects (default: ("cadastral", "gw_zh"))
        :type backgrounds:  list of str, jaeckpy.Maps.Background
        :param dpi:         resolution of the backgrounds on paper (default: 200)
        :type dpi:          int
        :param skip_errors: skip a background with a warning if it cannot be loaded, e.g. without
                            network access (default: True)
        :type skip_errors:  bool

        :return:            image objects
        :rtype:             list of matplotlib.image.AxesImage
        """
        artists = []
        for background in backgrounds:
            try:
                artists.append(self.add_background(background, dpi=dpi))
            except Exception as exc:
                if not skip_errors:
                    raise
                warnings.warn(f"Background {background!r} skipped: {exc}")

        return artists

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    def plot_isohypses(
            self,
            surface: Surface,
            interval: float = 1.0,
            levels: Optional[Sequence[float]] = None,
            color: str = "b",
            linewidth: float = 1.5,
            linestyle: LineStyle = "-",
            label_format: Optional[str] = "%.1f",
            fontsize: float = 8,
            n_grid: int = 200,
            legend_label: Optional[str] = "Isohypse [m ü.M.]",
            zorder: float = 2,
        ) -> QuadContourSet:
        """
        Function to draw contour lines (isohypses) of a surface over the map.

        :param surface:         fitted surface
        :type surface:          jaeckpy.Maps.Surface
        :param interval:        contour spacing in m, ignored if `levels` is given (default: 1.0)
        :type interval:         float
        :param levels:          explicit contour levels (default: None)
        :type levels:           list of float
        :param color:           line colour (default: "b")
        :type color:            str
        :param linewidth:       line width (default: 1.5)
        :type linewidth:        float
        :param linestyle:       line style (default: "-")
        :type linestyle:        str
        :param label_format:    format of the contour labels; None for no labels (default: "%.1f")
        :type label_format:     str
        :param fontsize:        font size of the contour labels (default: 8)
        :type fontsize:         float
        :param n_grid:          grid resolution per axis for evaluating the surface (default: 200)
        :type n_grid:           int
        :param legend_label:    legend entry; None for no entry (default: "Isohypse [m ü.M.]")
        :type legend_label:     str
        :param zorder:          drawing order (default: 2)
        :type zorder:           float

        :return:                contour set
        :rtype:                 matplotlib.contour.QuadContourSet
        """
        xmin, xmax, ymin, ymax = self.extent
        X, Y = _numpy.meshgrid(_numpy.linspace(xmin, xmax, n_grid), _numpy.linspace(ymin, ymax, n_grid))
        Z = surface(X, Y)

        if levels is None:
            level_values = _numpy.arange(
                _numpy.floor(Z.min() / interval) * interval,
                _numpy.ceil(Z.max() / interval) * interval + interval / 2,
                interval,
            )
        else:
            level_values = _numpy.asarray(levels, dtype=float)

        contours = self.ax.contour(
            X, Y, Z,
            levels = level_values,
            colors = color,
            linewidths = linewidth,
            linestyles = linestyle,
            zorder = zorder,
        )
        if label_format:
            self.ax.clabel(contours, fmt=label_format, fontsize=fontsize)
        contours.set_gid(f"isohypses_{surface.method}")

        if legend_label:
            self.legend_handles.append(
                Line2D([0], [0], color=color, linewidth=linewidth, linestyle=linestyle, label=legend_label)
            )

        return contours

    def plot_points(
            self,
            points: _pandas.DataFrame,
            label: LabelSpec = default_label,
            color: str = "k",
            size: float = 12,
            fontsize: float = 8,
            offset: Tuple[float, float] = (5, 5),
            box: bool = True,
            legend_label: Optional[str] = "Messpunkt",
            zorder: float = 3,
        ) -> PathCollection:
        """
        Function to draw measuring points with text labels.

        :param points:          points table with columns x, y (+ z, label, date)
        :type points:           pandas.DataFrame
        :param label:           function row -> text, a column name, or None for no labels
                                (default: name, z and date)
        :type label:            Callable, str
        :param color:           marker colour (default: "k")
        :type color:            str
        :param size:            marker size in points² (default: 12)
        :type size:             float
        :param fontsize:        label font size (default: 8)
        :type fontsize:         float
        :param offset:          label offset from the point in points (default: (5, 5))
        :type offset:           tuple of float
        :param box:             whether to draw the labels on a white box (default: True)
        :type box:              bool
        :param legend_label:    legend entry; None for no entry (default: "Messpunkt")
        :type legend_label:     str
        :param zorder:          drawing order (default: 3)
        :type zorder:           float

        :return:                scatter object
        :rtype:                 matplotlib.collections.PathCollection
        """
        scatter = self.ax.scatter(points["x"], points["y"], c=color, s=size, zorder=zorder)
        scatter.set_gid("points")

        if label is not None:
            bbox = dict(boxstyle="round,pad=0.2", fc="w", lw=0.5, alpha=1) if box else None
            for _, row in points.iterrows():
                text = label(row) if callable(label) else str(row[label])
                self.ax.annotate(
                    text,
                    xy = (row["x"], row["y"]),
                    xytext = offset,
                    textcoords = "offset points",
                    fontsize = fontsize,
                    bbox = bbox,
                    zorder = 30,
                )

        if legend_label:
            self.legend_handles.append(
                Line2D([0], [0], marker="o", color="none", markerfacecolor=color, markeredgecolor=color,
                       markersize=float(_numpy.sqrt(size)), label=legend_label)
            )

        return scatter

    # ------------------------------------------------------------------
    # Annotations
    # ------------------------------------------------------------------

    def add_legend(
            self,
            extra_handles: Sequence[Line2D] = (),
            loc: LegendLoc = "upper right",
            fontsize: float = 8,
            attribution: bool = True,
        ) -> Legend:
        """
        Function to add a legend with everything drawn by this map, and the data sources.

        :param extra_handles:   additional legend handles (default: ())
        :type extra_handles:    list of matplotlib.lines.Line2D
        :param loc:             legend location (default: "upper right")
        :type loc:              str
        :param fontsize:        font size (default: 8)
        :type fontsize:         float
        :param attribution:     whether to print the background sources in the lower right corner (default: True)
        :type attribution:      bool

        :return:                legend object
        :rtype:                 matplotlib.legend.Legend
        """
        legend = self.ax.legend(
            handles = list(self.legend_handles) + list(extra_handles),
            loc = loc,
            fontsize = fontsize,
            frameon = True,
            fancybox = True,
            framealpha = 1,
            facecolor = "w",
            edgecolor = "k",
            borderpad = 0.4,
        )
        legend.get_frame().set_linewidth(0.5)
        legend.set_zorder(40)

        if attribution and self.attributions:
            self._corner_text(" | ".join(self.attributions), "lower right", fontsize=5)

        return legend

    def add_scale_note(
            self,
            text: Optional[str] = None,
            loc: Corner = "lower left",
            fontsize: float = 7,
        ) -> _plt.Text:
        """
        Function to write the scale (or any text) in a corner of the map.

        :param text:        text (default: None, "1:<scale>")
        :type text:         str
        :param loc:         corner (default: "lower left")
        :type loc:          str
        :param fontsize:    font size (default: 7)
        :type fontsize:     float

        :return:            text object
        :rtype:             matplotlib.text.Text
        """
        return self._corner_text(text or f"1:{self.scale}", loc, fontsize=fontsize)

    def set_title(
            self,
            title: str,
            fontsize: float = 9,
        ) -> _plt.Text:
        """
        Function to write a title at the top of the sheet, clear of the point labels.

        :param title:       title
        :type title:        str
        :param fontsize:    font size (default: 9)
        :type fontsize:     float

        :return:            text object
        :rtype:             matplotlib.text.Text
        """
        return self.fig.text(
            self.ax.get_position().x0, 1 - 4 / self.paper_mm[1], title,
            ha = "left",
            va = "top",
            fontsize = fontsize,
            fontweight = "bold",
        )

    # ------------------------------------------------------------------
    # Output
    # ------------------------------------------------------------------

    def save(
            self,
            path: PathLike,
            verbose: bool = True,
            **savefig_kwargs: Any,
        ) -> Path:
        """
        Function to save the map at its true scale. PDF and SVG keep vectors and SVG text
        stays editable. Print at 100 % / "actual size".

        :param path:            output file (.pdf, .svg, .png, ...)
        :type path:             str, pathlib.Path
        :param verbose:         whether to print the paper size (default: True)
        :type verbose:          bool
        :param savefig_kwargs:  keyword arguments for matplotlib's savefig (except bbox_inches,
                                which would change the scale)
        :type savefig_kwargs:   Any

        :return:                path of the saved file
        :rtype:                 pathlib.Path
        """
        if savefig_kwargs.pop("bbox_inches", None) is not None:
            warnings.warn("bbox_inches ignored: cropping the figure would change the map scale.")

        with _plt.rc_context({"svg.fonttype": "none"}):
            self.fig.savefig(path, **savefig_kwargs)

        if verbose:
            print(f"Saved {path}  ({self.paper_mm[0]:.0f} × {self.paper_mm[1]:.0f} mm at 1:{self.scale})")

        return Path(path)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _reset_limits(self) -> None:
        xmin, xmax, ymin, ymax = self.extent
        self.ax.set_xlim(xmin, xmax)
        self.ax.set_ylim(ymin, ymax)

    def _corner_text(
            self,
            text: str,
            loc: Corner,
            fontsize: float,
        ) -> _plt.Text:
        x = 0.005 if "left" in loc else 0.995
        y = 0.005 if "lower" in loc else 0.995
        return self.ax.text(
            x, y, text,
            transform = self.ax.transAxes,
            ha = "left" if "left" in loc else "right",
            va = "bottom" if "lower" in loc else "top",
            fontsize = fontsize,
            zorder = 40,
            bbox = dict(fc="w", ec="none", alpha=0.8, pad=0.5),
        )


def isohypsen_map(
        points: _pandas.DataFrame,
        surface: Optional[Surface] = None,
        method: Optional[Method] = "rbf",
        scale: int = 2500,
        pad: Pad = DEFAULT_PAD,
        extent: Optional[Extent] = None,
        backgrounds: Sequence[Union[str, wms.Background]] = DEFAULT_BACKGROUNDS,
        interval: float = 1.0,
        title: Optional[str] = None,
        save: Optional[PathLike] = None,
        isohypse_kwargs: Optional[Dict[str, Any]] = None,
        point_kwargs: Optional[Dict[str, Any]] = None,
        **rbf_kwargs: Any,
    ) -> Tuple[MapPlot, Optional[Surface]]:
    """
    Function to make a complete map in one call: backgrounds, isohypses, points, legend and scale.

    :param points:          points table (output of ``load_points`` / ``prepare_points``)
    :type points:           pandas.DataFrame
    :param surface:         an already fitted surface; if None it is fitted with `method` (default: None)
    :type surface:          jaeckpy.Maps.Surface
    :param method:          "rbf", "plane", or None to draw the points only (default: "rbf")
    :type method:           str
    :param scale:           map scale denominator (default: 2500)
    :type scale:            int
    :param pad:             margin around the points in m, one value or (left, right, bottom, top)
                            (default: (15, 60, 15, 25))
    :type pad:              float, tuple of float
    :param extent:          explicit map extent (xmin, xmax, ymin, ymax); overrides `pad` (default: None)
    :type extent:           tuple of float
    :param backgrounds:     WMS backgrounds, drawn in order (default: ("cadastral", "gw_zh"))
    :type backgrounds:      list of str, jaeckpy.Maps.Background
    :param interval:        isohypse spacing in m (default: 1.0)
    :type interval:         float
    :param title:           title at the top of the sheet (default: None)
    :type title:            str
    :param save:            file to save to (default: None)
    :type save:             str, pathlib.Path
    :param isohypse_kwargs: keyword arguments for :meth:`MapPlot.plot_isohypses` (default: None)
    :type isohypse_kwargs:  dict
    :param point_kwargs:    keyword arguments for :meth:`MapPlot.plot_points` (default: None)
    :type point_kwargs:     dict
    :param rbf_kwargs:      keyword arguments for scipy.interpolate.RBFInterpolator (method="rbf" only)
    :type rbf_kwargs:       Any

    :return:                map and surface (None if method is None)
    :rtype:                 tuple of (MapPlot, jaeckpy.Maps.Surface)
    """
    if surface is None and method is not None:
        surface = fit_surface(points, method, **rbf_kwargs)

    map_plot = MapPlot(extent or extent_from_points(points, pad), scale=scale, title=title)
    map_plot.add_backgrounds(backgrounds)

    if surface is not None:
        map_plot.plot_isohypses(surface, interval=interval, **(isohypse_kwargs or {}))

    map_plot.plot_points(points, **(point_kwargs or {}))
    map_plot.add_legend()
    map_plot.add_scale_note()

    if save is not None:
        map_plot.save(save)

    return map_plot, surface
