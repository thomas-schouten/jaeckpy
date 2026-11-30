"""
jfunc.py
================
Functions to handle Jaeckli templates
"""
 
import datetime
from pathlib import Path
import re
import string
from collections import defaultdict
import numpy as np
import pandas as pd
from openpyxl import load_workbook
 
# ===========================================================================
# Shared utilities
# ===========================================================================
 
def _safe(value, numeric: bool = True):
    """
    Return *value* if it looks usable, else None.
 
    Parameters
    ----------
    value   : any cell value returned by openpyxl
    numeric : if True (default) reject non-numeric values
    """
    if value is None:
        return None
    if isinstance(value, str) and value.startswith("#"):
        return None          # Excel error strings: #DIV/0!, #REF!, …
    if numeric and not isinstance(value, (int, float)):
        return None
    return value
 
 
def _to_datetime(date_val, time_val) -> datetime.datetime | None:
    """
    Merge an openpyxl date cell and a separate time cell into one datetime.
 
    Handles the three time representations openpyxl may return:
      - datetime.time  (modern xlsx)
      - str            (" 14:30:00" — legacy text cell)
      - None           (date only)
    """
    if date_val is None:
        return None
    if not isinstance(date_val, (datetime.datetime, datetime.date)):
        return None
 
    base = (date_val if isinstance(date_val, datetime.datetime)
            else datetime.datetime.combine(date_val, datetime.time()))
 
    if isinstance(time_val, datetime.time):
        return base.replace(hour=time_val.hour, minute=time_val.minute,
                            second=time_val.second)
    if isinstance(time_val, str):
        for fmt in ("%H:%M:%S", "%H:%M"):
            try:
                t = datetime.datetime.strptime(time_val.strip(), fmt).time()
                return base.replace(hour=t.hour, minute=t.minute, second=t.second)
            except ValueError:
                continue
    return base
 
 
def _load_sheet(filepath: str, sheet: str) -> list[tuple]:
    """Open *filepath* with cached formula results and return all rows as a list."""
    wb = load_workbook(filepath, data_only=True, read_only=True)
    ws = wb[sheet]
    return list(ws.iter_rows(values_only=True))


def extract_code_from_filename(filename: str) -> str:
    """
    Extract the leading code from a filename.

    Expected filename format:
        <CODE>_something.xlsx

    Example
    -------
    >>> extract_code_from_filename("KB08-02_Siemens.xlsx")
    'KB08-02'
    """

    match = re.match(r"([^_]+)", Path(filename).stem)

    if not match:
        raise ValueError(
            f"Could not extract code from filename: {filename}"
        )

    return match.group(1)


def _base_well_name(name: str) -> str:
    """
    Removes time-series suffixes like _a, _b, _1, etc.
    Keeps only physical well identity.
    """
    return re.sub(r"_[a-zA-Z0-9]+$", "", name)
 
 
# ===========================================================================
# Parser: Grundwassermessungen – Handmessungen  (sheet "Abstichmessungen")
# ===========================================================================
#
# Sheet layout (Excel row numbers, 1-based):
#
#   Row  8  – Messstelle:  well names starting at column E
#   Row  9  – OKT (Oberkante Terrain)
#   Row 10  – OKR (Oberkante Rohrabschluss)
#   Row 11  – X coordinate
#   Row 12  – Y coordinate
#   Row 13  – Durchmesser (mm)
#   Row 14  – Überstand (m)
#   Row 15  – messbare Tiefe (m)
#   Row 16  – ca. Wassersäule (m)
#   Row 17  – Logger serial
#   Row 19  – Minimum  (statistics block)
#   Row 20  – Mittelwert
#   Row 21  – Median
#   Row 22  – Maximum
#   Row 23  – Schwankung
#   Row 24  – Anzahl
#   Row 26+ – Data rows: Datum | Uhrzeit | Witterung | Visum | kote… | abstich…
#
# Kote columns  = E onward (absolute elevation, computed by formula → data_only=True)
# Abstich cols  = located dynamically: first re-occurrence of well[0] name to the
#                 right of the Kote block (currently column R)
 
_GWSP_ROWS = dict(
    well_names   = 8  - 1,
    okt          = 9  - 1,
    okr          = 10 - 1,
    x            = 11 - 1,
    y            = 12 - 1,
    durchmesser  = 13 - 1,
    ueberstand   = 14 - 1,
    tiefe        = 15 - 1,
    wassersaeule = 16 - 1,
    logger       = 17 - 1,
    minimum      = 19 - 1,
    mittelwert   = 20 - 1,
    median       = 21 - 1,
    maximum      = 22 - 1,
    schwankung   = 23 - 1,
    anzahl       = 24 - 1,
    data_start   = 26 - 1,
)
 
