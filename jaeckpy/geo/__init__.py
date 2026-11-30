"""
Geo: Raster- und Vektorverarbeitung mit GDAL/shapely, Geländeanalyse (Hangneigung,
Exposition, Fliesswege hangabwärts), Steuerung mehrstufiger Abläufe, Koordinatenumrechnung.

Untermodule (werden erst bei Gebrauch geladen, ``convert`` funktioniert also auch ohne GDAL):

- ``geometry``: Polygone bereinigen, Lücken schliessen, vereinfachen (shapely)
- ``raster``: Rasterraster, Umrechnen, Masken, Raster <-> Vektor (GDAL)
- ``terrain``: Neigung/Exposition, Wege hangabwärts, Überbrücken steiler Flächen (GDAL)
- ``pipeline``: Schritte steuern, Protokoll, Zwischenstände, Kontrollgrafiken
- ``convert``: LV95 <-> WGS84, LandXML -> KML
"""
from .._lazy import lazy_dir, lazy_getattr

_LAZY = {
    # submodules
    "geometry": ".geometry:", "raster": ".raster:", "terrain": ".terrain:",
    "pipeline": ".pipeline:", "convert": ".convert:",
    # convert
    "lv95_to_wgs84": ".convert", "wgs84_to_lv95": ".convert", "landxml_to_kml": ".convert",
    # geometry
    "make_valid": ".geometry", "dissolve_geoms": ".geometry", "split_into_parts": ".geometry",
    "remove_holes": ".geometry", "collect_vertices": ".geometry", "count_vertices": ".geometry",
    "morphological_open": ".geometry", "morphological_close": ".geometry", "buffer_geoms": ".geometry",
    "remove_spikes": ".geometry", "simplify_polygons": ".geometry", "close_gaps": ".geometry",
    "dissolve_polygons": ".geometry", "simplify_flush_to_source": ".geometry",
    "enclosed_gap_fills": ".geometry", "close_gaps_to_perimeter": ".geometry",
    # raster
    "GridContext": ".raster", "build_grid_context": ".raster", "assert_rasters_aligned": ".raster",
    "tile_windows": ".raster", "ogr_to_shapely": ".raster", "shapely_to_ogr": ".raster",
    "resample_raster": ".raster", "create_mask_raster": ".raster", "mask_raster_by_reference": ".raster",
    "polygonize_mask_to_geoms": ".raster", "polygon_zonal_values": ".raster",
    "rasterize_polygons_with_ids": ".raster", "raster_footprint": ".raster",
    # terrain
    "TerrainContext": ".terrain", "build_terrain_context": ".terrain", "derive_from_dtm": ".terrain",
    "mask_derived_by_dtm": ".terrain", "aspect_to_direction_index": ".terrain",
    "walk_downslope": ".terrain", "polygon_downslope_length_m": ".terrain", "bridge_steep_mask": ".terrain",
    # pipeline
    "step_done": ".pipeline", "require_step": ".pipeline", "new_manifest": ".pipeline",
    "record": ".pipeline", "save_manifest": ".pipeline", "save_vector_checkpoint": ".pipeline",
    "load_vector_checkpoint": ".pipeline", "visualize_result": ".pipeline",
}

__getattr__ = lazy_getattr(__name__, _LAZY)
__dir__ = lazy_dir(globals(), _LAZY)
__all__ = sorted(_LAZY)
