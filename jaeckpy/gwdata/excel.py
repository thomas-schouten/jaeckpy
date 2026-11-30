"""
Low-level helpers for reading Jäckli-format Excel files (hand measurements, logger exports).
"""

# Standard libraries
import datetime
import re
from pathlib import Path
from typing import Any, Iterable, List, Optional, Tuple, Union

# Third-party libraries
from openpyxl import load_workbook as _load_workbook

# Type aliases
PathLike = Union[str, Path]


def safe(
        value: Any,
        numeric: bool = True,
    ) -> Any:
    """
    Function to return a cell value if it looks usable, else None.

    :param value:       cell value returned by openpyxl
    :type value:        Any
    :param numeric:     whether to reject non-numeric values (default: True)
    :type numeric:      bool

    :return:            the value, or None for empty cells, Excel errors (#DIV/0!, #REF!, ...)
                        and, if `numeric`, non-numeric values
    :rtype:             Any
    """
    if value is None:
        return None
    if isinstance(value, str) and value.startswith("#"):
        return None          # Excel error strings: #DIV/0!, #REF!, …
    if numeric and not isinstance(value, (int, float)):
        return None
    return value


def to_datetime(
        date_val: Any,
        time_val: Any,
    ) -> Optional[datetime.datetime]:
    """
    Function to merge an openpyxl date cell and a separate time cell into one datetime.

    Handles the three time representations openpyxl may return:
    ``datetime.time`` (modern xlsx), ``str`` such as "14:30:00" (legacy text cell) and None (date only).

    :param date_val:    date cell value
    :type date_val:     datetime.date, datetime.datetime
    :param time_val:    time cell value
    :type time_val:     datetime.time, str, None

    :return:            combined datetime, or None if the date cell is not a date
    :rtype:             datetime.datetime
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


def load_sheet(
        filepath: PathLike,
        sheet: str,
    ) -> List[Tuple[Any, ...]]:
    """
    Function to read all rows of a sheet, using the cached results of formulas.

    :param filepath:    path to the .xlsx file
    :type filepath:     str, pathlib.Path
    :param sheet:       sheet name
    :type sheet:        str

    :return:            all rows as tuples of cell values
    :rtype:             list of tuple
    """
    wb = _load_workbook(filepath, data_only=True, read_only=True)
    ws = wb[sheet]
    return list(ws.iter_rows(values_only=True))


def extract_code_from_filename(filename: str) -> str:
    """
    Function to extract the leading code from a filename of the form ``<CODE>_something.xlsx``.

    >>> extract_code_from_filename("KB08-02_Siemens.xlsx")
    'KB08-02'

    :param filename:    file name or path
    :type filename:     str

    :return:            code before the first underscore
    :rtype:             str

    :raises ValueError: if no code can be extracted
    """
    match = re.match(r"([^_]+)", Path(filename).stem)
    if not match:
        raise ValueError(f"Could not extract code from filename: {filename}")
    return match.group(1)


def base_well_name(
        name: str,
        known: Optional[Iterable[str]] = None,
    ) -> str:
    """
    Function to strip time-series suffixes (``_a``, ``_b``, ``_1``, ``a``, ``b``, ...) from a
    logger key, returning only the physical well name.

    >>> base_well_name("KB08-02_a")
    'KB08-02'
    >>> base_well_name("KB08-02a")
    'KB08-02'
    >>> base_well_name("KB08-02N", known=["KB08-02N"])
    'KB08-02N'

    :param name:        logger key, e.g. "KB08-02a" or "KB08-02_a"
    :type name:         str
    :param known:       authoritative well names (e.g. the keys of ``GroundwaterData.metadata``);
                        if given, the longest matching prefix wins and no regex is applied (default: None)
    :type known:        iterable of str

    :return:            well name
    :rtype:             str
    """
    if known:
        for k in sorted(known, key=len, reverse=True):
            if name.startswith(k):
                return k
    return re.sub(r"(_[a-zA-Z0-9]+|[-_]?[a-z])$", "", name)