_GWSP_COLS = dict(
    datum       = 0,   # A
    uhrzeit     = 1,   # B
    witterung   = 2,   # C
    visum       = 3,   # D
    wells_start = 4,   # E – first well column (Kote section)
)
 
 
def _gwsp_discover_wells(
    name_row: tuple,
) -> tuple[list[str], list[int], list[int]]:
    """
    Scan the Messstelle row and return:
      well_names      – ordered list of well name strings
      kote_cols       – column indices for the Kote (elevation) block
      abstich_cols    – column indices for the Abstich (raw offset) block
    """
    well_names: list[str] = []
    kote_cols:  list[int] = []
 
    col = _GWSP_COLS["wells_start"]
    while col < len(name_row) and name_row[col] is not None:
        well_names.append(str(name_row[col]))
        kote_cols.append(col)
        col += 1
 
    if not well_names:
        raise ValueError(
            f"No well names found in row {_GWSP_ROWS['well_names'] + 1}, "
            f"column E onward."
        )
 
    # Locate abstich block: first re-occurrence of well_names[0] after the kote block
    abstich_start: int | None = None
    for search_col in range(kote_cols[-1] + 1, len(name_row)):
        if name_row[search_col] == well_names[0]:
            abstich_start = search_col
            break
 
    if abstich_start is None:
        abstich_start = 17   # fallback: column R (0-indexed)
 
    abstich_cols = [abstich_start + i for i in range(len(well_names))]
    return well_names, kote_cols, abstich_cols
 
 
def _gwsp_build_metadata(
    all_rows: list[tuple],
    well_names: list[str],
    kote_cols: list[int],
) -> dict:
    """Extract per-well metadata from the header block."""
 
    def vals(row_key: str, numeric: bool = True) -> list:
        row = all_rows[_GWSP_ROWS[row_key]]
        return [_safe(row[c], numeric=numeric) for c in kote_cols]
 
    okt          = vals("okt")
    okr          = vals("okr")
    x_coords     = vals("x")
    y_coords     = vals("y")
    durchmesser  = vals("durchmesser")
    ueberstand   = vals("ueberstand")
    tiefe        = vals("tiefe")
    wassersaeule = vals("wassersaeule")
    loggers      = vals("logger", numeric=False)
    minimum      = vals("minimum")
    mittelwert   = vals("mittelwert")
    median       = vals("median")
    maximum      = vals("maximum")
    schwankung   = vals("schwankung")
    anzahl       = vals("anzahl")
 
    return {
        name: {
            "OKT":              okt[i],
            "OKR":              okr[i],
            "X":                x_coords[i],
            "Y":                y_coords[i],
            "Durchmesser_mm":   durchmesser[i],
            "Ueberstand_m":     ueberstand[i],
            "messbare_Tiefe_m": tiefe[i],
            "Wassersaeule_m":   wassersaeule[i],
            "Logger":           loggers[i],
            "Statistik": {
                "Minimum":    minimum[i],
                "Mittelwert": mittelwert[i],
                "Median":     median[i],
                "Maximum":    maximum[i],
                "Schwankung": schwankung[i],
                "Anzahl":     anzahl[i],
            },
        }
        for i, name in enumerate(well_names)
    }
 
 
