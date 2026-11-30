"""
digitise_mudslides.py -- downslope-hazard delineation as a plain object with one method
per step.

Two output categories:
  * Release Area  (German: Ausloesungsgebiet) -- the steep source polygons.
  * Runout Strip  (German: Auslaufstreifen)    -- the downslope runout below them.

The category labels written to the output vector can be emitted in English or
German via the `output_in_german` toggle (on __init__, overridable per
write_output call).

    delin = MudslideDigitiser(elevation_file=..., perimeter_file=..., output_vector=...)
    delin.run_all()                        # everything with defaults

    # ...or drive each step yourself, overriding just what you care about:
    delin.threshold_slope(slope_threshold_deg=28)
    delin.polygonize_steep().dissolve().simplify(tolerance_m=5)
    delin.close_polygon_gaps().remove_polygon_holes().filter_area(min_area_m2=200)
    delin.filter_geometries(width_filter=12, length_filter=15)
    delin.compute_strip_lengths().grow_strip().finalize_strip()
    delin.close_perimeter_gaps()
    path = delin.write_output()

The rasters and grid are set up in __init__; steps hold their results as
attributes (self.steep_geoms, self.release_geoms, self.runout_geoms, ...) and
return self so they chain. Nothing is written to disk except the working
rasters the tiled GDAL steps genuinely need (steep mask, poly-id label, strip
mask) and the final output vector -- there's no checkpoint/skip layer.
"""

import os
import tempfile
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as _pandas
import geopandas as _geopandas
from osgeo import gdal
from osgeo import ogr
from scipy.ndimage import binary_erosion
from shapely.geometry import Polygon, MultiPolygon
from shapely.ops import unary_union

from geom_utils import (
    buffer_geoms, dissolve_polygons, smooth_polygons, split_into_parts, simplify_polygons, close_gaps,
    simplify_flush_to_source, enclosed_gap_fills, remove_holes, count_vertices,
    close_gaps_to_perimeter,
)
from raster_utils import (
    resample_raster, create_mask_raster, mask_raster_by_reference,
    polygonize_mask_to_geoms, rasterize_polygons_with_ids, polygon_zonal_values,
    raster_footprint,
)
from dtm_utils import (
    build_terrain_context, derive_from_dtm,
    aspect_to_direction_index, walk_downslope,
    polygon_downslope_length_m, bridge_steep_mask,
)
from natcatcalc import calc_landslide_geom

gdal.UseExceptions()
ogr.UseExceptions()

log = logging.getLogger("downslope_strip")


# Output category labels. Keyed by output_in_german (bool): False -> English,
# True -> German. "field" is the attribute/column name; the other two are the
# values written into it. Edit here to re-word the categories.
CATEGORY_LABELS: Dict[bool, Dict[str, str]] = {
    False: {"field": "Category",  "release": "Release Area",      "runout": "Runout Strip"},
    True:  {"field": "Kategorie", "release": "Ausloesungsgebiet", "runout": "Auslaufstreifen"},
}


