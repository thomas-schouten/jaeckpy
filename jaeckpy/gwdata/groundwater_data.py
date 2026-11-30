"""
High-level class for loading, correcting, inspecting and mapping groundwater
monitoring data from Jäckli-format Excel files.
"""

from __future__ import annotations

# Standard libraries
import datetime
import string
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Literal, Optional, Sequence, Tuple, Union

# Third-party libraries
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.axes import Axes

# Local libraries
from .excel import (
    safe                       as _safe,
    to_datetime                as _to_datetime,
    load_sheet                 as _load_sheet,
    extract_code_from_filename as _extract_code_from_filename,
    base_well_name             as _base_well_name,
)

if TYPE_CHECKING:                                   # only for type checkers; maps is imported lazily
    from .. import maps

# Type aliases
PathLike = Union[str, Path]
DateLike = Union[str, datetime.datetime, pd.Timestamp]
Row = Sequence[Any]
WellMetadata = Dict[str, Any]

# ---------------------------------------------------------------------------
# GWSP sheet layout constants
# ---------------------------------------------------------------------------

#: Row indices (0-based) in the "Abstichmessungen" sheet.
_GWSP_ROWS: Dict[str, int] = dict(
    well_names=8  - 1, okt=9  - 1, okr=10 - 1, x=11 - 1, y=12 - 1,
    durchmesser=13 - 1, ueberstand=14 - 1, tiefe=15 - 1,
    wassersaeule=16 - 1, logger=17 - 1,
    minimum=19 - 1, mittelwert=20 - 1, median=21 - 1,
    maximum=22 - 1, schwankung=23 - 1, anzahl=24 - 1,
    data_start=26 - 1,
)

#: Column indices (0-based) in the "Abstichmessungen" sheet.
_GWSP_COLS: Dict[str, int] = dict(datum=0, uhrzeit=1, witterung=2, visum=3, wells_start=4)


def _gwsp_discover_wells(
        name_row: Row,
    ) -> Tuple[List[str], List[int], List[int]]:
    """
    Function to find the wells in the name row of the hand-measurement sheet.

    :param name_row:    row with the well names (row 8 of the sheet)
    :type name_row:     list

    :return:            well names, columns of the levels (Kote), columns of the depths (Abstich)
    :rtype:             tuple of (list of str, list of int, list of int)

    :raises ValueError: if no well names are found
    """
    well_names, kote_cols = [], []
    col = _GWSP_COLS["wells_start"]
    while col < len(name_row) and name_row[col] is not None:
        well_names.append(str(name_row[col]))
        kote_cols.append(col)
        col += 1
    if not well_names:
        raise ValueError("No well names found in row 8, column E onward.")
    abstich_start = next(
        (c for c in range(kote_cols[-1] + 1, len(name_row))
         if name_row[c] == well_names[0]),
        17,
    )
    abstich_cols = [abstich_start + i for i in range(len(well_names))]
    return well_names, kote_cols, abstich_cols


def _gwsp_build_metadata(
        all_rows: Sequence[Row],
        well_names: List[str],
        kote_cols: List[int],
    ) -> Dict[str, WellMetadata]:
    """
    Function to read the per-well header (coordinates, levels, statistics) of the hand-measurement sheet.

    :param all_rows:    all rows of the sheet
    :type all_rows:     list of list
    :param well_names:  well names
    :type well_names:   list of str
    :param kote_cols:   columns of the wells
    :type kote_cols:    list of int

    :return:            metadata per well
    :rtype:             dict
    """
    def vals(row_key: str, numeric: bool = True) -> List[Any]:
        row = all_rows[_GWSP_ROWS[row_key]]
        return [_safe(row[c], numeric=numeric) for c in kote_cols]

    return {
        name: {
            "OKT": vals("okt")[i],
            "OKR": vals("okr")[i],
            "X":   vals("x")[i],
            "Y":   vals("y")[i],
            "Durchmesser_mm":   vals("durchmesser")[i],
            "Ueberstand_m":     vals("ueberstand")[i],
            "messbare_Tiefe_m": vals("tiefe")[i],
            "Wassersaeule_m":   vals("wassersaeule")[i],
            "Logger":           vals("logger", numeric=False)[i],
            "Statistik": {
                "Minimum":    vals("minimum")[i],
                "Mittelwert": vals("mittelwert")[i],
                "Median":     vals("median")[i],
                "Maximum":    vals("maximum")[i],
                "Schwankung": vals("schwankung")[i],
                "Anzahl":     vals("anzahl")[i],
            },
        }
        for i, name in enumerate(well_names)
    }