def _gwsp_build_dataframe(
    all_rows: list[tuple],
    well_names: list[str],
    kote_cols: list[int],
    abstich_cols: list[int],
) -> pd.DataFrame:
    """Parse measurement rows into a tidy DataFrame."""
    records = []
 
    for row in all_rows[_GWSP_ROWS["data_start"]:]:
        date_val = row[_GWSP_COLS["datum"]]
        if not isinstance(date_val, (datetime.datetime, datetime.date)):
            continue
 
        record: dict = {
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
    df = df.dropna(subset=kote_columns, how="all").reset_index(drop=True)
 
    # if not df.empty and df["datetime"].notna().all():
    #     df = df.set_index("datetime")
 
    return df
 
 
def parse_gwsp_handmessungen(
    filepath: str,
    sheet: str = "Abstichmessungen",
) -> tuple[dict, pd.DataFrame]:
    """
    Parse a Grundwassermessungen (Handmessungen) Excel file.
 
    Parameters
    ----------
    filepath : str
        Path to the .xlsx file.
    sheet : str
        Sheet name with the hand measurements (default: ``"Abstichmessungen"``).
 
    Returns
    -------
    metadata : dict
        ``{well_name: {OKT, OKR, X, Y, Durchmesser_mm, Ueberstand_m,
        messbare_Tiefe_m, Wassersaeule_m, Logger,
        Statistik: {Minimum, Mittelwert, Median, Maximum, Schwankung, Anzahl}}}``
 
    measurements : pd.DataFrame
        Index   : datetime
        Columns : ``Witterung``, ``Visum``,
                  ``<well>_kote``    – absolute elevation (m ü.M.)
                  ``<well>_abstich`` – raw hand-measured offset (m)
 
        Only rows with at least one valid kote value are kept.
 
    Notes
    -----
    * The number and names of wells are discovered dynamically from row 8.
    * Kote values are read from Excel's cached formula results (``data_only=True``).
    * Abstich columns are located by finding where the well names reappear to
      the right of the kote block, so the layout is flexible.
    """
    all_rows = _load_sheet(filepath, sheet)
 
    well_names, kote_cols, abstich_cols = _gwsp_discover_wells(
        all_rows[_GWSP_ROWS["well_names"]]
    )
    metadata     = _gwsp_build_metadata(all_rows, well_names, kote_cols)
    measurements = _gwsp_build_dataframe(all_rows, well_names, kote_cols, abstich_cols)
 
    return metadata, measurements


def load_logger_data(
    directory: str,
    filenames: list[str],
    **read_excel_kwargs,
) -> dict[str, pd.DataFrame]:
    """
    Load Excel files from a directory into pandas DataFrames and return
    them in a dictionary keyed by the extracted file code.

    The function searches for ``*.xlsx`` files that contain each
    requested filename fragment.

    Example
    -------
    Directory contents:
        KB08-02_Siemens.xlsx
        KB09-01_FOO.xlsx

    >>> dfs = load_dataframes_by_code(
    ...     "./data",
    ...     ["KB08-02", "KB09-01"]
    ... )

    Returns:
        {
            "KB08-02": <DataFrame>,
            "KB09-01": <DataFrame>,
        }

    Parameters
    ----------
    directory : str
        Path to the directory containing the files.

    filenames : list[str]
        List of filename fragments to search for.

        Example:
            ["KB08-02", "KB09-01"]

    **read_excel_kwargs
        Additional keyword arguments passed directly to
        ``pandas.read_excel()``.

    Returns
    -------
    dict[str, pd.DataFrame]
        Dictionary mapping extracted file codes to DataFrames.
    """

    directory_path = Path(directory)

    if not directory_path.exists():
        raise FileNotFoundError(f"Directory not found: {directory}")

    available_files = list(directory_path.glob("*.xlsx"))

    # ------------------------------------------------------------
    # 1. Group files by extracted code
    # ------------------------------------------------------------
    grouped: dict[str, list[Path]] = defaultdict(list)

    for fragment in filenames:
        matches = [p for p in available_files if fragment in p.name]

        if not matches:
            raise FileNotFoundError(
                f"No .xlsx file found containing: {fragment}"
            )

        for filepath in matches:
            code = extract_code_from_filename(filepath.name)
            grouped[code].append(filepath)

    # ------------------------------------------------------------
    # 2. Assign suffixes only if duplicates exist
    # ------------------------------------------------------------
    dataframes: dict[str, pd.DataFrame] = {}

    for code, files in grouped.items():

        multiple = len(files) > 1

        for i, filepath in enumerate(files):
            df = pd.read_excel(filepath, **read_excel_kwargs, header=1)

            # standardize column names
            renamed_cols = []
            for col in df.columns:
                col_str = str(col)
                col_lower = col_str.lower()

                if "datum zeit" in col_lower:
                    renamed_cols.append("datetime")
                elif "druck" in col_lower:
                    renamed_cols.append("pressure")
                elif "temp" in col_lower:
                    renamed_cols.append("temp")
                elif "tiefe" in col_lower:
                    renamed_cols.append("depth")
                else:
                    renamed_cols.append(col_str)

            df.columns = renamed_cols

            # --------------------------------------------------------
            # naming logic
            # --------------------------------------------------------
            if multiple:
                suffix = string.ascii_lowercase[i]  # a, b, c...
                final_code = f"{code}_{suffix}"
            else:
                final_code = code

            dataframes[final_code] = df

    return dataframes


def linear_depth_correction(
    logger_data: dict,
    ref_pts: pd.DataFrame,
    ref_indices=None,
    ref_times=None,
    obs_wells: list[str] = None,
    depth_col: str = "depth",
    ref_suffix: str = "_kote",
    output_col: str = "gw_table",
):
    """
    Constant or piecewise linear depth correction depending on number of reference points.
    """

    import numpy as np
    import pandas as pd

    # -----------------------------
    # 1. normalize inputs
    # -----------------------------
    if ref_indices is not None and not isinstance(ref_indices, (list, tuple, np.ndarray)):
        ref_indices = [ref_indices]

    if ref_times is not None and not isinstance(ref_times, (list, tuple, pd.DatetimeIndex)):
        ref_times = [ref_times]

    # -----------------------------
    # 2. determine wells
    # -----------------------------
    if obs_wells is None:
        obs_wells = list(logger_data.keys())

    wells_grouped = {}
    for w in obs_wells:
        base = _base_well_name(w)
        wells_grouped.setdefault(base, []).append(w)

    # -----------------------------
    # 3. prepare reference table
    # -----------------------------
    refs = ref_pts.copy()
    refs["datetime"] = pd.to_datetime(refs["datetime"])
    refs = refs.sort_values("datetime")

    # -----------------------------
    # 4. select reference subset
    # -----------------------------
    if ref_indices is not None:

        if np.isscalar(ref_indices):
            ref_indices = [ref_indices]

        refs_sel = refs.iloc[list(ref_indices)].copy()

    elif ref_times is not None:

        ref_times = pd.to_datetime(ref_times, dayfirst=True, errors="coerce")

        if np.isscalar(ref_times):
            ref_times = [ref_times]

        refs_sel = refs[refs["datetime"].isin(ref_times)].copy()

    else:
        raise ValueError("Provide ref_indices or ref_times")

    if refs_sel.empty:
        return logger_data

    # -----------------------------
    # 5. per physical well
    # -----------------------------
    for base_well, series_list in wells_grouped.items():

        ref_col = f"{base_well}{ref_suffix}"

        if ref_col not in refs.columns:
            continue

        offsets = []

        print("BASE WELL:", base_well)
        print("REF COL:", ref_col)
        print("IN REF COLUMNS:", ref_col in refs.columns)
        print("SERIES LIST:", series_list)

        # -------------------------
        # compute offsets at refs
        # -------------------------
        for _, r in refs_sel.iterrows():

            t_ref = pd.to_datetime(r["datetime"])
            true_val = r[ref_col]

            if pd.isna(true_val):
                offsets.append(np.nan)
                continue

            measured_values = []

            for series in series_list:
                df = logger_data.get(series)
                if df is None or df.empty:
                    continue

                df = df.copy()
                df["datetime"] = pd.to_datetime(df["datetime"])
                df = df.sort_values("datetime")

                x = df["datetime"].astype(np.int64).values
                y = df[depth_col].astype(float).values

                if len(x) == 0:
                    continue

                t = t_ref.value

                measured = np.interp(t, x, y)
                measured_values.append(measured)

            if not measured_values:
                offsets.append(np.nan)
                continue

            offsets.append(true_val - np.mean(measured_values))

        # -------------------------
        # build dataframe
        # -------------------------
        refs_local = pd.DataFrame({
            "datetime": refs_sel["datetime"].values,
            "offset": offsets
        }).dropna()

        refs_local = refs_local.sort_values("datetime")
        print(refs_sel["datetime"])

        if len(refs_local) == 0:
            continue

        # =====================================================
        # CASE 1: single reference → constant offset
        # =====================================================
        if len(refs_local) == 1:

            const_offset = float(refs_local["offset"].iloc[0])

            for series in series_list:
                df = logger_data.get(series)
                if df is None or df.empty:
                    continue

                df = df.copy()
                df[output_col] = df[depth_col] + const_offset

                logger_data[series] = df

            continue

        # =====================================================
        # CASE 2: multiple references → linear interpolation
        # =====================================================
        for series in series_list:

            df = logger_data.get(series)
            if df is None or df.empty:
                continue

            df = df.copy()
            df["datetime"] = pd.to_datetime(df["datetime"])
            df = df.sort_values("datetime")

            # build offset time series via interpolation
            df["offset"] = np.interp(
                df["datetime"].astype(np.int64),
                refs_local["datetime"].astype(np.int64),
                refs_local["offset"].values
            )

            df[output_col] = df[depth_col] + df["offset"]

            logger_data[series] = df

    return logger_data