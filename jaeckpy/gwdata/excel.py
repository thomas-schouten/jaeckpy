"""
utils.py
========
Generic low-level utilities shared across the groundwater toolbox.
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path

from openpyxl import load_workbook


def safe(value, numeric: bool = True):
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


def to_datetime(date_val, time_val) -> datetime.datetime | None:
    """
    Merge an openpyxl date cell and a separate time cell into one datetime.

    Handles the three time representations openpyxl may return:
      - datetime.time  (modern xlsx)
      - str            ("14:30:00" — legacy text cell)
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


def load_sheet(filepath: str, sheet: str) -> list[tuple]:
    """Open *filepath* with cached formula results and return all rows as a list."""
    wb = load_workbook(filepath, data_only=True, read_only=True)
    ws = wb[sheet]
    return list(ws.iter_rows(values_only=True))


def extract_code_from_filename(filename: str) -> str:
    """
    Extract the leading code from a filename.

    Expected format: ``<CODE>_something.xlsx``

    Example
    -------
    >>> extract_code_from_filename("KB08-02_Siemens.xlsx")
    'KB08-02'
    """
    match = re.match(r"([^_]+)", Path(filename).stem)
    if not match:
        raise ValueError(f"Could not extract code from filename: {filename}")
    return match.group(1)


def base_well_name(name: str, known=None) -> str:
    """
    Strip time-series suffixes (``_a``, ``_b``, ``_1``, ``a``, ``b``, …) from a
    well name, returning only the physical well identity.

    Parameters
    ----------
    name : str
        Logger key, e.g. ``"KB08-02a"`` or ``"KB08-02_a"``.
    known : iterable[str], optional
        Authoritative well names (e.g. ``GroundwaterData.metadata`` keys).
        If given, the longest matching prefix wins and no regex is applied.

    Examples
    --------
    >>> base_well_name("KB08-02_a")
    'KB08-02'
    >>> base_well_name("KB08-02a")
    'KB08-02'
    >>> base_well_name("KB08-02N", known=["KB08-02N"])
    'KB08-02N'
    """
    if known:
        for k in sorted(known, key=len, reverse=True):
            if name.startswith(k):
                return k
    return re.sub(r"(_[a-zA-Z0-9]+|[-_]?[a-z])$", "", name)