def _gwsp_build_dataframe(
        all_rows: Sequence[Row],
        well_names: List[str],
        kote_cols: List[int],
        abstich_cols: List[int],
    ) -> pd.DataFrame:
    """
    Function to build a tidy table of the hand measurements.

    :param all_rows:        all rows of the sheet
    :type all_rows:         list of list
    :param well_names:      well names
    :type well_names:       list of str
    :param kote_cols:       columns of the levels (Kote)
    :type kote_cols:        list of int
    :param abstich_cols:    columns of the depths (Abstich)
    :type abstich_cols:     list of int

    :return:                one row per measurement date: datetime, Witterung, Visum,
                            {well}_kote and {well}_abstich
    :rtype:                 pandas.DataFrame
    """
    records = []
    for row in all_rows[_GWSP_ROWS["data_start"]:]:
        date_val = row[_GWSP_COLS["datum"]]
        if not isinstance(date_val, (datetime.datetime, datetime.date)):
            continue
        record = {
            "datetime":  _to_datetime(date_val, row[_GWSP_COLS["uhrzeit"]]),
            "Witterung": row[_GWSP_COLS["witterung"]],
            "Visum":     row[_GWSP_COLS["visum"]],
        }
        for name, col in zip(well_names, kote_cols):
            v = row[col] if col < len(row) else None
            record[f"{name}_kote"] = v if isinstance(v, (int, float)) else None
        for name, col in zip(well_names, abstich_cols):
            v = row[col] if col < len(row) else None
            record[f"{name}_abstich"] = v if isinstance(v, (int, float)) else None
        records.append(record)

    df = pd.DataFrame(records)
    kote_columns = [f"{n}_kote" for n in well_names]
    return df.dropna(subset=kote_columns, how="all").reset_index(drop=True)


# ===========================================================================
# GroundwaterData
# ===========================================================================

