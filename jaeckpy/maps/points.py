"""
Messpunkte laden und in eine einheitliche Punkttabelle (x, y, z, label, date) umwandeln.
"""

# Standard libraries
import datetime
import re
import warnings
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple, Union

# Third-party libraries
import pandas as _pandas

# Type aliases
PathLike = Union[str, Path]
Timeish = Union[str, _pandas.Timestamp, datetime.datetime]

#: Column roles and the (normalised) column names recognised for each role.
#: Names are compared after lower-casing and removing everything that is not a
#: letter or digit, so ``"Höhe [m ü.M.]"`` becomes ``"höhemüm"``.
COLUMN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "x": ("x", "e", "east", "easting", "ost", "rechtswert", "koordinatee", "ekoord", "xkoord", "lv95e"),
    "y": ("y", "n", "north", "northing", "nord", "hochwert", "koordinaten", "nkoord", "ykoord", "lv95n"),
    "z": ("z", "kote", "höhe", "hoehe", "elevation", "elev", "head", "level", "gw", "gwsp",
          "gwspiegel", "wasserspiegel", "grundwasserspiegel", "mittelwasser", "müm", "mum", "masl"),
    "ground": ("terrain", "terrainkote", "gok", "ok", "okterrain", "ground", "groundlevel",
               "terrainhöhe", "terrainhoehe", "geländehöhe", "gelaendehoehe"),
    "depth": ("depth", "tiefe", "flurabstand", "abstich", "gwtiefe", "gwabstich", "tiefeunterterrain"),
    "label": ("name", "id", "label", "bezeichnung", "bohrung", "punkt", "messpunkt", "station"),
    "date": ("date", "datum", "messdatum", "zeit", "time"),
}

#: Statistics in the header of a Jaeckli hand-measurement sheet.
GW_STATISTICS: Tuple[str, ...] = ("Minimum", "Mittelwert", "Median", "Maximum")

#: Columns of a standard points table.
POINT_COLUMNS: Tuple[str, ...] = ("x", "y", "z", "label", "date", "source")


def prepare_points(
        df: _pandas.DataFrame,
        x: Optional[str] = None,
        y: Optional[str] = None,
        z: Optional[str] = None,
        label: Optional[str] = None,
        date: Optional[str] = None,
        ground: Optional[str] = None,
        depth: Optional[str] = None,
        swap_xy: Optional[bool] = None,
        verbose: bool = True,
    ) -> _pandas.DataFrame:
    """
    Wandelt eine beliebige Tabelle von Messpunkten in eine Punkttabelle mit den Spalten
    ``x``, ``y``, ``z`` und, falls vorhanden, ``label`` und ``date`` um.

    Die Spalten werden am Namen erkannt (siehe ``COLUMN_ALIASES``), z.B. x/E/Ost/Rechtswert,
    y/N/Nord/Hochwert, z/Kote/Höhe/GW-Kote, Name/Bohrung, Datum. Jede Spalte kann auch
    direkt angegeben werden.

    Fehlt eine z-Spalte, aber es gibt Terrainkote und Tiefe (z.B. "Terrain" und "Tiefe"),
    wird z = Terrain - Tiefe berechnet.

    :param df:          Tabelle mit den Messpunkten
    :type df:           pandas.DataFrame
    :param x:           Spalte Ostwert (Standard: automatisch)
    :type x:            str
    :param y:           Spalte Nordwert (Standard: automatisch)
    :type y:            str
    :param z:           Spalte Kote (Standard: automatisch)
    :type z:            str
    :param label:       Spalte Punktname (Standard: automatisch)
    :type label:        str
    :param date:        Spalte Datum (Standard: automatisch)
    :type date:         str
    :param ground:      Spalte Terrainkote, falls keine z-Spalte (Standard: automatisch)
    :type ground:       str
    :param depth:       Spalte Tiefe unter Terrain, falls keine z-Spalte (Standard: automatisch)
    :type depth:        str
    :param swap_xy:     x und y vertauschen; None = automatisch, wenn x < y für alle Punkte
                        (alte LV03-Konvention "Y = Ost") (Standard: None)
    :type swap_xy:      bool
    :param verbose:     verwendete Spalten ausgeben (Standard: True)
    :type verbose:      bool

    :return:            Punkttabelle
    :rtype:             pandas.DataFrame

    :raises ValueError: wenn keine Koordinaten- oder Kote-Spalten gefunden werden
    """
    # Find columns
    cols: Dict[str, Optional[str]] = {
        "x": x or _find_column(df, "x"),
        "y": y or _find_column(df, "y"),
        "z": z or _find_column(df, "z"),
        "label": label or _find_column(df, "label"),
        "date": date or _find_column(df, "date"),
        "ground": ground or _find_column(df, "ground"),
        "depth": depth or _find_column(df, "depth"),
    }

    if cols["x"] is None or cols["y"] is None:
        raise ValueError(
            f"Could not find coordinate columns in {list(df.columns)}. Pass x=..., y=... explicitly."
        )

    # Coordinates
    out = _pandas.DataFrame(index=df.index)
    out["x"] = _pandas.to_numeric(df[cols["x"]], errors="coerce")
    out["y"] = _pandas.to_numeric(df[cols["y"]], errors="coerce")

    # Elevation: prefer ground - depth if the automatic z column is actually one of those two
    if z is None and cols["z"] is not None and cols["z"] in (cols["ground"], cols["depth"]) \
            and cols["ground"] is not None and cols["depth"] is not None:
        cols["z"] = None

    if cols["z"] is not None:
        out["z"] = _pandas.to_numeric(df[cols["z"]], errors="coerce")
        z_source = cols["z"]
    elif cols["ground"] is not None and cols["depth"] is not None:
        out["z"] = (
            _pandas.to_numeric(df[cols["ground"]], errors="coerce")
            - _pandas.to_numeric(df[cols["depth"]], errors="coerce")
        )
        z_source = f"{cols['ground']} - {cols['depth']}"
    else:
        raise ValueError(
            f"Could not find a z column (or ground + depth) in {list(df.columns)}. Pass z=... explicitly."
        )

    # Optional columns
    if cols["label"] is not None:
        out["label"] = df[cols["label"]].astype(str)
    if cols["date"] is not None:
        out["date"] = _pandas.to_datetime(df[cols["date"]], errors="coerce", dayfirst=True)

    # Drop incomplete rows
    n_before = len(out)
    out = out.dropna(subset=["x", "y", "z"]).reset_index(drop=True)
    if verbose and len(out) < n_before:
        print(f"Dropped {n_before - len(out)} row(s) with missing x, y or z.")

    # Swiss systems: easting > northing. Swap if the table uses the LV03 "Y = east" convention.
    if swap_xy is None:
        swap_xy = bool(len(out)) and bool((out["x"] < out["y"]).all())
        if swap_xy:
            warnings.warn(
                "x < y for all points: assuming x and y are swapped (LV03 'Y = east' convention) "
                "and swapping them. Pass swap_xy=False to prevent this."
            )
    if swap_xy:
        out[["x", "y"]] = out[["y", "x"]].values

    if verbose:
        used = {k: v for k, v in cols.items() if v is not None and k not in ("ground", "depth")}
        used["z"] = z_source
        print(f"Columns used: {used}  ->  {len(out)} points")

    return out


