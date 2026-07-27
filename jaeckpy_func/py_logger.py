"""
groundwater_data.py
===================
High-level class for loading, correcting, and inspecting groundwater
monitoring data from Jaeckli-format Excel files.
"""

from __future__ import annotations

import string
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from utils import (
    safe                       as _safe,
    to_datetime                as _to_datetime,
    load_sheet                 as _load_sheet,
    extract_code_from_filename as _extract_code_from_filename,
    base_well_name             as _base_well_name,
)


# ---------------------------------------------------------------------------
# GWSP sheet layout constants
# ---------------------------------------------------------------------------

_GWSP_ROWS = dict(
    well_names=8  - 1, okt=9  - 1, okr=10 - 1, x=11 - 1, y=12 - 1,
    durchmesser=13 - 1, ueberstand=14 - 1, tiefe=15 - 1,
    wassersaeule=16 - 1, logger=17 - 1,
    minimum=19 - 1, mittelwert=20 - 1, median=21 - 1,
    maximum=22 - 1, schwankung=23 - 1, anzahl=24 - 1,
    data_start=26 - 1,
)

_GWSP_COLS = dict(datum=0, uhrzeit=1, witterung=2, visum=3, wells_start=4)


def _gwsp_discover_wells(name_row):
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


def _gwsp_build_metadata(all_rows, well_names, kote_cols):
    def vals(row_key, numeric=True):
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