class GroundwaterData:
    """
    Class that contains groundwater monitoring data from Jaeckli-format Excel files.

    Workflow:

    1.  Instantiate (optionally pass a hand-measurement file straight away).
    2.  Load logger time series with :meth:`load_loggers`.
    3.  Apply the depth correction with :meth:`correct_depth`.
    4.  Inspect the results via the attributes, :meth:`summary` and the plotting methods,
        including true-to-scale isohypse maps with :meth:`plot_isohypsen_map`.

    Attributes:

    - ``metadata`` (dict or None): per-well header info parsed from the hand-measurement sheet.
    - ``hand_measurements`` (pandas.DataFrame or None): hand measurements (kote + abstich per well).
    - ``loggers`` (dict of pandas.DataFrame): logger time series keyed by well code, e.g. ``"KB08-02"``.

    :param handmessungen_file:  path to the hand-measurement Excel file; can also be loaded later
                                with :meth:`load_hand_measurements` (default: None)
    :type handmessungen_file:   str, pathlib.Path
    :param sheet:               sheet name inside the file (default: "Abstichmessungen")
    :type sheet:                str
    """
    def __init__(
            self,
            handmessungen_file: Optional[PathLike] = None,
            sheet: str = "Abstichmessungen",
        ):
        self.metadata: Optional[Dict[str, WellMetadata]] = None
        self.hand_measurements: Optional[pd.DataFrame] = None
        self.loggers: Dict[str, pd.DataFrame] = {}

        if handmessungen_file is not None:
            self.load_hand_measurements(handmessungen_file, sheet)

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def load_hand_measurements(
            self,
            filepath: PathLike,
            sheet: str = "Abstichmessungen",
        ) -> GroundwaterData:
        """
        Function to parse the hand-measurement data from a Jaeckli Excel file.

        :param filepath:    path to the .xlsx file
        :type filepath:     str, pathlib.Path
        :param sheet:       sheet name (default: "Abstichmessungen")
        :type sheet:        str

        :return:            self (for method chaining)
        :rtype:             GroundwaterData
        """
        all_rows = _load_sheet(filepath, sheet)
        well_names, kote_cols, abstich_cols = _gwsp_discover_wells(
            all_rows[_GWSP_ROWS["well_names"]]
        )
        self.metadata = _gwsp_build_metadata(all_rows, well_names, kote_cols)
        self.hand_measurements = _gwsp_build_dataframe(
            all_rows, well_names, kote_cols, abstich_cols
        )
        return self

    def load_loggers(
            self,
            directory: PathLike,
            filenames: Sequence[str],
            **read_excel_kwargs: Any,
        ) -> GroundwaterData:
        """
        Function to load logger Excel files from a directory.

        :param directory:           folder containing the .xlsx logger files
        :type directory:            str, pathlib.Path
        :param filenames:           filename fragments to match, e.g. ["KB08-02", "KB09-01"]
        :type filenames:            list of str
        :param read_excel_kwargs:   keyword arguments for pandas.read_excel (header is fixed to 1)
        :type read_excel_kwargs:    Any

        :return:                    self (for method chaining)
        :rtype:                     GroundwaterData

        :raises FileNotFoundError:  if the directory or a matching file does not exist
        """
        directory_path = Path(directory)
        if not directory_path.exists():
            raise FileNotFoundError(f"Directory not found: {directory}")

        available_files = list(directory_path.glob("*.xlsx"))
        grouped: Dict[str, List[Path]] = defaultdict(list)

        for fragment in filenames:
            matches = [p for p in available_files if fragment in p.name]
            if not matches:
                raise FileNotFoundError(f"No .xlsx file found containing: {fragment}")
            for filepath in matches:
                code = _extract_code_from_filename(filepath.name)
                grouped[code].append(filepath)

        for code, files in grouped.items():
            for i, filepath in enumerate(files):
                df = pd.read_excel(filepath, **read_excel_kwargs, header=1)

                renamed = []
                for col in df.columns:
                    s = str(col).lower()
                    if "datum zeit" in s:   renamed.append("datetime")
                    elif "druck"    in s:   renamed.append("pressure")
                    elif "temp"     in s:   renamed.append("temp")
                    elif "tiefe"    in s:   renamed.append("depth")
                    else:                   renamed.append(str(col))
                df.columns = renamed

                key = f"{code}_{string.ascii_lowercase[i]}" if len(files) > 1 else code
                self.loggers[key] = df

        return self

    # ------------------------------------------------------------------
    # Depth correction
    # ------------------------------------------------------------------

    def correct_depth(
            self,
            date_times: Union[DateLike, Sequence[DateLike]],
            depth_col: str = "depth",
            ref_suffix: str = "_kote",
            output_col: str = "gw_table",
        ) -> None:
        """
        Function to correct the logger depths onto the hand-measurement datum.

        - One datetime: constant offset across the whole series.
        - Several: offset interpolated linearly between them, held constant before the
          first and after the last.

        Each reference date is matched to the nearest hand measurement and the nearest
        logger sample, so exact matches are not needed.

        :param date_times:  reference date(s)
        :type date_times:   str, datetime.datetime, pandas.Timestamp, list
        :param depth_col:   raw depth column in the logger tables (default: "depth")
        :type depth_col:    str
        :param ref_suffix:  suffix of the level columns in the hand measurements (default: "_kote")
        :type ref_suffix:   str
        :param output_col:  name of the column added to each logger table (default: "gw_table")
        :type output_col:   str

        :raises ValueError: if the hand measurements are not loaded
        """
        if self.hand_measurements is None:
            raise ValueError(
                "Hand measurements not loaded. Call load_hand_measurements() first."
            )
        if isinstance(date_times, (list, tuple, pd.DatetimeIndex, np.ndarray)):
            raw_dates = list(date_times)
        else:
            raw_dates = [date_times]
        ref_times: List[pd.Timestamp] = sorted(pd.Timestamp(pd.to_datetime(d, dayfirst=True)) for d in raw_dates)

        for key, item in self.loggers.items():
            well_name = _base_well_name(key)

            offsets = []
            for date_time in ref_times:
                # nearest hand measurement
                i = (self.hand_measurements["datetime"] - date_time).abs().idxmin()
                selected_measurement = self.hand_measurements.loc[i]  # type: ignore[call-overload]

                # nearest logger measurement
                j = (item["datetime"] - selected_measurement["datetime"]).abs().idxmin()
                logger_measurement = item.loc[j, depth_col]

                offsets.append(
                    selected_measurement[f"{well_name}{ref_suffix}"] - logger_measurement
                )

            if len(offsets) == 1:
                item[output_col] = item[depth_col] + offsets[0]
            else:
                t     = item["datetime"].astype(np.int64)
                t_ref = pd.Series(ref_times).astype(np.int64)
                item[output_col] = item[depth_col] + np.interp(t, t_ref, offsets)

    # ------------------------------------------------------------------
    # Time-series plots
    # ------------------------------------------------------------------

    def plot_logger_series(
            self,
            well: str,
            ax: Optional[Axes] = None,
            col: str = "gw_table",
            **kwargs: Any,
        ) -> Axes:
        """
        Function to plot the logger series of a well.

        :param well:    logger key, e.g. "KB08-02"
        :type well:     str
        :param ax:      axes to plot on (default: None, a new figure)
        :type ax:       matplotlib.axes.Axes
        :param col:     column to plot (default: "gw_table")
        :type col:      str
        :param kwargs:  keyword arguments for ax.plot()
        :type kwargs:   Any

        :return:        axes containing the plot
        :rtype:         matplotlib.axes.Axes

        :raises KeyError: if there is no logger for the well
        """
        if ax is None:
            fig, ax = plt.subplots(figsize=(10, 5))

        if well not in self.loggers.keys():
            raise KeyError(f"No logger data found for well '{well}'.")

        metadata = self._require_metadata()
        well_name = _base_well_name(well)

        df = self.loggers[well]
        ax.plot(
                df["datetime"],
                df[col],
                label = f"{well_name} ({metadata[well_name]['OKR']:.2f} m ü.M.)",
                **kwargs
            )

        return ax

    def plot_hand_measurements(
            self,
            well: str,
            ax: Optional[Axes] = None,
            datetime: Optional[DateLike] = None,
            **kwargs: Any,
        ) -> Axes:
        """
        Function to plot the hand measurements of a well.

        :param well:        well name, e.g. "KB08-02"
        :type well:         str
        :param ax:          axes to plot on (default: None, a new figure)
        :type ax:           matplotlib.axes.Axes
        :param datetime:    if given, only the measurement closest to this time is plotted (default: None)
        :type datetime:     str, datetime.datetime, pandas.Timestamp
        :param kwargs:      keyword arguments for ax.scatter()
        :type kwargs:       Any

        :return:            axes containing the plot
        :rtype:             matplotlib.axes.Axes

        :raises ValueError: if the hand measurements are not loaded
        :raises KeyError:   if the well is unknown
        """
        if ax is None:
            fig, ax = plt.subplots(figsize=(10, 5))

        if self.hand_measurements is None:
            raise ValueError("Hand measurements not loaded.")

        metadata = self._require_metadata()
        if well not in metadata.keys():
            raise KeyError(f"No metadata found for well '{well}'.")

        df = self.hand_measurements
        if datetime is not None:
            i = (df["datetime"] - pd.to_datetime(datetime, dayfirst=True)).abs().idxmin()
            df = df.loc[[i]]

        ax.scatter(
                df["datetime"],
                df[f"{well}_kote"],
                label = f"{well} ({metadata[well]['OKR']:.2f} m ü.M.)",
                **kwargs
            )

        return ax

    # ------------------------------------------------------------------
    # Maps: surfaces and isohypses (via jaeckpy.Maps)
    # ------------------------------------------------------------------

    def to_points(
            self,
            when: Union[DateLike, Literal["Minimum", "Mittelwert", "Median", "Maximum"]],
            source: Literal["auto", "logger", "hand"] = "auto",
            tolerance: Optional[str] = "3D",
            wells: Optional[Sequence[str]] = None,
            logger_col: str = "gw_table",
            verbose: bool = True,
        ) -> pd.DataFrame:
        """
        Function to get the water levels of all wells at one moment as a points table
        (x, y, z, label, date, source) for jaeckpy.Maps.

        :param when:        date/time, e.g. "14.07.2017 10:00"; per well the nearest measurement is used.
                            Alternatively "Minimum", "Mittelwert", "Median" or "Maximum" for the
                            statistics in the hand-measurement sheet.
        :type when:         str, datetime.datetime, pandas.Timestamp
        :param source:      "logger" for the corrected logger series (run :meth:`correct_depth` first),
                            "hand" for the hand measurements, "auto" for the logger where available,
                            else the hand measurement (default: "auto")
        :type source:       str
        :param tolerance:   maximum time between `when` and the measurement used, e.g. "1D" or "6h";
                            None for no limit (default: "3D")
        :type tolerance:    str
        :param wells:       subset of wells (default: None, all wells)
        :type wells:        list of str
        :param logger_col:  logger column with the corrected level (default: "gw_table")
        :type logger_col:   str
        :param verbose:     whether to print which value each well gets (default: True)
        :type verbose:      bool

        :return:            points table with columns x, y, z, label, date, source
        :rtype:             pandas.DataFrame
        """
        from .. import maps as _maps
        return _maps.points_from_gwdata(
            self,
            when,
            source = source,
            tolerance = tolerance,
            wells = wells,
            logger_col = logger_col,
            well_of_key = _base_well_name,
            verbose = verbose,
        )

    def fit_surface(
            self,
            when: Union[DateLike, Literal["Minimum", "Mittelwert", "Median", "Maximum"]],
            method: Literal["plane", "rbf"] = "plane",
            source: Literal["auto", "logger", "hand"] = "auto",
            tolerance: Optional[str] = "3D",
            wells: Optional[Sequence[str]] = None,
            **rbf_kwargs: Any,
        ) -> maps.Surface:
        """
        Function to fit the groundwater table at one moment (see :meth:`to_points`).

        :param when:        date/time or "Minimum"/"Mittelwert"/"Median"/"Maximum"
        :type when:         str, datetime.datetime, pandas.Timestamp
        :param method:      "plane" for a least-squares plane, "rbf" for scipy's RBFInterpolator
                            (default: "plane")
        :type method:       str
        :param source:      "auto", "logger" or "hand" (default: "auto")
        :type source:       str
        :param tolerance:   maximum time between `when` and the measurement used (default: "3D")
        :type tolerance:    str
        :param wells:       subset of wells (default: None, all wells)
        :type wells:        list of str
        :param rbf_kwargs:  keyword arguments for scipy.interpolate.RBFInterpolator, e.g. kernel,
                            degree, smoothing, epsilon (method="rbf" only)
        :type rbf_kwargs:   Any

        :return:            fitted surface; call it as surface(x, y), see surface.summary() and surface.dip()
        :rtype:             jaeckpy.Maps.Surface
        """
        from .. import maps as _maps
        points = self.to_points(when, source=source, tolerance=tolerance, wells=wells)
        return _maps.fit_surface(points, method, **rbf_kwargs)

    def plot_isohypsen_map(
            self,
            when: Union[DateLike, Literal["Minimum", "Mittelwert", "Median", "Maximum"]],
            method: Optional[Literal["plane", "rbf"]] = "rbf",
            source: Literal["auto", "logger", "hand"] = "auto",
            tolerance: Optional[str] = "3D",
            wells: Optional[Sequence[str]] = None,
            scale: int = 2500,
            pad: Union[float, Tuple[float, float, float, float]] = (15, 60, 15, 25),
            backgrounds: Sequence[Union[str, maps.Background]] = ("cadastral", "gw_zh"),
            interval: float = 1.0,
            title: Union[str, bool] = True,
            save: Optional[PathLike] = None,
            isohypse_kwargs: Optional[Dict[str, Any]] = None,
            point_kwargs: Optional[Dict[str, Any]] = None,
            **rbf_kwargs: Any,
        ) -> Tuple[maps.MapPlot, Optional[maps.Surface]]:
        """
        Function to make a true-to-scale map of the groundwater table at one moment:
        WMS backgrounds, isohypses of the fitted surface, labelled wells, legend and scale.

        :param when:            date/time or "Minimum"/"Mittelwert"/"Median"/"Maximum" (see :meth:`to_points`)
        :type when:             str, datetime.datetime, pandas.Timestamp
        :param method:          "rbf", "plane", or None to draw the wells only (default: "rbf")
        :type method:           str
        :param source:          "auto", "logger" or "hand" (default: "auto")
        :type source:           str
        :param tolerance:       maximum time between `when` and the measurement used (default: "3D")
        :type tolerance:        str
        :param wells:           subset of wells (default: None, all wells)
        :type wells:            list of str
        :param scale:           map scale denominator, print at 100 % (default: 2500)
        :type scale:            int
        :param pad:             margin around the wells in m, one value or (left, right, bottom, top)
                                (default: (15, 60, 15, 25), room for the labels)
        :type pad:              float, tuple of float
        :param backgrounds:     jaeckpy.Maps.BACKGROUNDS presets ("cadastral", "gw_zh", "gw_zh_isohypsen",
                                "orthophoto", "lk25") or Background objects; () for none
                                (default: ("cadastral", "gw_zh"))
        :type backgrounds:      list of str, jaeckpy.Maps.Background
        :param interval:        isohypse spacing in m (default: 1.0)
        :type interval:         float
        :param title:           True for an automatic title, False for none, or a text (default: True)
        :type title:            bool, str
        :param save:            file to save to, e.g. "map.pdf" or "map.svg" (default: None)
        :type save:             str, pathlib.Path
        :param isohypse_kwargs: keyword arguments for jaeckpy.Maps.MapPlot.plot_isohypses,
                                e.g. dict(color="r", linestyle="--") (default: None)
        :type isohypse_kwargs:  dict
        :param point_kwargs:    keyword arguments for jaeckpy.Maps.MapPlot.plot_points (default: None)
        :type point_kwargs:     dict
        :param rbf_kwargs:      keyword arguments for scipy.interpolate.RBFInterpolator,
                                e.g. kernel="linear", smoothing=0.1 (method="rbf" only)
        :type rbf_kwargs:       Any

        :return:                map (``.fig``, ``.ax``, ``.save()``) and fitted surface
        :rtype:                 tuple of (jaeckpy.Maps.MapPlot, jaeckpy.Maps.Surface)
        """
        from .. import maps as _maps
        points = self.to_points(when, source=source, tolerance=tolerance, wells=wells)

        if title is True:
            when_text = when if isinstance(when, str) else pd.Timestamp(when).strftime("%d.%m.%Y %H:%M")
            title = f"Grundwasserspiegel {when_text}" + (f" ({method})" if method else "")

        return _maps.isohypsen_map(
            points,
            method = method,
            scale = scale,
            pad = pad,
            backgrounds = backgrounds,
            interval = interval,
            title = title or None,
            save = save,
            isohypse_kwargs = isohypse_kwargs,
            point_kwargs = point_kwargs,
            **rbf_kwargs,
        )

    def plot_well_map(
            self,
            wells: Optional[Sequence[str]] = None,
            scale: int = 2500,
            pad: Union[float, Tuple[float, float, float, float]] = (15, 60, 15, 25),
            backgrounds: Sequence[Union[str, maps.Background]] = ("cadastral",),
            save: Optional[PathLike] = None,
        ) -> maps.MapPlot:
        """
        Function to make a true-to-scale site plan of the wells (name and OKR).

        :param wells:       subset of wells (default: None, all wells)
        :type wells:        list of str
        :param scale:       map scale denominator (default: 2500)
        :type scale:        int
        :param pad:         margin around the wells in m (default: (15, 60, 15, 25))
        :type pad:          float, tuple of float
        :param backgrounds: WMS backgrounds (default: ("cadastral",))
        :type backgrounds:  list of str, jaeckpy.Maps.Background
        :param save:        file to save to (default: None)
        :type save:         str, pathlib.Path

        :return:            map
        :rtype:             jaeckpy.Maps.MapPlot

        :raises ValueError: if the hand measurements are not loaded
        """
        from .. import maps as _maps
        metadata = self._require_metadata()

        names = list(wells) if wells is not None else self.well_names()
        raw = pd.DataFrame([
            {
                "x": metadata[w]["X"],
                "y": metadata[w]["Y"],
                "z": metadata[w]["OKR"] if metadata[w]["OKR"] is not None else np.nan,
                "label": w,
            }
            for w in names
        ])
        points = _maps.prepare_points(raw.fillna({"z": 0.0}), x="x", y="y", z="z", label="label", verbose=False)

        map_plot, _ = _maps.isohypsen_map(
            points,
            method = None,
            scale = scale,
            pad = pad,
            backgrounds = backgrounds,
            save = save,
            point_kwargs = dict(
                label = lambda row: f"{row['label']}\nOKR {row['z']:.2f} m ü.M.",
                legend_label = "Messstelle",
            ),
        )
        return map_plot

    # ------------------------------------------------------------------
    # Inspection helpers
    # ------------------------------------------------------------------

    def summary(self) -> None:
        """
        Function to print a concise overview of the loaded data.
        """
        print("=== GroundwaterData summary ===")

        if self.metadata:
            print(f"\nHand measurements – {len(self.metadata)} well(s):")
            for name, meta in self.metadata.items():
                n = meta["Statistik"]["Anzahl"]
                print(f"  {name:20s}  OKT={meta['OKT']}  OKR={meta['OKR']}  n={n}")
        else:
            print("\nHand measurements : not loaded")

        if self.hand_measurements is not None:
            print(f"\nMeasurement rows  : {len(self.hand_measurements)}")
            t = self.hand_measurements["datetime"]
            print(f"  Period          : {t.min()}  →  {t.max()}")

        if self.loggers:
            print(f"\nLogger series ({len(self.loggers)}):")
            for key, df in self.loggers.items():
                corrected = "gw_table" in df.columns
                print(f"  {key:20s}  rows={len(df):6d}  corrected={corrected}")
        else:
            print("\nLoggers           : none loaded")

    def well_names(self) -> List[str]:
        """
        Function to get the well names from the hand-measurement metadata.

        :return:    well names (empty if not loaded)
        :rtype:     list of str
        """
        if self.metadata is None:
            return []
        return list(self.metadata.keys())

    def get_logger(
            self,
            well: str,
        ) -> pd.DataFrame:
        """
        Function to get the logger table of a well.

        :param well:        logger key, e.g. "KB08-02"
        :type well:         str

        :return:            logger time series
        :rtype:             pandas.DataFrame

        :raises KeyError:   if there is no logger for the well, listing the available keys
        """
        if well not in self.loggers:
            available = list(self.loggers.keys())
            raise KeyError(f"No logger found for '{well}'. Available: {available}")
        return self.loggers[well]

    def _require_metadata(self) -> Dict[str, WellMetadata]:
        """
        Function to get the metadata, with a clear error if the hand measurements are not loaded.

        :return:            metadata per well
        :rtype:             dict

        :raises ValueError: if the hand measurements are not loaded
        """
        if self.metadata is None:
            raise ValueError("Hand measurements not loaded. Call load_hand_measurements() first.")
        return self.metadata

    def __repr__(self) -> str:
        wells     = len(self.metadata) if self.metadata else 0
        loggers   = len(self.loggers)
        hm_rows   = len(self.hand_measurements) if self.hand_measurements is not None else 0
        return (
            f"GroundwaterData("
            f"wells={wells}, "
            f"hand_measurement_rows={hm_rows}, "
            f"loggers={loggers})"
        )