def load_points(
        path: PathLike,
        sheet_name: Union[str, int] = 0,
        **kwargs: Any,
    ) -> _pandas.DataFrame:
    """
    Liest Messpunkte aus einer Excel- (.xlsx, .xls) oder CSV-Datei (siehe :func:`prepare_points`).

    :param path:        Datei
    :type path:         str, pathlib.Path
    :param sheet_name:  Tabellenblatt (Standard: das erste)
    :type sheet_name:   str, int
    :param kwargs:      weitere Argumente für :func:`prepare_points` (x, y, z, label, ...)
    :type kwargs:       Any

    :return:            Punkttabelle
    :rtype:             pandas.DataFrame
    """
    path = Path(path)
    if path.suffix.lower() in (".csv", ".txt"):
        df = _pandas.read_csv(path, sep=None, engine="python")
    else:
        df = _pandas.read_excel(path, sheet_name=sheet_name)

    return prepare_points(df, **kwargs)


def points_from_gwdata(
        gw: Any,
        when: Union[Timeish, Literal["Minimum", "Mittelwert", "Median", "Maximum"]],
        source: Literal["auto", "logger", "hand"] = "auto",
        tolerance: Optional[str] = "3D",
        wells: Optional[Sequence[str]] = None,
        logger_col: str = "gw_table",
        kote_suffix: str = "_kote",
        well_of_key: Optional[Callable[[str], str]] = None,
        verbose: bool = True,
    ) -> _pandas.DataFrame:
    """
    Erstellt eine Punkttabelle (x, y, z, label, date, source) aus einem ``GroundwaterData``-Objekt.
    Normalerweise über ``GroundwaterData.to_points`` aufgerufen.

    :param gw:          Grundwasserdaten
    :type gw:           jaeckpy.GWData.GroundwaterData
    :param when:        Zeitpunkt (pro Messstelle gilt die nächstgelegene Messung), oder "Minimum",
                        "Mittelwert", "Median", "Maximum" (Statistik im Handmessungs-Blatt)
    :type when:         str, pandas.Timestamp, datetime.datetime
    :param source:      "logger", "hand" oder "auto" (Logger falls vorhanden) (Standard: "auto")
    :type source:       str
    :param tolerance:   maximaler zeitlicher Abstand, z.B. "1D"; None = beliebig (Standard: "3D")
    :type tolerance:    str
    :param wells:       nur diese Messstellen (Standard: alle)
    :type wells:        list of str
    :param logger_col:  Logger-Spalte mit dem korrigierten Wasserspiegel (Standard: "gw_table")
    :type logger_col:   str
    :param kote_suffix: Endung der Kote-Spalten der Handmessungen (Standard: "_kote")
    :type kote_suffix:  str
    :param well_of_key: Funktion Logger-Name -> Messstelle (Standard: entfernt "_a", "_b", ...)
    :type well_of_key:  Callable
    :param verbose:     ausgeben, welcher Wert pro Messstelle verwendet wird (Standard: True)
    :type verbose:      bool

    :return:            Punkttabelle
    :rtype:             pandas.DataFrame

    :raises ValueError: wenn keine Kopfdaten oder keine brauchbaren Werte vorhanden sind
    """
    # Check input
    if gw.metadata is None:
        raise ValueError("GroundwaterData has no metadata (coordinates). Load the hand measurements first.")
    if source not in ("auto", "logger", "hand"):
        raise ValueError(f"source must be 'auto', 'logger' or 'hand', not {source!r}.")

    well_of_key = well_of_key or _default_well_of_key
    wells = list(wells) if wells is not None else list(gw.metadata)
    max_dt = _pandas.Timedelta(tolerance) if tolerance is not None else None

    # Collect one value per well
    rows: List[Dict[str, Any]] = []
    missing: List[str] = []
    for well in wells:
        meta = gw.metadata.get(well)
        if meta is None:
            missing.append(f"{well} (unknown well)")
            continue

        z, date, src = None, None, None

        if isinstance(when, str) and when in GW_STATISTICS:
            z, src = meta["Statistik"].get(when), f"Statistik {when}"

        else:
            t = _pandas.to_datetime(when, dayfirst=True)

            # Logger: nearest sample over all logger series of this well
            if source in ("auto", "logger"):
                best: Optional[Tuple[float, _pandas.Timestamp, str]] = None
                for key, df in gw.loggers.items():
                    if well_of_key(key) != well or logger_col not in df.columns:
                        continue
                    found = _nearest(df["datetime"], df[logger_col], t)
                    if found is not None and (best is None or abs(found[1] - t) < abs(best[1] - t)):
                        best = (found[0], found[1], key)
                if best is not None and (max_dt is None or abs(best[1] - t) <= max_dt):
                    z, date, src = best[0], best[1], f"logger {best[2]}"

            # Hand measurement
            if z is None and source in ("auto", "hand") and gw.hand_measurements is not None:
                col = f"{well}{kote_suffix}"
                if col in gw.hand_measurements.columns:
                    hm = gw.hand_measurements
                    found = _nearest(hm["datetime"], _pandas.to_numeric(hm[col], errors="coerce"), t)
                    if found is not None and (max_dt is None or abs(found[1] - t) <= max_dt):
                        z, date, src = found[0], found[1], "hand"

        if z is None or _pandas.isna(z) or meta.get("X") is None or meta.get("Y") is None:
            missing.append(well)
            continue

        rows.append({"x": meta["X"], "y": meta["Y"], "z": z, "label": well, "date": date, "source": src})

    if verbose and missing:
        print(f"No usable value for {len(missing)} well(s): {', '.join(missing)}")
    if not rows:
        raise ValueError(f"No points found for when={when!r}, source={source!r}, tolerance={tolerance!r}.")

    # Standardise (also handles swapped LV03 coordinates)
    raw = _pandas.DataFrame(rows)
    points = prepare_points(raw, x="x", y="y", z="z", label="label", date="date", verbose=False)
    points = points.merge(raw[["label", "source"]], on="label", how="left")

    if verbose:
        print(f"{len(points)} points for {when!r}:  " +
              ", ".join(f"{row.label} ({row.source})" for row in points.itertuples()))

    return points


