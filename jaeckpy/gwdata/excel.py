"""
Hilfsfunktionen zum Lesen von Excel-Dateien im Jäckli-Format (Handmessungen, Logger-Exporte).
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
    Gibt einen Zellwert zurück, wenn er brauchbar ist, sonst None.

    :param value:       Zellwert (von openpyxl)
    :type value:        Any
    :param numeric:     nur Zahlen akzeptieren (Standard: True)
    :type numeric:      bool

    :return:            Wert, oder None bei leeren Zellen, Excel-Fehlern (#DIV/0!, #REF!, ...)
                        und, falls `numeric`, bei Text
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
    Kombiniert eine Datumszelle und eine separate Zeitzelle zu einem Zeitpunkt.

    Die Zeit darf ``datetime.time``, Text ("14:30:00") oder leer sein.

    :param date_val:    Datumszelle
    :type date_val:     datetime.date, datetime.datetime
    :param time_val:    Zeitzelle
    :type time_val:     datetime.time, str, None

    :return:            Zeitpunkt, oder None wenn die Datumszelle kein Datum enthält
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
    Liest alle Zeilen eines Tabellenblatts (Formeln als berechnete Werte).

    :param filepath:    Excel-Datei (.xlsx)
    :type filepath:     str, pathlib.Path
    :param sheet:       Name des Tabellenblatts
    :type sheet:        str

    :return:            alle Zeilen als Tupel von Zellwerten
    :rtype:             list of tuple
    """
    wb = _load_workbook(filepath, data_only=True, read_only=True)
    ws = wb[sheet]
    return list(ws.iter_rows(values_only=True))


def extract_code_from_filename(filename: str) -> str:
    """
    Liest die Bezeichnung am Anfang eines Dateinamens der Form ``<CODE>_irgendwas.xlsx``.

    >>> extract_code_from_filename("KB08-02_Siemens.xlsx")
    'KB08-02'

    :param filename:    Dateiname oder Pfad
    :type filename:     str

    :return:            Text vor dem ersten Unterstrich
    :rtype:             str

    :raises ValueError: wenn keine Bezeichnung gefunden wird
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
    Entfernt Zusätze wie ``_a``, ``_b``, ``_1`` oder ``a`` aus einem Logger-Namen und gibt
    den Namen der Messstelle zurück.

    >>> base_well_name("KB08-02_a")
    'KB08-02'
    >>> base_well_name("KB08-02N", known=["KB08-02N"])
    'KB08-02N'

    :param name:        Logger-Name, z.B. "KB08-02_a"
    :type name:         str
    :param known:       bekannte Messstellen; falls angegeben, gilt der längste passende Anfang
                        (Standard: None)
    :type known:        iterable of str

    :return:            Name der Messstelle
    :rtype:             str
    """
    if known:
        for k in sorted(known, key=len, reverse=True):
            if name.startswith(k):
                return k
    return re.sub(r"(_[a-zA-Z0-9]+|[-_]?[a-z])$", "", name)
