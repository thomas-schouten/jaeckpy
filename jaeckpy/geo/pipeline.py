"""
Run control for multi-step raster/vector pipelines (e.g. the Hangmuren delineation).

Everything that is about the run rather than about the terrain:

- step gating: :func:`step_done`, :func:`require_step` decide whether a step recomputes,
  loads its cached result, or is skipped
- run manifest: :func:`new_manifest`, :func:`record`, :func:`save_manifest`
- checkpoints: :func:`save_vector_checkpoint`, :func:`load_vector_checkpoint`
- QA: :func:`visualize_result`

Nothing here knows about slope, aspect or flow directions, and it does not import
``terrain``: :func:`save_vector_checkpoint` takes a GridContext only to read a CRS off it,
and accepts a plain CRS/WKT just as well.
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
    Function to decide whether a step's cached result can be loaded instead of recomputing:
    True only if the step is enabled, `skip_existing` is on and every checkpoint path exists.
    A disabled step always returns False, which is what lets the ENABLE_* flags override the
    checkpoint system: the step then falls through to its own pass-through/compute branch.

    :param enabled:         whether the step is enabled
    :type enabled:          bool
    :param skip_existing:   whether existing checkpoints may be reused
    :type skip_existing:    bool
    :param paths:           checkpoint files of the step
    :type paths:            str

    :return:                True if the checkpoint can be loaded
    :rtype:                 bool
    """
    return enabled and skip_existing and all(os.path.exists(p) for p in paths)


def require_step(
        enabled: bool,
        step_name: str,
    ) -> None:
    """
    Function to stop a run early if a step without a sensible pass-through is disabled,
    instead of continuing with an empty or undefined result.

    :param enabled:         whether the step is enabled
    :type enabled:          bool
    :param step_name:       step name for the message
    :type step_name:        str

    :raises SystemExit:     if the step is disabled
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
    Function to start a run manifest: ``{"started": ..., "config": {...}, "steps": {...}}``.

    :param config:      run configuration to store (default: None)
    :type config:       dict

    :return:            manifest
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
    Function to record what a step produced in the run manifest.

    :param run_manifest:    manifest (see :func:`new_manifest`)
    :type run_manifest:     dict
    :param step_name:       step name
    :type step_name:        str
    :param kwargs:          values to record, e.g. file paths and feature counts
    :type kwargs:           Any
    """
    run_manifest["steps"][step_name] = kwargs


def save_manifest(
        run_manifest: Manifest,
        path: str,
    ) -> str:
    """
    Function to write the manifest to JSON, adding the finish time. Non-serialisable values
    (numpy scalars, paths, geometries) are written as strings instead of failing the run at the
    very last line.

    :param run_manifest:    manifest
    :type run_manifest:     dict
    :param path:            output JSON file
    :type path:             str

    :return:                path of the file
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
    Function to accept either a GridContext (uses .projection / .srs) or a plain CRS (WKT string,
    EPSG code, pyproj CRS). Returns (crs, ogr_srs or None).
    """
    projection = getattr(ctx_or_crs, "projection", None)
    if projection is not None:
        return projection, getattr(ctx_or_crs, "srs", None)
    return ctx_or_crs, None


def _layer_name(path: str) -> str:
    """
    Function to use the file stem as layer name, so empty and non-empty checkpoints end up with
    the same layer name (geopandas defaults to the stem).
    """
    return os.path.splitext(os.path.basename(path))[0]


def save_vector_checkpoint(
        path: str,
        geoms: Sequence[BaseGeometry],
        ctx: Any = None,
        attrs_list: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> str:
    """
    Function to save geometries (+ optional per-feature attributes) to a single-layer
    GeoPackage, always overwriting.

    :param path:            output .gpkg
    :type path:             str
    :param geoms:           geometries
    :type geoms:            list of shapely.geometry.base.BaseGeometry
    :param ctx:             GridContext, or a CRS (WKT, EPSG code, pyproj CRS) (default: None)
    :type ctx:              jaeckpy.geo.raster.GridContext, str, int
    :param attrs_list:      one attribute dict per geometry (default: None)
    :type attrs_list:       list of dict

    :return:                path of the file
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
    Function to load geometries and attributes from a GeoPackage checkpoint.

    :param path:        .gpkg file
    :type path:         str

    :return:            geometries and one attribute dict per feature
    :rtype:             tuple of (list of shapely.geometry.base.BaseGeometry, list of dict)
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
    Function to plot a raster with one or more vector layers on top (outlines), for quick QA.

    :param raster_path:     raster
    :type raster_path:      str
    :param vector_path:     vector file(s); missing files are skipped
    :type vector_path:      str, list of str
    :param title:           plot title (default: None)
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
