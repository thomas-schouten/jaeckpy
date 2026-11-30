"""
Steuerung mehrstufiger Raster-/Vektor-Abläufe (z.B. Hangmuren-Abgrenzung): Schritte
überspringen oder neu rechnen, Protokoll (Manifest), Zwischenstände, Kontrollgrafiken.
"""

# Standard libraries
import os
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

# Third-party libraries
import numpy as np
import pandas as pd
import geopandas as gpd
import matplotlib.pyplot as plt
from osgeo import gdal, ogr
from shapely.geometry.base import BaseGeometry

try:
    import cmcrameri  # noqa: F401  (registers the "cmc.*" colormaps used below)
    _CMAP = "cmc.batlow"
except ImportError:  # optional dependency
    _CMAP = "viridis"

# Type aliases
Manifest = Dict[str, Any]

gdal.UseExceptions()
ogr.UseExceptions()

log = logging.getLogger("downslope_strip.pipeline")


# ----------------------------------------------------------------------
# Step gating.
# ----------------------------------------------------------------------
def step_done(
        enabled: bool,
        skip_existing: bool,
        *paths: str,
    ) -> bool:
    """
    Entscheidet, ob ein gespeicherter Zwischenstand geladen werden kann statt neu zu rechnen:
    nur wenn der Schritt aktiv ist, `skip_existing` gilt und alle Dateien existieren.

    :param enabled:         Schritt aktiv
    :type enabled:          bool
    :param skip_existing:   vorhandene Zwischenstände verwenden
    :type skip_existing:    bool
    :param paths:           Dateien des Schritts
    :type paths:            str

    :return:                True, wenn geladen werden kann
    :rtype:                 bool
    """
    return enabled and skip_existing and all(os.path.exists(p) for p in paths)


def require_step(
        enabled: bool,
        step_name: str,
    ) -> None:
    """
    Bricht ab, wenn ein unverzichtbarer Schritt deaktiviert ist.

    :param enabled:         Schritt aktiv
    :type enabled:          bool
    :param step_name:       Name für die Meldung
    :type step_name:        str

    :raises SystemExit:     wenn der Schritt deaktiviert ist
    """
    if not enabled:
        raise SystemExit(
            f"{step_name} is disabled but has no pass-through -- enable it to continue."
        )


# ----------------------------------------------------------------------
# Run manifest.
# ----------------------------------------------------------------------
def new_manifest(config: Optional[Mapping[str, Any]] = None) -> Manifest:
    """
    Beginnt ein Protokoll des Ablaufs: ``{"started": ..., "config": {...}, "steps": {...}}``.

    :param config:      Einstellungen (Standard: None)
    :type config:       dict

    :return:            Protokoll
    :rtype:             dict
    """
    return {
        "started": datetime.now().isoformat(timespec="seconds"),
        "config": dict(config or {}),
        "steps": {},
    }


def record(
        run_manifest: Manifest,
        step_name: str,
        **kwargs: Any,
    ) -> None:
    """
    Hält im Protokoll fest, was ein Schritt erzeugt hat.

    :param run_manifest:    Protokoll
    :type run_manifest:     dict
    :param step_name:       Name des Schritts
    :type step_name:        str
    :param kwargs:          Werte, z.B. Dateien und Anzahl Objekte
    :type kwargs:           Any
    """
    run_manifest["steps"][step_name] = kwargs


def save_manifest(
        run_manifest: Manifest,
        path: str,
    ) -> str:
    """
    Speichert das Protokoll als JSON (mit Endzeit).

    :param run_manifest:    Protokoll
    :type run_manifest:     dict
    :param path:            JSON-Datei
    :type path:             str

    :return:                Pfad der Datei
    :rtype:                 str
    """
    run_manifest = dict(run_manifest)
    run_manifest["finished"] = datetime.now().isoformat(timespec="seconds")
    with open(path, "w") as fh:
        json.dump(run_manifest, fh, indent=2, default=str)
    log.info("  Saved manifest: %s", path)
    return path


# ----------------------------------------------------------------------
# Vector checkpoints.
# ----------------------------------------------------------------------
def _crs_of(ctx_or_crs: Any) -> Tuple[Any, Any]:
    """
    Koordinatensystem aus einem GridContext oder direkt (WKT, EPSG-Code); gibt (crs, ogr_srs oder None).
    """
    projection = getattr(ctx_or_crs, "projection", None)
    if projection is not None:
        return projection, getattr(ctx_or_crs, "srs", None)
    return ctx_or_crs, None


