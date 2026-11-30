"""
Grundwassermessungen aus Excel-Dateien im Jäckli-Format laden, korrigieren, darstellen und als Isohypsenkarte zeichnen.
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
    Sucht die Messstellen in der Namenszeile (Zeile 8) des Handmessungs-Blatts.

    :param name_row:    Zeile mit den Messstellennamen
    :type name_row:     list

    :return:            Namen, Spalten der Koten, Spalten der Abstiche
    :rtype:             tuple of (list of str, list of int, list of int)

    :raises ValueError: wenn keine Messstellen gefunden werden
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
    Liest den Kopf des Handmessungs-Blatts pro Messstelle (Koordinaten, OKT, OKR, Statistik, ...).

    :param all_rows:    alle Zeilen des Blatts
    :type all_rows:     list of list
    :param well_names:  Namen der Messstellen
    :type well_names:   list of str
    :param kote_cols:   Spalten der Messstellen
    :type kote_cols:    list of int

    :return:            Metadaten pro Messstelle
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
    Erstellt eine Tabelle der Handmessungen: eine Zeile pro Messdatum mit datetime,
    Witterung, Visum sowie {Messstelle}_kote und {Messstelle}_abstich.

    :param all_rows:        alle Zeilen des Blatts
    :type all_rows:         list of list
    :param well_names:      Namen der Messstellen
    :type well_names:       list of str
    :param kote_cols:       Spalten der Koten
    :type kote_cols:        list of int
    :param abstich_cols:    Spalten der Abstiche
    :type abstich_cols:     list of int

    :return:                Handmessungen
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
    Grundwassermessungen aus Excel-Dateien im Jäckli-Format.

    Ablauf:

    1.  Objekt erstellen (optional direkt mit der Handmessungs-Datei).
    2.  Loggerdaten laden mit :meth:`load_loggers`.
    3.  Logger auf die Handmessungen eichen mit :meth:`correct_depth`.
    4.  Auswerten mit den Attributen, :meth:`summary` und den Grafik-Methoden,
        z.B. einer massstäblichen Isohypsenkarte mit :meth:`plot_isohypsen_map`.

    Attribute:

    - ``metadata``: Kopfdaten pro Messstelle (Koordinaten, OKT, OKR, Statistik, ...)
    - ``hand_measurements``: Handmessungen (Kote und Abstich pro Messstelle)
    - ``loggers``: Logger-Zeitreihen pro Logger, z.B. ``"KB08-02"`` oder ``"KB08-02_a"``

    :param handmessungen_file:  Excel-Datei mit den Handmessungen; kann auch später mit
                                :meth:`load_hand_measurements` geladen werden (Standard: None)
    :type handmessungen_file:   str, pathlib.Path
    :param sheet:               Tabellenblatt (Standard: "Abstichmessungen")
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
        Liest die Handmessungen und Kopfdaten aus einer Jäckli-Excel-Datei.

        :param filepath:    Excel-Datei (.xlsx)
        :type filepath:     str, pathlib.Path
        :param sheet:       Tabellenblatt (Standard: "Abstichmessungen")
        :type sheet:        str

        :return:            self (für Verkettung)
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
        Lädt Logger-Exporte (.xlsx) aus einem Ordner. Gibt es mehrere Dateien pro Messstelle,
        erhalten sie die Namen ``<Messstelle>_a``, ``<Messstelle>_b``, ...

        :param directory:           Ordner mit den Logger-Dateien
        :type directory:            str, pathlib.Path
        :param filenames:           Teile der Dateinamen, z.B. ["KB08-02", "KB09-01"]
        :type filenames:            list of str
        :param read_excel_kwargs:   weitere Argumente für pandas.read_excel (header ist fix 1)
        :type read_excel_kwargs:    Any

        :return:                    self (für Verkettung)
        :rtype:                     GroundwaterData

        :raises FileNotFoundError:  wenn der Ordner oder eine Datei fehlt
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
        Eicht die Loggerdaten auf die Handmessungen (Kote in m ü.M.) und schreibt das Resultat
        in eine neue Spalte.

        - Ein Zeitpunkt: konstante Verschiebung der ganzen Zeitreihe.
        - Mehrere Zeitpunkte: Verschiebung linear dazwischen interpoliert, davor und danach konstant.

        Pro Zeitpunkt wird die nächstgelegene Handmessung und der nächstgelegene Loggerwert
        verwendet; die Zeiten müssen also nicht exakt übereinstimmen.

        :param date_times:  Eichzeitpunkt(e)
        :type date_times:   str, datetime.datetime, pandas.Timestamp, list
        :param depth_col:   Spalte mit den Rohwerten des Loggers (Standard: "depth")
        :type depth_col:    str
        :param ref_suffix:  Endung der Kote-Spalten der Handmessungen (Standard: "_kote")
        :type ref_suffix:   str
        :param output_col:  neue Spalte mit dem Grundwasserspiegel (Standard: "gw_table")
        :type output_col:   str

        :raises ValueError: wenn die Handmessungen nicht geladen sind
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
        Zeichnet die Logger-Zeitreihe einer Messstelle.

        :param well:        Logger, z.B. "KB08-02" oder "KB08-02_a"
        :type well:         str
        :param ax:          Achse (Standard: None, neue Figur)
        :type ax:           matplotlib.axes.Axes
        :param col:         Spalte (Standard: "gw_table")
        :type col:          str
        :param kwargs:      weitere Argumente für ax.plot()
        :type kwargs:       Any

        :return:            die Achse
        :rtype:             matplotlib.axes.Axes

        :raises KeyError:   wenn es den Logger nicht gibt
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
        Zeichnet die Handmessungen einer Messstelle als Punkte.

        :param well:        Messstelle, z.B. "KB08-02"
        :type well:         str
        :param ax:          Achse (Standard: None, neue Figur)
        :type ax:           matplotlib.axes.Axes
        :param datetime:    nur die Messung, die diesem Zeitpunkt am nächsten liegt (Standard: alle)
        :type datetime:     str, datetime.datetime, pandas.Timestamp
        :param kwargs:      weitere Argumente für ax.scatter()
        :type kwargs:       Any

        :return:            die Achse
        :rtype:             matplotlib.axes.Axes

        :raises ValueError: wenn die Handmessungen nicht geladen sind
        :raises KeyError:   wenn es die Messstelle nicht gibt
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
        Gibt den Grundwasserspiegel aller Messstellen zu einem Zeitpunkt als Punkttabelle
        (x, y, z, label, date, source) zurück, z.B. für eine Isohypsenkarte.

        :param when:        Zeitpunkt, z.B. "14.07.2017 10:00" (pro Messstelle gilt die nächstgelegene
                            Messung), oder "Minimum", "Mittelwert", "Median", "Maximum" für die
                            Statistik im Handmessungs-Blatt
        :type when:         str, datetime.datetime, pandas.Timestamp
        :param source:      "logger" (korrigierte Loggerdaten), "hand" (Handmessungen) oder "auto"
                            (Logger falls vorhanden, sonst Handmessung) (Standard: "auto")
        :type source:       str
        :param tolerance:   maximaler zeitlicher Abstand zur Messung, z.B. "1D" oder "6h";
                            None = beliebig (Standard: "3D")
        :type tolerance:    str
        :param wells:       nur diese Messstellen (Standard: alle)
        :type wells:        list of str
        :param logger_col:  Logger-Spalte mit dem korrigierten Wasserspiegel (Standard: "gw_table")
        :type logger_col:   str
        :param verbose:     ausgeben, welcher Wert pro Messstelle verwendet wird (Standard: True)
        :type verbose:      bool

        :return:            Punkttabelle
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
        Interpoliert den Grundwasserspiegel zu einem Zeitpunkt als Fläche (siehe :meth:`to_points`).

        :param when:        Zeitpunkt, z.B. "14.07.2017 10:00" (pro Messstelle gilt die nächstgelegene
                            Messung), oder "Minimum", "Mittelwert", "Median", "Maximum" für die
                            Statistik im Handmessungs-Blatt
        :type when:         str, datetime.datetime, pandas.Timestamp
        :param source:      "logger" (korrigierte Loggerdaten), "hand" (Handmessungen) oder "auto"
                            (Logger falls vorhanden, sonst Handmessung) (Standard: "auto")
        :type source:       str
        :param tolerance:   maximaler zeitlicher Abstand zur Messung, z.B. "1D" oder "6h";
                            None = beliebig (Standard: "3D")
        :type tolerance:    str
        :param wells:       nur diese Messstellen (Standard: alle)
        :type wells:        list of str
        :param method:      "plane" (Ausgleichsebene) oder "rbf" (Spline durch alle Punkte) (Standard: "plane")
        :type method:       str
        :param rbf_kwargs:  weitere Argumente für scipy RBFInterpolator, z.B. kernel, smoothing
        :type rbf_kwargs:   Any

        :return:            Fläche; ``surface(x, y)`` gibt die Kote, ``surface.dip()`` die Fliessrichtung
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
        Zeichnet eine massstäbliche Karte des Grundwasserspiegels zu einem Zeitpunkt:
        WMS-Hintergründe, Isohypsen, beschriftete Messstellen, Legende und Massstab.

        :param when:        Zeitpunkt, z.B. "14.07.2017 10:00" (pro Messstelle gilt die nächstgelegene
                            Messung), oder "Minimum", "Mittelwert", "Median", "Maximum" für die
                            Statistik im Handmessungs-Blatt
        :type when:         str, datetime.datetime, pandas.Timestamp
        :param source:      "logger" (korrigierte Loggerdaten), "hand" (Handmessungen) oder "auto"
                            (Logger falls vorhanden, sonst Handmessung) (Standard: "auto")
        :type source:       str
        :param tolerance:   maximaler zeitlicher Abstand zur Messung, z.B. "1D" oder "6h";
                            None = beliebig (Standard: "3D")
        :type tolerance:    str
        :param wells:       nur diese Messstellen (Standard: alle)
        :type wells:        list of str
        :param method:          "rbf", "plane", oder None für nur die Messstellen (Standard: "rbf")
        :type method:           str
        :param scale:           Massstab 1:scale, Ausdruck in 100 % (Standard: 2500)
        :type scale:            int
        :param pad:             Rand um die Messstellen in m, ein Wert oder (links, rechts, unten, oben)
                                (Standard: Platz für die Beschriftungen)
        :type pad:              float, tuple of float
        :param backgrounds:     Hintergründe, z.B. "cadastral", "gw_zh", "orthophoto"; () für keine
                                (Standard: ("cadastral", "gw_zh"))
        :type backgrounds:      list of str
        :param interval:        Äquidistanz der Isohypsen in m (Standard: 1.0)
        :type interval:         float
        :param title:           True = automatischer Titel, False = keiner, oder eigener Text (Standard: True)
        :type title:            bool, str
        :param save:            Datei zum Speichern, z.B. "karte.pdf" (Standard: None)
        :type save:             str, pathlib.Path
        :param isohypse_kwargs: Darstellung der Isohypsen, z.B. dict(color="r", linestyle="--")
        :type isohypse_kwargs:  dict
        :param point_kwargs:    Darstellung der Messstellen
        :type point_kwargs:     dict
        :param rbf_kwargs:      weitere Argumente für scipy RBFInterpolator (nur method="rbf")
        :type rbf_kwargs:       Any

        :return:                Karte (``.fig``, ``.ax``, ``.save()``) und Fläche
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
        Zeichnet einen massstäblichen Situationsplan der Messstellen (Name und OKR).

        :param wells:       nur diese Messstellen (Standard: alle)
        :type wells:        list of str
        :param scale:       Massstab 1:scale (Standard: 2500)
        :type scale:        int
        :param pad:         Rand um die Messstellen in m (Standard: Platz für die Beschriftungen)
        :type pad:          float, tuple of float
        :param backgrounds: Hintergründe (Standard: ("cadastral",))
        :type backgrounds:  list of str
        :param save:        Datei zum Speichern (Standard: None)
        :type save:         str, pathlib.Path

        :return:            Karte
        :rtype:             jaeckpy.Maps.MapPlot

        :raises ValueError: wenn die Handmessungen nicht geladen sind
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
        Gibt eine Übersicht der geladenen Daten aus.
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
        Gibt die Namen der Messstellen zurück.

        :return:    Namen (leer, wenn nichts geladen ist)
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
        Gibt die Logger-Zeitreihe zurück.

        :param well:        Logger, z.B. "KB08-02"
        :type well:         str

        :return:            Zeitreihe
        :rtype:             pandas.DataFrame

        :raises KeyError:   wenn es den Logger nicht gibt (mit Liste der vorhandenen)
        """
        if well not in self.loggers:
            available = list(self.loggers.keys())
            raise KeyError(f"No logger found for '{well}'. Available: {available}")
        return self.loggers[well]

    def _require_metadata(self) -> Dict[str, WellMetadata]:
        """
        Gibt die Kopfdaten zurück, mit verständlicher Fehlermeldung, falls nichts geladen ist.

        :return:            Kopfdaten pro Messstelle
        :rtype:             dict

        :raises ValueError: wenn die Handmessungen nicht geladen sind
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