# =============================================================================
# Helpers
# =============================================================================

def _normalise(name: Any) -> str:
    """
    Spaltenname in Kleinbuchstaben, nur Buchstaben und Ziffern.
    """
    return re.sub(r"[^0-9a-zäöü]", "", str(name).lower())


def _find_column(
        df: _pandas.DataFrame,
        role: str,
    ) -> Optional[str]:
    """
    Erste Spalte, deren Name zu einem Alias der Rolle passt (oder None).
    """
    normalised = {_normalise(c): c for c in df.columns}

    # Exact match
    for alias in COLUMN_ALIASES[role]:
        if alias in normalised:
            return normalised[alias]

    # Column name starts with an alias, e.g. "z_mum" or "kote_gw"
    for alias in COLUMN_ALIASES[role]:
        if len(alias) < 2:
            continue
        for norm, col in normalised.items():
            if norm.startswith(alias):
                return col

    return None


def _default_well_of_key(key: str) -> str:
    """
    Logger-Name -> Messstelle: ``KB08-02_a`` -> ``KB08-02``.
    """
    return re.sub(r"_[a-z]$", "", str(key))


def _nearest(
        times: _pandas.Series,
        values: _pandas.Series,
        t: _pandas.Timestamp,
    ) -> Optional[Tuple[float, _pandas.Timestamp]]:
    """
    Wert und Zeitpunkt der Messung, die `t` am nächsten liegt (ohne Lücken); None, wenn keine.
    """
    ok = values.notna() & times.notna()
    if not ok.any():
        return None

    times, values = times[ok].reset_index(drop=True), values[ok].reset_index(drop=True)
    i = int((times - t).abs().to_numpy().argmin())

    return float(values.iloc[i]), _pandas.Timestamp(times.iloc[i])