def _layer_name(path: str) -> str:
    """
    Dateiname ohne Endung als Ebenenname.
    """
    return os.path.splitext(os.path.basename(path))[0]


def save_vector_checkpoint(
        path: str,
        geoms: Sequence[BaseGeometry],
        ctx: Any = None,
        attrs_list: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> str:
    """
    Speichert Geometrien (mit Attributen) als GeoPackage; überschreibt eine bestehende Datei.

    :param path:            .gpkg-Datei
    :type path:             str
    :param geoms:           Geometrien
    :type geoms:            list of shapely.geometry.base.BaseGeometry
    :param ctx:             GridContext oder Koordinatensystem (WKT, EPSG-Code) (Standard: None)
    :type ctx:              jaeckpy.geo.raster.GridContext, str, int
    :param attrs_list:      ein Attribut-dict pro Geometrie (Standard: None)
    :type attrs_list:       list of dict

    :return:                Pfad der Datei
    :rtype:                 str
    """
    crs, srs = _crs_of(ctx)
    layer = _layer_name(path)

    if os.path.exists(path):
        os.remove(path)

    if not geoms:
        # geopandas needs at least a schema; write an empty layer via OGR.
        if srs is None:
            from osgeo import osr
            srs = osr.SpatialReference()
            srs.ImportFromWkt(crs)
        driver = ogr.GetDriverByName("GPKG")
        ds = driver.CreateDataSource(path)
        ds.CreateLayer(layer, srs=srs, geom_type=ogr.wkbMultiPolygon)
        ds = None
        log.info("  Saved checkpoint: %s (0 features)", path)
        return path

    df = pd.DataFrame(attrs_list) if attrs_list else pd.DataFrame(index=range(len(geoms)))
    gdf = gpd.GeoDataFrame(df, geometry=list(geoms), crs=crs)
    gdf.to_file(path, layer=layer, driver="GPKG")
    log.info("  Saved checkpoint: %s (%d features)", path, len(geoms))
    return path


def load_vector_checkpoint(path: str) -> Tuple[List[BaseGeometry], List[Dict[str, Any]]]:
    """
    Lädt Geometrien und Attribute aus einem gespeicherten GeoPackage.

    :param path:        .gpkg-Datei
    :type path:         str

    :return:            Geometrien und ein Attribut-dict pro Objekt
    :rtype:             tuple of (list, list of dict)
    """
    gdf = gpd.read_file(path)
    geoms = list(gdf.geometry)
    attrs_list = gdf.drop(columns="geometry").to_dict("records")
    log.info("  Loaded checkpoint: %s (%d features)", path, len(geoms))
    return geoms, attrs_list


# ----------------------------------------------------------------------
# QA plotting.
# ----------------------------------------------------------------------
def visualize_result(
        raster_path: str,
        vector_path: Optional[Union[str, Sequence[str]]],
        title: Optional[str] = None,
    ) -> None:
    """
    Zeichnet ein Raster mit Vektorebenen (Umrisse) darüber, zur schnellen Kontrolle.

    :param raster_path:     Raster
    :type raster_path:      str
    :param vector_path:     Vektordatei(en); fehlende werden übersprungen
    :type vector_path:      str, list of str
    :param title:           Titel (Standard: None)
    :type title:            str
    """
    ds = gdal.Open(raster_path)
    arr = ds.GetRasterBand(1).ReadAsArray()

    # Compute raster extent from geotransform
    gt = ds.GetGeoTransform()
    extent = (
        gt[0],
        gt[0] + ds.RasterXSize * gt[1],
        gt[3] + ds.RasterYSize * gt[5],
        gt[3],
    )

    fig, ax = plt.subplots(figsize=(8, 6))

    # Plot raster in real-world coordinates
    ax.imshow(arr, cmap="Blues", extent=extent)

    # Plot polygons
    if vector_path:
        if not isinstance(vector_path, list):
            vector_path = [vector_path]

        colours = plt.get_cmap(_CMAP)(np.linspace(0, 1, len(vector_path)))

        for colour, path in zip(colours, vector_path):
            if os.path.exists(path):
                gdf = gpd.read_file(path)
                gdf.plot(ax=ax, edgecolor=colour, facecolor="none", linewidth=1.5)

    if title:
        plt.title(title)

    plt.show()