def _gwsp_build_dataframe(all_rows, well_names, kote_cols, abstich_cols):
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
    Container for groundwater monitoring data from Jaeckli-format Excel files.

    Workflow
    --------
    1. Instantiate (optionally pass a hand-measurement file straight away).
    2. Load logger time series with :meth:`load_loggers`.
    3. Apply depth correction with :meth:`correct_depth`.
    4. Inspect results via attributes and :meth:`summary`.

    Attributes
    ----------
    metadata : dict | None
        Per-well header info parsed from the hand-measurement sheet.
    hand_measurements : pd.DataFrame | None
        Tidy DataFrame of hand measurements (kote + abstich per well).
    loggers : dict[str, pd.DataFrame]
        Logger time series keyed by well code (e.g. ``"KB08-02"``).
    """

    def __init__(
        self,
        handmessungen_file: str | None = None,
        sheet: str = "Abstichmessungen",
    ):
        """
        Parameters
        ----------
        handmessungen_file : str, optional
            Path to the hand-measurement Excel file. Can also be loaded
            later with :meth:`load_hand_measurements`.
        sheet : str
            Sheet name inside the file (default: ``"Abstichmessungen"``).
        """
        self.metadata: dict | None = None
        self.hand_measurements: pd.DataFrame | None = None
        self.loggers: dict[str, pd.DataFrame] = {}

        if handmessungen_file is not None:
            self.load_hand_measurements(handmessungen_file, sheet)

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def load_hand_measurements(
        self,
        filepath: str,
        sheet: str = "Abstichmessungen",
    ) -> "GroundwaterData":
        """
        Parse hand-measurement data from a Jaeckli Excel file.

        Parameters
        ----------
        filepath : str
            Path to the .xlsx file.
        sheet : str
            Sheet name (default: ``"Abstichmessungen"``).

        Returns
        -------
        self  (for method chaining)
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
        directory: str,
        filenames: list[str],
        **read_excel_kwargs,
    ) -> "GroundwaterData":
        """
        Load logger Excel files from a directory.

        Parameters
        ----------
        directory : str
            Folder containing the ``.xlsx`` logger files.
        filenames : list[str]
            Filename fragments to match, e.g. ``["KB08-02", "KB09-01"]``.
        **read_excel_kwargs
            Passed directly to ``pandas.read_excel()``.

        Returns
        -------
        self  (for method chaining)
        """
        directory_path = Path(directory)
        if not directory_path.exists():
            raise FileNotFoundError(f"Directory not found: {directory}")

        available_files = list(directory_path.glob("*.xlsx"))
        grouped: dict[str, list[Path]] = defaultdict(list)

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
        ref_indices=None,
        ref_times=None,
        obs_wells: list[str] | None = None,
        depth_col: str = "depth",
        ref_suffix: str = "_kote",
        output_col: str = "gw_table",
    ) -> "GroundwaterData":
        """
        Apply a constant or piecewise-linear depth correction to logger data
        using hand-measurement reference points.

        One reference point  → constant offset applied across the whole series.
        Multiple references  → offset is linearly interpolated over time.

        Parameters
        ----------
        ref_indices : int | list[int], optional
            Row index/indices into :attr:`hand_measurements` to use as references.
        ref_times : str | list[str], optional
            Datetime strings matching rows in :attr:`hand_measurements`.
            Mutually exclusive with *ref_indices*.
        obs_wells : list[str], optional
            Subset of logger keys to correct. Defaults to all loaded loggers.
        depth_col : str
            Column in the logger DataFrames holding raw depth values.
        ref_suffix : str
            Suffix appended to the base well name to find the kote column
            in :attr:`hand_measurements` (default: ``"_kote"``).
        output_col : str
            Name of the new corrected column written into each logger DataFrame.

        Returns
        -------
        self  (for method chaining)

        Raises
        ------
        ValueError
            If neither *ref_indices* nor *ref_times* is provided, or if
            :attr:`hand_measurements` has not been loaded yet.
        """
        if self.hand_measurements is None:
            raise ValueError(
                "Hand measurements not loaded. Call load_hand_measurements() first."
            )
        if ref_indices is None and ref_times is None:
            raise ValueError("Provide ref_indices or ref_times.")

        # normalise inputs
        if ref_indices is not None and not isinstance(ref_indices, (list, tuple, np.ndarray)):
            ref_indices = [ref_indices]
        if ref_times is not None and not isinstance(ref_times, (list, tuple, pd.DatetimeIndex)):
            ref_times = [ref_times]

        wells = obs_wells or list(self.loggers.keys())
        wells_grouped: dict[str, list[str]] = {}
        for w in wells:
            base = _base_well_name(w)
            wells_grouped.setdefault(base, []).append(w)

        refs = self.hand_measurements.copy()
        refs["datetime"] = pd.to_datetime(refs["datetime"])
        refs = refs.sort_values("datetime")

        if ref_indices is not None:
            refs_sel = refs.iloc[list(ref_indices)].copy()
        else:
            ref_times = pd.to_datetime(ref_times, dayfirst=True, errors="coerce")
            refs_sel = refs[refs["datetime"].isin(ref_times)].copy()

        if refs_sel.empty:
            return self

        for base_well, series_list in wells_grouped.items():
            ref_col = f"{base_well}{ref_suffix}"
            if ref_col not in refs.columns:
                continue

            offsets = []
            for _, r in refs_sel.iterrows():
                t_ref    = pd.to_datetime(r["datetime"])
                true_val = r[ref_col]

                if pd.isna(true_val):
                    offsets.append(np.nan)
                    continue

                measured_values = []
                for series in series_list:
                    df = self.loggers.get(series)
                    if df is None or df.empty:
                        continue
                    df = df.copy()
                    df["datetime"] = pd.to_datetime(df["datetime"])
                    df = df.sort_values("datetime")
                    x = df["datetime"].astype(np.int64).values
                    y = df[depth_col].astype(float).values
                    if len(x):
                        t_ref_ns = t_ref.value

                        if x[0] <= t_ref_ns <= x[-1]:
                            # Reference inside → interpolate
                            val = np.interp(t_ref_ns, x, y)
                        else:
                            # Reference outside → nearest neighbour
                            idx = np.argmin(np.abs(x - t_ref_ns))
                            val = y[idx]

                        measured_values.append(val)

                offsets.append(true_val - np.mean(measured_values) if measured_values else np.nan)

            refs_local = (
                pd.DataFrame({"datetime": refs_sel["datetime"].values, "offset": offsets})
                .dropna()
                .sort_values("datetime")
            )
            if refs_local.empty:
                continue

            for series in series_list:
                df = self.loggers.get(series)
                if df is None or df.empty:
                    continue
                df = df.copy()
                df["datetime"] = pd.to_datetime(df["datetime"])
                df = df.sort_values("datetime")

                if len(refs_local) == 1:
                    df[output_col] = df[depth_col] + float(refs_local["offset"].iloc[0])
                else:
                    df["offset"] = np.interp(
                        df["datetime"].astype(np.int64),
                        refs_local["datetime"].astype(np.int64),
                        refs_local["offset"].values,
                    )
                    df[output_col] = df[depth_col] + df["offset"]

                self.loggers[series] = df

        return self

    # ------------------------------------------------------------------
    # Inspection helpers
    # ------------------------------------------------------------------

    def summary(self) -> None:
        """Print a concise overview of loaded data."""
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

    def well_names(self) -> list[str]:
        """Return the list of well names from the hand-measurement metadata."""
        if self.metadata is None:
            return []
        return list(self.metadata.keys())

    def get_logger(self, well: str) -> pd.DataFrame:
        """
        Return the logger DataFrame for *well*.

        Raises ``KeyError`` with a helpful message if the key is absent.
        """
        if well not in self.loggers:
            available = list(self.loggers.keys())
            raise KeyError(f"No logger found for '{well}'. Available: {available}")
        return self.loggers[well]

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