class MudslideDigitiser:
    """Steep-area (Release Area) + runout-strip (Runout Strip) delineation
    from a DTM."""

    # ------------------------------------------------------------------
    # setup: rasters + grid go in here
    # ------------------------------------------------------------------
    def __init__(
            self,
            elevation_file: Optional[str] = None,
            slope_file: Optional[str] = None,
            aspect_file: Optional[str] = None,
            perimeter_file: Optional[str] = None,
            output_vector: Optional[str] = None,
            scratch_dir: Optional[str] = None,
            *,
            output_in_german: bool = False,
            target_resolution_m: float = 2.0,
            tile_rows: int = 1024,
            max_strip_distance_m: float = 10.0,
            resample_dtm: bool = True,
            recompute_slope: bool = True,
            recompute_aspect: bool = True,
            enable_plots: bool = False,
            test_area: Optional[str] = None,
        ):
        """
        Function to initialise the delineator: set up scratch paths, prepare the
        working rasters, and open the terrain grid.

        The DTM is optionally resampled and slope/aspect optionally recomputed
        from it; the three working rasters are then opened into a terrain
        context, so after construction the grid, bands and geotransform are
        ready and the step methods can run.

        :param elevation_file:      path to the source DTM (elevation) raster
        :type elevation_file:       str
        :param slope_file:          path to a slope raster; required only when
                                    recompute_slope is False (default: None)
        :type slope_file:           str or None
        :param aspect_file:         path to an aspect raster; required only when
                                    recompute_aspect is False (default: None)
        :type aspect_file:          str or None
        :param perimeter_file:      path to a study-perimeter vector; when None
                                    the DTM footprint is used instead (default: None)
        :type perimeter_file:       str or None
        :param output_vector:       default output path for write_output (default: None)
        :type output_vector:        str or None
        :param scratch_dir:         directory for working rasters; a temp dir is
                                    created when None (default: None)
        :type scratch_dir:          str or None
        :param output_in_german:    emit German category labels when True,
                                    English when False (default: False)
        :type output_in_german:     bool
        :param target_resolution_m: cell size to resample the DTM to (default: 2.0)
        :type target_resolution_m:  float
        :param tile_rows:           tile height in pixels for the tiled loops (default: 1024)
        :type tile_rows:            int
        :param max_strip_distance_m: cap on runout-strip length, feeds the walk
                                    step budget (default: 10.0)
        :type max_strip_distance_m: float
        :param resample_dtm:        resample the DTM before use when True (default: True)
        :type resample_dtm:         bool
        :param recompute_slope:     recompute slope from the DTM when True,
                                    else use slope_file (default: True)
        :type recompute_slope:      bool
        :param recompute_aspect:    recompute aspect from the DTM when True,
                                    else use aspect_file (default: True)
        :type recompute_aspect:     bool

        :param enable_plots:        show plots of intermediate rasters when True
                                    (default: False)
        :type enable_plots:         bool

        :param test_area:           optional geometry (either a path to a shapefile or a GeoDataFrame) to restrict the analysis to a sub-area (default: None)
        :type test_area:            str or None

        :raises ValueError:         if a needed slope/aspect file is missing when
                                    its recompute flag is False
        """
        self.elevation_file = elevation_file
        self.perimeter_file = perimeter_file
        self.output_vector = output_vector
        self.output_in_german = output_in_german
        self.tile_rows = tile_rows
        self.scratch_dir = scratch_dir or tempfile.mkdtemp(prefix="slide_delin_")
        os.makedirs(self.scratch_dir, exist_ok=True)

        # working-raster paths (plain temp files, not checkpoints)
        self._steep_mask_path = os.path.join(self.scratch_dir, "steep_mask.tif")
        self._bridged_mask_path = os.path.join(self.scratch_dir, "steep_mask_bridged.tif")
        self._bridge_len_path = os.path.join(self.scratch_dir, "bridge_length.tif")
        self._label_path = os.path.join(self.scratch_dir, "steep_label.tif")
        self._strip_mask_path = os.path.join(self.scratch_dir, "strip_mask.tif")

        # --- terrain prep: resample DTM, (re)compute slope/aspect ------
        if resample_dtm:
            log.info("Resampling DTM to %s m...", target_resolution_m)
            active_dtm = os.path.join(self.scratch_dir, "dtm.tif")
            resample_raster(elevation_file, active_dtm, gdal.GRA_Bilinear, target_resolution_m)
        else:
            active_dtm = elevation_file

        if recompute_slope:
            log.info("Recomputing slope from DTM...")
            active_slope = os.path.join(self.scratch_dir, "slope.tif")
            derive_from_dtm(active_dtm, active_slope, "slope")
            mask_raster_by_reference(active_slope, active_dtm, tile_rows=tile_rows)
        else:
            active_slope = slope_file

        if recompute_aspect:
            log.info("Recomputing aspect from DTM...")
            active_aspect = os.path.join(self.scratch_dir, "aspect.tif")
            derive_from_dtm(active_dtm, active_aspect, "aspect")
            mask_raster_by_reference(active_aspect, active_dtm, tile_rows=tile_rows)
        else:
            active_aspect = aspect_file

        self.active_dtm_path = active_dtm

        # open + validate grid; ctx carries bands / geotransform / tiling
        self.ctx = build_terrain_context(active_dtm, active_slope, active_aspect,
                                         tile_rows, max_strip_distance_m)
        c = self.ctx
        self.projection = c.projection
        self.geotransform = c.geotransform
        self.x_size, self.y_size = c.x_size, c.y_size
        self.avg_pixel_size = c.avg_pixel_size
        self.global_max_steps = c.global_max_steps
        self.margin = c.margin
        self.tile_starts = c.tile_starts
        self.dtm_band, self.slope_band, self.aspect_band = c.dtm_band, c.slope_band, c.aspect_band
        self.dtm_nodata, self.slope_nodata, self.aspect_nodata = c.dtm_nodata, c.slope_nodata, c.aspect_nodata

        # step results (populated as you go)
        self.steep_mask_path: Optional[str] = None   # set by threshold_slope / bridge_gaps
        self.steep_geoms: Optional[List[Any]] = None  # working steep polygons
        self.release_geoms: Optional[List[Any]] = None  # Release Area (Ausloesungsgebiet)
        self.release_attrs: Optional[List[Dict[str, Any]]] = None
        self.max_steps_by_poly_id: Dict[int, int] = {}
        self.max_steps_lookup: Optional[np.ndarray] = None
        self.runout_geoms: List[Any] = []            # Runout Strip (Auslaufstreifen)

        # plotting
        self.enable_plots = enable_plots

        # testing
        if isinstance(test_area, str):
            self.test_area = _geopandas.read_file(test_area)
        elif isinstance(test_area, _geopandas.GeoDataFrame):
            self.test_area = test_area

    def _require(
            self,
            value: Any,
            what: str,
            step: str,
        ) -> Any:
        """
        Function to guard a step's prerequisite, raising a clear error when an
        earlier step has not populated the value it depends on.

        :param value:   the attribute the step needs; None means "not set yet"
        :type value:    object
        :param what:    human-readable name of the missing prerequisite
        :type what:     str
        :param step:    name of the step performing the check (for the message)
        :type step:     str

        :return:        `value` unchanged, when it is not None
        :rtype:         object

        :raises RuntimeError:   if `value` is None
        """
        if value is None:
            raise RuntimeError(f"{step}() needs {what} first -- call the earlier step.")
        return value

    def _labels(
            self,
            output_in_german: Optional[bool] = None,
        ) -> Dict[str, str]:
        """
        Function to resolve the output category labels for a given language,
        falling back to the object's own setting when none is passed.

        :param output_in_german:    True for German, False for English, or None
                                    to use self.output_in_german (default: None)
        :type output_in_german:     bool or None

        :return:                    label dict with keys 'field', 'release', 'runout'
        :rtype:                     dict of str to str
        """
        german = self.output_in_german if output_in_german is None else output_in_german
        return CATEGORY_LABELS[bool(german)]

    # ==================================================================
    # RELEASE AREA (Ausloesungsgebiet)
    # ==================================================================
    def threshold_slope(
            self,
            slope_threshold_deg: float = 25.0,
        ) -> "MudslideDigitiser":
        """
        Function to threshold the slope raster into a raw steep mask.

        Writes a working GeoTIFF where slope exceeds the threshold and records
        its path on self.steep_mask_path.

        :param slope_threshold_deg: slope cut-off in degrees; cells steeper than
                                    this become steep (default: 25.0)
        :type slope_threshold_deg:  float

        :return:                    self, for chaining
        :rtype:                     MudslideDigitiser
        """
        log.info("Thresholding slope > %s deg...", slope_threshold_deg)
        mask_ds = create_mask_raster(self._steep_mask_path, self.ctx)
        mask_band = mask_ds.GetRasterBand(1)

        # if there is a test area, mask the slope raster to it first
        if hasattr(self, "test_area"):
            log.info("Masking slope raster to test area...")
            if isinstance(self.test_area, _geopandas.GeoDataFrame):
                test_mask_path = os.path.join(self.scratch_dir, "test_mask.tif")
            raster_footprint(self.test_area, test_mask_path, self.ctx)
            mask_raster_by_reference(self.slope_band.GetDataset().GetDescription(),
                                     test_mask_path, tile_rows=self.tile_rows)
            
        total = 0
        for tile_start in self.tile_starts:
            core_rows = min(self.tile_rows, self.y_size - tile_start)
            slope_tile = self.slope_band.ReadAsArray(0, tile_start, self.x_size, core_rows).astype(np.float32)
            steep = slope_tile > slope_threshold_deg
            mask_band.WriteArray(steep.astype(np.uint8), 0, tile_start)
            total += int(steep.sum())
        mask_band.FlushCache()
        mask_ds = None
        log.info("Steep pixels: %d", total)
        self.steep_mask_path = self._steep_mask_path

        if self.enable_plots:
            self.plot_step(f"Steep mask > {slope_threshold_deg} deg", self.steep_mask_path)
        return self

    def bridge_gaps(
            self,
            search_distance_m: float = 6.0,
        ) -> "MudslideDigitiser":
        """
        Function to bridge small downslope gaps (terrace treads) in the steep
        mask, reconnecting slopes broken by terracing.

        Replaces self.steep_mask_path with the bridged mask.

        :param search_distance_m:   maximum distance a bridge may reach across a
                                    downslope gap (default: 6.0)
        :type search_distance_m:    float

        :return:                    self, for chaining
        :rtype:                     MudslideDigitiser

        :raises RuntimeError:       if no steep mask exists yet
        """
        self._require(self.steep_mask_path, "a steep mask", "bridge_gaps")
        log.info("Bridging downslope gaps up to %s m...", search_distance_m)
        total_steep, total_bridge = bridge_steep_mask(
            self._steep_mask_path, self._bridged_mask_path, self._bridge_len_path,
            search_distance_m, self.ctx)
        log.info("Steep pixels after bridging: %d | bridge-fill: %d", total_steep, total_bridge)
        self.steep_mask_path = self._bridged_mask_path
        return self

    def polygonize_steep(
            self,
            buffer_distance_m: float = 2.0,
        ) -> "MudslideDigitiser":
        """
        Function to polygonize the steep mask into candidate polygons.

        Optionally buffers the raw polygons before later dissolve, which helps
        merge near-touching fragments. Populates self.steep_geoms.

        :param buffer_distance_m:   buffer applied to each polygon; 0 disables
                                    buffering (default: 2.0)
        :type buffer_distance_m:    float

        :return:                    self, for chaining
        :rtype:                     MudslideDigitiser

        :raises RuntimeError:       if no steep mask exists yet
        """
        self._require(self.steep_mask_path, "a steep mask", "polygonize_steep")
        log.info("Polygonizing steep mask...")
        geoms = polygonize_mask_to_geoms(self.steep_mask_path, self.ctx)
        log.info("Candidate polygons: %d", len(geoms))
        if buffer_distance_m:
            geoms = buffer_geoms(geoms, buffer_distance_m)
        self.steep_geoms = geoms
        return self

    def dissolve(self) -> "MudslideDigitiser":
        """
        Function to dissolve the current steep polygons together into merged
        blobs.

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "dissolve")
        self.steep_geoms = dissolve_polygons(self.steep_geoms)
        log.info("After dissolve: %d polygons", len(self.steep_geoms))
        return self

    def split_into_parts(self):
        """
        Function to split the current steep polygons into their individual
        parts, so that each polygon is a single connected component.

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "split")
        self.steep_geoms = split_into_parts(self.steep_geoms)
        log.info("After split: %d polygons", len(self.steep_geoms))
        return self

    def simplify(
            self,
            tolerance_m: float = 5.0,
            spike_min_width: float = 0.0,
        ) -> "MudslideDigitiser":
        """
        Function to Douglas-Peucker simplify the current steep polygons.

        Reduces the ~1-vertex-per-pixel boundaries produced by polygonization,
        which keeps downstream buffer-based operations affordable.

        :param tolerance_m:     Douglas-Peucker tolerance in map units (default: 5.0)
        :type tolerance_m:      float
        :param spike_min_width: minimum width below which spikes are removed (default: 2.0)
        :type spike_min_width:  float

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "simplify")
        before = count_vertices(self.steep_geoms)
        self.steep_geoms = simplify_polygons(self.steep_geoms, tolerance_m, spike_min_width)
        after = count_vertices(self.steep_geoms)
        log.info("Simplify: %d -> %d vertices (%.0f%% reduction)",
                 before, after, 100 * (1 - after / max(before, 1)))
        return self

    def smooth(
            self,
            offset: float = 0.25,
            max_angle: float = 180.0,
            iterations: int = 1,
        ) -> "MudslideDigitiser":
        """
        Function to smooth the current steep polygons with Chaikin corner-cutting.

        :param offset:          corner-cutting offset (default: 0.25)
        :type offset:           float
        :param max_angle:       maximum angle (degrees) to smooth (default: 180.0)
        :type max_angle:        float
        :param iterations:      number of smoothing passes (default: 1)
        :type iterations:       int

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "smooth")
        self.steep_geoms = smooth_polygons(self.steep_geoms, offset, max_angle, iterations)
        return self

    def close_polygon_gaps(
            self,
            distance_m: float = 5.0,
        ) -> "MudslideDigitiser":
        """
        Function to close small gaps between steep polygons with a symmetric
        buffer-out / buffer-in operation.

        :param distance_m:      maximum gap width to close (default: 5.0)
        :type distance_m:       float

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "close_polygon_gaps")
        self.steep_geoms = close_gaps(self.steep_geoms, distance_m)
        log.info("After gap-close: %d polygons", len(self.steep_geoms))
        return self

    def remove_polygon_holes(self) -> "MudslideDigitiser":
        """
        Function to drop interior rings (holes) from the current steep polygons.

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "remove_polygon_holes")
        self.steep_geoms = [remove_holes(g) for g in self.steep_geoms]
        return self

    def filter_area(
            self,
            min_area_m2: float = 100.0,
        ) -> "MudslideDigitiser":
        """
        Function to drop steep polygons whose area is below a threshold.

        :param min_area_m2:     minimum polygon area to keep, in square metres (default: 100.0)
        :type min_area_m2:      float

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "filter_area")
        before = len(self.steep_geoms)
        self.steep_geoms = [p for p in self.steep_geoms if p.area >= min_area_m2]
        log.info("Area filter: removed %d, %d remain", before - len(self.steep_geoms), len(self.steep_geoms))
        return self

    def filter_geometries(
            self,
            width_filter: float = 10.0,
            length_filter: float = 10.0,
            crown_deg: float = 45.0,
        ) -> "MudslideDigitiser":
        """
        Function to assign poly_ids and filter polygons by their surface
        geometry, producing the Release Area set.

        Keeps only polygons whose surface WIDTH (along the crown) is at least
        `width_filter` AND whose surface LENGTH (crown to toe, down the slope) is
        at least `length_filter`. Both are 3-D measurements, so slope is already
        accounted for. Degenerate polygons (no resolvable geometry) are dropped.
        Results populate self.release_geoms and self.release_attrs (poly_id,
        width_m, slope_len_m).

        :param width_filter:    minimum surface width across the crown, in metres (default: 10.0)
        :type width_filter:     float
        :param length_filter:   minimum surface length down the slope, in metres (default: 10.0)
        :type length_filter:    float
        :param crown_deg:       crown-classification angle passed through to
                                calc_landslide_geom (default: 45.0)
        :type crown_deg:        float

        :return:                self, for chaining
        :rtype:                 MudslideDigitiser

        :raises RuntimeError:   if there are no steep polygons yet
        """
        self._require(self.steep_geoms, "steep polygons", "filter_geometries")
        log.info("Filtering by surface geometry (width >= %s m, length >= %s m)...",
                 width_filter, length_filter)
        geoms: List[Any] = []
        attrs: List[Dict[str, Any]] = []
        next_id = 1
        removed_small = removed_degenerate = 0
        for part in self.steep_geoms:
            metrics = calc_landslide_geom(part, self.dtm_band, self.dtm_nodata, self.ctx,
                                          crown_deg=crown_deg)
            if metrics is None:
                removed_degenerate += 1
                continue
            width_m, length_m = metrics
            if width_m < width_filter or length_m < length_filter:
                removed_small += 1
                continue
            geoms.append(part)
            attrs.append({"poly_id": next_id,
                          "width_m": round(width_m, 2),
                          "slope_len_m": round(length_m, 2)})
            next_id += 1
        log.info("Geometry filter: removed %d too-small, %d degenerate, %d remain",
                 removed_small, removed_degenerate, len(geoms))
        self.release_geoms = geoms
        self.release_attrs = attrs
        return self

    # ==================================================================
    # RUNOUT STRIP (Auslaufstreifen)
    # ==================================================================
    def compute_strip_lengths(self, ratio=0.5, max_distance_m=10.0,
                                use_downslope_extent=True):
        """Per-polygon downslope strip length -> walk step budget, plus a
        poly-id label raster for grow_strip(). With use_downslope_extent=False
        every polygon gets the full max_distance_m."""
        self._require(self.release_geoms, "filtered polygons", "compute_strip_lengths")
        log.info("Computing per-polygon strip lengths...")
        self.max_steps_by_poly_id = {}
        for geom, attrs in zip(self.release_geoms, self.release_attrs):
            poly_id = attrs["poly_id"]
            if use_downslope_extent:
                dext = polygon_downslope_length_m(geom, self.aspect_band, self.aspect_nodata, self.ctx)
                svals = polygon_zonal_values(geom, self.slope_band, self.slope_nodata, self.ctx)
                attrs["slope_avg"] = float(np.mean(svals)) if svals is not None else -1.0
                strip_len_m = 0.0 if dext is None else min(ratio * dext, max_distance_m)
            else:
                attrs["slope_avg"] = -1.0
                strip_len_m = max_distance_m
            steps = min(int(np.ceil(strip_len_m / self.avg_pixel_size)), self.global_max_steps)
            attrs["strip_steps"] = steps
            self.max_steps_by_poly_id[poly_id] = steps

        max_pid = max(self.max_steps_by_poly_id, default=0)
        self.max_steps_lookup = np.zeros(max_pid + 1, dtype=np.int32)
        for pid, steps in self.max_steps_by_poly_id.items():
            self.max_steps_lookup[pid] = steps

        poly_ids = [a["poly_id"] for a in self.release_attrs]
        rasterize_polygons_with_ids(self.release_geoms, poly_ids, self._label_path, self.ctx)
        log.info("Strip steps -- min: %d, max: %d",
                    min(self.max_steps_by_poly_id.values(), default=0),
                    max(self.max_steps_by_poly_id.values(), default=0))
        return self

    def grow_strip(self):
        """Walk outward from the steep boundary along local aspect (never
        uphill) to build the runout strip mask, honouring each polygon's step
        budget."""
        self._require(self.max_steps_lookup, "strip lengths", "grow_strip")
        log.info("Growing downslope strip mask...")
        label_ds = gdal.Open(self._label_path)
        label_band = label_ds.GetRasterBand(1)
        strip_ds = create_mask_raster(self._strip_mask_path, self.ctx)
        strip_band = strip_ds.GetRasterBand(1)
        total = 0
        for tile_start in self.tile_starts:
            core_rows = min(self.tile_rows, self.y_size - tile_start)
            read_start = max(0, tile_start - self.margin)
            read_end = min(self.y_size, tile_start + core_rows + self.margin)
            read_count = read_end - read_start
            core_offset = tile_start - read_start
            tile_y_size = read_count

            aspect_tile = self.aspect_band.ReadAsArray(0, read_start, self.x_size, read_count).astype(np.float32)
            dtm_tile = self.dtm_band.ReadAsArray(0, read_start, self.x_size, read_count).astype(np.float32)
            label_tile = label_band.ReadAsArray(0, read_start, self.x_size, read_count).astype(np.int32)

            steep_tile = label_tile > 0
            strip_tile = np.zeros_like(steep_tile, dtype=bool)

            if np.any(steep_tile):
                eroded = binary_erosion(steep_tile, structure=np.ones((3, 3)))
                boundary = steep_tile & ~eroded
                del eroded
                brows, bcols = np.where(boundary)
                del boundary
                brows = brows.astype(np.int32)
                bcols = bcols.astype(np.int32)
                if len(brows) > 0:
                    bpids = label_tile[brows, bcols]
                    remaining = self.max_steps_lookup[bpids].copy()
                    dir_idx = aspect_to_direction_index(aspect_tile[brows, bcols])

                    def on_advance(step, idx, next_rows, next_cols, next_elev):
                        strip_tile[next_rows, next_cols] = True
                        remaining[idx] -= 1
                        return remaining[idx] <= 0

                    walk_downslope(brows, bcols, dir_idx, dtm_tile, tile_y_size, self.x_size,
                                    self.global_max_steps, on_advance,
                                    initial_active=remaining > 0)

            strip_tile &= ~steep_tile
            core = strip_tile[core_offset:core_offset + core_rows, :]
            strip_band.WriteArray(core.astype(np.uint8), 0, tile_start)
            total += int(core.sum())

        strip_band.FlushCache()
        strip_ds = None
        label_ds = None
        log.info("Strip pixels: %d", total)
        return self

    def _remove_spurious_holes(self, geom, keep_geoms, max_hole_area_m2):
        """Drop interior rings that are small AND not occupied by a kept geom
        (e.g. a release area). Larger or release-filled cavities are preserved."""
        keep_union = unary_union(keep_geoms) if keep_geoms else None

        def clean(poly):
            good = []
            for ring in poly.interiors:
                hole = Polygon(ring)
                occupied = (keep_union is not None
                            and hole.intersection(keep_union).area
                                > 0.5 * hole.area)          # mostly a release area
                if hole.area >= max_hole_area_m2 or occupied:
                    good.append(ring)                        # keep it
            return Polygon(poly.exterior, good)

        if geom.geom_type == "Polygon":
            return clean(geom)
        if geom.geom_type == "MultiPolygon":
            return MultiPolygon([clean(p) for p in geom.geoms])
        
        return geom

    def finalize_strip(self, buffer_distance_m=2.0, simplify_tolerance_m=5.0, spike_min_width=0.0,
                        gap_close_distance_m=5.0, min_area_m2=100.0, offset=0.25, max_angle=180.0,
                        dissolve=True, remove_holes_=True, simplify=True, SMOOTH=False,
                        fill_enclosed=True):
        """Polygonize -> dissolve -> drop holes -> simplify-flush -> area-filter
        the strip mask, kept flush to its Release Area. Populates
        self.runout_geoms (the Runout Strip)."""
        log.info("Polygonizing runout strip...")
        strip = polygonize_mask_to_geoms(self._strip_mask_path, self.ctx)
        if strip and buffer_distance_m:
            strip = buffer_geoms(strip, buffer_distance_m)
        log.info("Raw strip polygons: %d", len(strip))

        if dissolve and strip:
            strip = dissolve_polygons(strip)
        if remove_holes_:
            strip = [remove_holes(g) for g in strip]
        if simplify and strip:
            before = count_vertices(strip)
            strip = simplify_flush_to_source(
                strip, self.release_geoms,
                simplify_tolerance_m, gap_close_distance_m, spike_min_width=spike_min_width, offset=offset, max_angle=max_angle, SMOOTH=SMOOTH)
            log.info("Strip simplify: %d -> %d vertices", before, count_vertices(strip))
        strip = [p for p in strip if p.area >= min_area_m2]

        if fill_enclosed:
            fills = enclosed_gap_fills(self.release_geoms + strip,
                                    subtract_geoms=self.release_geoms)
            if fills:
                log.info("Filling %d enclosed gap(s) into the strip.", len(fills))
                strip = dissolve_polygons(strip + fills)

        # FINAL hole cleanup: runs after every op that can (re)introduce holes.
        # Only removes interior rings that (a) are small and (b) are not occupied
        # by a release area, so the intentional release-area cavity is preserved.
        if remove_holes_:
            strip = [
                self._remove_spurious_holes(
                    g,
                    keep_geoms=self.release_geoms,
                    max_hole_area_m2=min_area_m2,   # or a dedicated threshold
                )
                for g in strip
            ]

        log.info("Final strip polygons: %d", len(strip))
        self.runout_geoms = strip
        return self

    # ==================================================================
    # PERIMETER + OUTPUT
    # ==================================================================
    def close_perimeter_gaps(
            self,
            distance_m: float = 5.0,
            footprint_res_m: float = 10.0,
            footprint_simplify_m: float = 2.0,
        ) -> "MudslideDigitiser":
        """
        Function to close slivers between the polygons and the study-area
        boundary.

        The boundary is the perimeter file if one was given, otherwise the DTM
        valid-data footprint. Both categories are closed together and split back
        out by count, so a sliver is attributed to whichever category borders it.

        :param distance_m:              maximum sliver width to close, in metres (default: 5.0)
        :type distance_m:               float
        :param footprint_res_m:         resolution to coarsen the DTM mask to
                                        when tracing the footprint (default: 10.0)
        :type footprint_res_m:          float
        :param footprint_simplify_m:    tolerance to thin the traced footprint
                                        outline, in map units (default: 2.0)
        :type footprint_simplify_m:     float

        :return:                        self, for chaining
        :rtype:                         MudslideDigitiser

        :raises RuntimeError:           if the Release Area has not been produced yet
        """
        self._require(self.release_geoms, "filtered polygons", "close_perimeter_gaps")
        if self.perimeter_file:
            log.info("Closing perimeter gaps against %s", self.perimeter_file)
            gdf = _geopandas.read_file(self.perimeter_file)
            if gdf.crs is not None and gdf.crs != self.projection:
                gdf = gdf.to_crs(self.projection)
            perimeter = gdf.geometry.unary_union
        else:
            log.info("Closing perimeter gaps against the DTM footprint...")
            perimeter = raster_footprint(self.active_dtm_path,
                                         target_res_m=footprint_res_m,
                                         simplify_tolerance=footprint_simplify_m)

        combined = close_gaps_to_perimeter(
            self.release_geoms + self.runout_geoms, perimeter, distance_m)
        n = len(self.release_geoms)
        self.release_geoms = combined[:n]
        self.runout_geoms = combined[n:]
        log.info("Perimeter gaps closed on %d polygons.", len(combined))
        return self

    def export_geometries(
            self,
        ):
        """
        Function to export any intermediate geometries to GeoPackage or shapefile for inspection.
        """

        # Export steep polygons
        if self.steep_geoms:
            steep_gdf = _geopandas.GeoDataFrame(geometry=self.steep_geoms, crs=self.projection)
            steep_gdf.to_file(os.path.join(self.scratch_dir, "steep_polygons.gpkg"), driver="GPKG")

    def write_output(
            self,
            output_vector: Optional[str] = None,
            output_in_german: Optional[bool] = None,
        ) -> str:
        """
        Function to combine both categories, link each Runout Strip to its
        Release Area, and write the output vector.

        Each strip is attributed to the Release Area with which it shares the
        longest edge (falling back to a thin buffer intersection when they are
        not exactly flush). Category labels follow `output_in_german`.

        :param output_vector:       output path; falls back to the one set on the
                                    object when None (default: None)
        :type output_vector:        str or None
        :param output_in_german:    True for German labels, False for English, or
                                    None to use the object's setting (default: None)
        :type output_in_german:     bool or None

        :return:                    path to the written output vector
        :rtype:                     str

        :raises ValueError:         if no output path is available
        :raises RuntimeError:       if the Release Area has not been produced yet
        """
        out = output_vector or self.output_vector
        if out is None:
            raise ValueError("no output_vector given (in write_output or __init__)")
        self._require(self.release_geoms, "filtered polygons", "write_output")

        labels = self._labels(output_in_german)
        cat_field = labels["field"]

        out_type = os.path.splitext(out)[1].lstrip(".").lower() or "gpkg"
        release_gdf = _geopandas.GeoDataFrame(
            {"poly_id": [a["poly_id"] for a in self.release_attrs]},
            geometry=self.release_geoms, crs=self.projection)
        sindex = release_gdf.sindex
        slope_avg = {a["poly_id"]: a.get("slope_avg", -1.0) for a in self.release_attrs}

        link_tol, link_min_share = 1.0, 0.05

        def shared_edge_m(strip_geom: Any, source_geom: Any) -> float:
            touch = strip_geom.intersection(source_geom)
            if not touch.is_empty and touch.length > 0:
                return touch.length
            probe = strip_geom.buffer(link_tol)
            return probe.intersection(source_geom).area / link_tol

        def link(strip_geom: Any) -> Tuple[Optional[int], List[int]]:
            probe = strip_geom.buffer(link_tol)
            try:
                cands = sindex.query(probe, predicate="intersects")
            except TypeError:
                cands = sindex.intersection(probe.bounds)
            scored = []
            for i in cands:
                s = shared_edge_m(strip_geom, release_gdf.geometry.iloc[i])
                if s > 0:
                    scored.append((s, int(release_gdf["poly_id"].iloc[i])))
            if not scored:
                return None, []
            scored.sort(reverse=True)
            cutoff = scored[0][0] * link_min_share
            kept = [pid for s, pid in scored if s >= cutoff]
            return kept[0], kept

        records: List[Dict[str, Any]] = []
        geoms: List[Any] = []
        for geom, attrs in zip(self.release_geoms, self.release_attrs):
            records.append({
                cat_field: labels["release"],
                "poly_id": attrs["poly_id"],
                "width_m": attrs.get("width_m"),
                "slope_len_m": attrs.get("slope_len_m"),
                "slope_avg": slope_avg.get(attrs["poly_id"]),
            })
            geoms.append(geom)

        n_unlinked = 0
        for geom in self.runout_geoms:
            src_id, _ = link(geom)          # still find the parent; keep only the best one
            n_unlinked += src_id is None
            records.append({
                cat_field: labels["runout"],
                "poly_id": src_id,          # strip inherits its parent's id
                "width_m": None,
                "slope_len_m": None,
                "slope_avg": slope_avg.get(src_id),
            })
            geoms.append(geom)
        if n_unlinked:
            log.warning("%d strip polygon(s) linked to no source.", n_unlinked)

        if os.path.exists(out):
            if out_type == "shp":
                ogr.GetDriverByName("ESRI Shapefile").DeleteDataSource(out)
            else:
                os.remove(out)
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        gdf = _geopandas.GeoDataFrame(_pandas.DataFrame(records), geometry=geoms, crs=self.projection)
        driver = "GPKG" if out_type == "gpkg" else "ESRI Shapefile"
        gdf.to_file(out, driver=driver,
                    layer="release_and_runout" if out_type == "gpkg" else None)
        log.info("Wrote %d features (%s labels) -> %s",
                 len(gdf), "German" if bool(labels is CATEGORY_LABELS[True]) else "English", out)
        return out

    # ------------------------------------------------------------------
    # optional QA plot
    # ------------------------------------------------------------------
    def plot_step(
                self,
                title: str,
                ra_g: Optional["_geopandas.GeoDataFrame"] = None,
                rs_g: Optional["_geopandas.GeoDataFrame"] = None,
                color_by: str = "in_forest",
                points_g: Optional["_geopandas.GeoDataFrame"] = None,
                stream_mask_arr: Optional[np.ndarray] = None,
                gt: Optional[Sequence[float]] = None,
                grid_shape: Optional[Tuple[int, int]] = None,
                xlim: Optional[Tuple[float, float]] = None,
                ylim: Optional[Tuple[float, float]] = None,
            ) -> None:
            """
            Function to draw one comparison figure for a step, with fixed colours so
            every step is visually comparable.
    
            :param title:           figure title
            :type title:            str
            :param ra_g:            release-area layer to draw, or None
            :type ra_g:             geopandas.GeoDataFrame or None
            :param rs_g:            runout-strip layer to draw, or None
            :type rs_g:             geopandas.GeoDataFrame or None
            :param color_by:        column mapped through the fixed cmap
                                    (in_forest or an IK column) (default: "in_forest")
            :type color_by:         str
            :param points_g:        point layer to overplot, or None
            :type points_g:         geopandas.GeoDataFrame or None
            :param stream_mask_arr: stream mask to underplot, or None
            :type stream_mask_arr:  numpy.ndarray or None
            :param gt:              geotransform for the stream mask extent, or None
            :type gt:               sequence of float or None
            :param grid_shape:      (rows, cols) of the stream mask, or None
            :type grid_shape:       tuple of (int, int) or None
            :param xlim:            x-axis limits, or None for auto (default: None)
            :type xlim:             tuple of (float, float) or None
            :param ylim:            y-axis limits, or None for auto (default: None)
            :type ylim:             tuple of (float, float) or None
    
            :return:                None
            :rtype:                 None
            """
            import matplotlib.pyplot as _pyplot
    
            forest_cmap = {True: "#2e7d32", False: "#c8a25a"}
            ik_cmap = {0: "#d0d0d0", 1: "#ffd24d", 2: "#e8802b", 3: "#c62828"}
            cmap = forest_cmap if color_by == "in_forest" else ik_cmap
    
            fig, ax = _pyplot.subplots(figsize=(7, 7))
            if stream_mask_arr is not None and gt is not None:
                ax.imshow(np.where(stream_mask_arr, 1, np.nan),
                          extent=(gt[0], gt[0] + grid_shape[1] * gt[1],
                                  gt[3] + grid_shape[0] * gt[5], gt[3]),
                          cmap="cool", alpha=0.6, zorder=1)
    
            for _label, g, alpha, hatch in (("RA", ra_g, 0.85, None), ("RS", rs_g, 0.55, "///")):
                if g is None or not len(g):
                    continue
                colors = g[color_by].map(cmap).fillna("#999999") if color_by in g.columns else "#999999"
                g.plot(ax=ax, color=colors, edgecolor="black", linewidth=0.3,
                       alpha=alpha, hatch=hatch, zorder=2)
    
            if points_g is not None and len(points_g):
                points_g.plot(ax=ax, color="black", markersize=8, zorder=3)
    
            if xlim:
                ax.set_xlim(*xlim)
            if ylim:
                ax.set_ylim(*ylim)
            ax.set_aspect("equal")
            ax.set_title(title)
            _pyplot.tight_layout()
            _pyplot.show()

    # ==================================================================
    # convenience
    # ==================================================================
    def run_all(
            self,
            *,
            slope_threshold_deg: float = 25.0,
            bridge: bool = False,
            bridge_distance_m: float = 6.0,
            buffer_distance_m: float = 2.0,
            simplify_tolerance_m: float = 5.0,
            gap_close_distance_m: float = 5.0,
            min_area_m2: float = 200.0,
            width_filter: float = 10.0,
            length_filter: float = 10.0,
            crown_deg: float = 45.0,
            grow_runout: bool = True,
            strip_ratio: float = 0.5,
            max_strip_distance_m: float = 10.0,
            close_perimeter: bool = True,
        ) -> str:
        """
        Function to run the whole delineation sequence with sensible defaults.

        Override any knob by name, or skip this and call the steps yourself. The
        output language follows self.output_in_german.

        :param slope_threshold_deg: slope cut-off in degrees for the steep mask (default: 25.0)
        :type slope_threshold_deg:  float
        :param bridge:              bridge terrace gaps before polygonizing when True (default: False)
        :type bridge:               bool
        :param bridge_distance_m:   maximum bridge reach, in metres (default: 6.0)
        :type bridge_distance_m:    float
        :param buffer_distance_m:   polygon buffer before dissolve, in metres (default: 2.0)
        :type buffer_distance_m:    float
        :param simplify_tolerance_m: Douglas-Peucker tolerance, in map units (default: 5.0)
        :type simplify_tolerance_m: float
        :param gap_close_distance_m: gap-close distance, in metres (default: 5.0)
        :type gap_close_distance_m: float
        :param min_area_m2:         minimum polygon area to keep, in square metres (default: 200.0)
        :type min_area_m2:          float
        :param width_filter:        minimum surface width across the crown, in metres (default: 10.0)
        :type width_filter:         float
        :param length_filter:       minimum surface length down the slope, in metres (default: 10.0)
        :type length_filter:        float
        :param crown_deg:           crown-classification angle, in degrees (default: 45.0)
        :type crown_deg:            float
        :param grow_runout:         grow and finalize the runout strip when True (default: True)
        :type grow_runout:          bool
        :param strip_ratio:         fraction of downslope extent used as strip length (default: 0.5)
        :type strip_ratio:          float
        :param max_strip_distance_m: cap on strip length, in metres (default: 10.0)
        :type max_strip_distance_m: float
        :param close_perimeter:     close perimeter slivers when True (default: True)
        :type close_perimeter:      bool

        :return:                    path to the written output vector
        :rtype:                     str
        """
        self.threshold_slope(slope_threshold_deg)
        if bridge:
            self.bridge_gaps(bridge_distance_m)
        self.polygonize_steep(buffer_distance_m)
        self.dissolve()
        self.simplify(simplify_tolerance_m)
        self.close_polygon_gaps(gap_close_distance_m)
        self.remove_polygon_holes()
        self.filter_area(min_area_m2)
        self.filter_geometries(width_filter, length_filter, crown_deg)
        if grow_runout:
            self.compute_strip_lengths(strip_ratio, max_strip_distance_m)
            self.grow_strip()
            self.finalize_strip(buffer_distance_m, simplify_tolerance_m,
                                gap_close_distance_m, min_area_m2)
        if close_perimeter:
            self.close_perimeter_gaps(gap_close_distance_m)
        return self.write_output()
