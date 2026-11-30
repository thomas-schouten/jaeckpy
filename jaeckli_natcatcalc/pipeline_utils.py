"""
pipeline_utils -- run control for the downslope-hazard delineation pipeline.

Everything that is *about* the run rather than about the terrain:

  * step gating       step_done / require_step -- decide whether a step
                      recomputes, loads its cached result, or is skipped
  * run manifest      new_manifest / record / save_manifest
  * checkpoints       save_vector_checkpoint / load_vector_checkpoint
  * QA                visualize_result

None of this knows anything about slope, aspect or flow directions, and it
does not import dtm_utils: save_vector_checkpoint takes a GridContext only
to read a CRS off it, and accepts a plain CRS/WKT just as happily. That
keeps the dependency one-way -- the pipeline script imports both, the two
modules stay independent of each other.
"""

import os
import json
import logging
from datetime import datetime

import numpy as _numpy
import pandas as _pandas
import geopandas as _geopandas
import matplotlib.pyplot as _pyplot
import cmcrameri as _cmcrameri  # noqa: F401  (registers the "cmc.*" colormaps used below)
from osgeo import gdal as _gdal, ogr as _ogr

_gdal.UseExceptions()
_ogr.UseExceptions()

log = logging.getLogger("downslope_strip.pipeline")


# ----------------------------------------------------------------------
# Step gating.
# ----------------------------------------------------------------------
def step_done(enabled, skip_existing, *paths):
    """True only if this step is enabled AND skip_existing is on AND
    every one of its checkpoint paths already exists -- i.e. it's safe
    to load the cached result instead of recomputing. A disabled step
    always returns False here, which is what makes the ENABLE_* flag
    override the checkpoint system: the step then falls through to its
    own pass-through/compute branch instead of being loaded as-is."""
    return enabled and skip_existing and all(os.path.exists(p) for p in paths)


def require_step(enabled, step_name):
    """Some steps have no sensible pass-through. Stop the script early
    rather than continuing with an empty/undefined result."""
    if not enabled:
        raise SystemExit(
            f"{step_name} is disabled but has no pass-through -- enable it to continue."
        )


# ----------------------------------------------------------------------
# Run manifest.
# ----------------------------------------------------------------------
def new_manifest(config=None):
    """Fresh manifest dict, same shape the pipeline already writes:
    {"config": {...}, "steps": {...}}."""
    return {
        "started": datetime.now().isoformat(timespec="seconds"),
        "config": dict(config or {}),
        "steps": {},
    }


def record(run_manifest, step_name, **kwargs):
    """Record what a step produced into the in-memory run manifest."""
    run_manifest["steps"][step_name] = kwargs


def save_manifest(run_manifest, path):
    """Write the manifest to JSON. Non-serialisable values (numpy scalars,
    Paths, geometries) are coerced to str rather than blowing up a run at
    the very last line."""
    run_manifest = dict(run_manifest)
    run_manifest["finished"] = datetime.now().isoformat(timespec="seconds")
    with open(path, "w") as fh:
        json.dump(run_manifest, fh, indent=2, default=str)
    log.info("  Saved manifest: %s", path)
    return path


# ----------------------------------------------------------------------
# Vector checkpoints.
# ----------------------------------------------------------------------
def _crs_of(ctx_or_crs):
    """Accept either a GridContext (uses .projection / .srs) or a plain
    CRS -- WKT string, EPSG code, pyproj CRS. Returns (crs, ogr_srs)."""
    projection = getattr(ctx_or_crs, "projection", None)
    if projection is not None:
        return projection, getattr(ctx_or_crs, "srs", None)
    return ctx_or_crs, None


def _layer_name(path):
    """Use the file stem as the layer name so that empty and non-empty
    checkpoints end up with the same layer -- geopandas defaults to the
    stem, the OGR fallback below used to hardcode 'data'."""
    return os.path.splitext(os.path.basename(path))[0]


def save_vector_checkpoint(path, geoms, ctx=None, attrs_list=None):
    """Save shapely geometries (+ optional per-feature attribute dicts)
    to a single-layer GeoPackage at path, always overwriting."""
    crs, srs = _crs_of(ctx)
    layer = _layer_name(path)

    if os.path.exists(path):
        os.remove(path)

    if not geoms:
        # geopandas needs at least a schema; write an empty layer via OGR.
        if srs is None:
            from osgeo import osr as _osr
            srs = _osr.SpatialReference()
            srs.ImportFromWkt(crs)
        driver = _ogr.GetDriverByName("GPKG")
        ds = driver.CreateDataSource(path)
        ds.CreateLayer(layer, srs=srs, geom_type=_ogr.wkbMultiPolygon)
        ds = None
        log.info("  Saved checkpoint: %s (0 features)", path)
        return path

    df = _pandas.DataFrame(attrs_list) if attrs_list else _pandas.DataFrame(index=range(len(geoms)))
    gdf = _geopandas.GeoDataFrame(df, geometry=list(geoms), crs=crs)
    gdf.to_file(path, layer=layer, driver="GPKG")
    log.info("  Saved checkpoint: %s (%d features)", path, len(geoms))
    return path


def load_vector_checkpoint(path):
    """Load shapely geometries + attributes from a GeoPackage checkpoint.
    Returns (geoms, attrs_list); attrs_list holds a dict per feature."""
    gdf = _geopandas.read_file(path)
    geoms = list(gdf.geometry)
    attrs_list = gdf.drop(columns="geometry").to_dict("records")
    log.info("  Loaded checkpoint: %s (%d features)", path, len(geoms))
    return geoms, attrs_list


# ----------------------------------------------------------------------
# QA plotting.
# ----------------------------------------------------------------------
def visualize_result(raster_path, vector_path, title=None):
    ds = _gdal.Open(raster_path)
    arr = ds.GetRasterBand(1).ReadAsArray()

    # Compute raster extent from geotransform
    gt = ds.GetGeoTransform()
    extent = (
        gt[0],
        gt[0] + ds.RasterXSize * gt[1],
        gt[3] + ds.RasterYSize * gt[5],
        gt[3],
    )

    fig, ax = _pyplot.subplots(figsize=(8, 6))

    # Plot raster in real-world coordinates
    ax.imshow(arr, cmap="Blues", extent=extent)

    # Plot polygons
    if vector_path:
        if not isinstance(vector_path, list):
            vector_path = [vector_path]

        colours = _pyplot.get_cmap("cmc.batlow")(_numpy.linspace(0, 1, len(vector_path)))

        for colour, path in zip(colours, vector_path):
            if os.path.exists(path):
                gdf = _geopandas.read_file(path)
                gdf.plot(ax=ax, edgecolor=colour, facecolor="none", linewidth=1.5)

    if title:
        _pyplot.title(title)

    _pyplot.show()
