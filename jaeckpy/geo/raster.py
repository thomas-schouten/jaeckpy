"""
Allgemeine Rasterverarbeitung mit GDAL (ohne Bezug zu Neigung oder Exposition).

- ``GridContext``: gemeinsame Angaben zum Raster (Koordinatensystem, Lage, Grösse, Kacheln)
- Umrechnen: :func:`resample_raster`, :func:`mask_raster_by_reference`
- Masken: :func:`create_mask_raster`
- Raster <-> Vektor: :func:`polygonize_mask_to_geoms`, :func:`rasterize_polygon_mask`,
  :func:`rasterize_polygons_with_ids`, :func:`polygon_zonal_values`, :func:`raster_footprint`
"""

# Standard libraries
import os
import logging
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

# Third-party libraries
import numpy as np
from osgeo import gdal, ogr, osr
from scipy.ndimage import binary_dilation
from shapely import wkb as shapely_wkb
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

# Local libraries
from .geometry import dissolve_geoms, make_valid

# Type aliases
GeoTransform = Tuple[float, float, float, float, float, float]
PixelWindow = Tuple[int, int, int, int, GeoTransform]          # col, row, width, height, sub-geotransform

gdal.UseExceptions()
ogr.UseExceptions()

log = logging.getLogger("downslope_strip.raster")

gtiff_driver = gdal.GetDriverByName("GTiff")


# ----------------------------------------------------------------------
# Grid context -- the shared raster facts every step needs.
# ----------------------------------------------------------------------
@dataclass
class GridContext:
    """
    Angaben zum Arbeitsraster, unabhängig davon, was die Bänder bedeuten. Erstellen mit
    :func:`build_grid_context`; ``jaeckpy.geo.terrain.TerrainContext`` erweitert sie um
    Höhenmodell, Neigung und Exposition. Alle Funktionen dieses Moduls akzeptieren beide.

    :param srs:             Koordinatensystem
    :type srs:              osgeo.osr.SpatialReference
    :param projection:      Projektion als WKT
    :type projection:       str
    :param geotransform:    GDAL-Geotransformation
    :type geotransform:     tuple of float
    :param x_size:          Anzahl Spalten
    :type x_size:           int
    :param y_size:          Anzahl Zeilen
    :type y_size:           int
    :param pixel_size_x:    Pixelbreite in m
    :type pixel_size_x:     float
    :param pixel_size_y:    Pixelhöhe in m (positiv)
    :type pixel_size_y:     float
    :param avg_pixel_size:  mittlere Pixelgrösse in m
    :type avg_pixel_size:   float
    :param tile_rows:       Zeilen pro Kachel
    :type tile_rows:        int
    :param tile_starts:     erste Zeile jeder Kachel
    :type tile_starts:      list of int
    """
    srs: Any
    projection: str
    geotransform: GeoTransform
    x_size: int
    y_size: int
    pixel_size_x: float
    pixel_size_y: float
    avg_pixel_size: float
    tile_rows: int
    tile_starts: List[int]


def grid_fields(
        ds: gdal.Dataset,
        tile_rows: int,
    ) -> Dict[str, Any]:
    """
    Liest die GridContext-Angaben aus einem geöffneten Raster (als dict).

    :param ds:          geöffnetes Raster
    :type ds:           osgeo.gdal.Dataset
    :param tile_rows:   Zeilen pro Kachel
    :type tile_rows:    int

    :return:            Angaben
    :rtype:             dict
    """
    geotransform = ds.GetGeoTransform()
    projection = ds.GetProjection()
    pixel_size_x = geotransform[1]
    pixel_size_y = abs(geotransform[5])
    x_size, y_size = ds.RasterXSize, ds.RasterYSize

    srs = osr.SpatialReference()
    srs.ImportFromWkt(projection)

    return dict(
        srs=srs, projection=projection, geotransform=geotransform,
        x_size=x_size, y_size=y_size,
        pixel_size_x=pixel_size_x, pixel_size_y=pixel_size_y,
        avg_pixel_size=(pixel_size_x + pixel_size_y) / 2.0,
        tile_rows=tile_rows,
        tile_starts=list(range(0, y_size, tile_rows)),
    )


def build_grid_context(
        raster_path: str,
        tile_rows: int,
    ) -> GridContext:
    """
    Erstellt den GridContext eines einzelnen Rasters.

    :param raster_path: Raster
    :type raster_path:  str
    :param tile_rows:   Zeilen pro Kachel
    :type tile_rows:    int

    :return:            Rasterangaben
    :rtype:             GridContext
    """
    ds = gdal.Open(raster_path)
    ctx = GridContext(**grid_fields(ds, tile_rows))
    log.info("Raster size: %s x %s @ %s x %s m",
             ctx.x_size, ctx.y_size, ctx.pixel_size_x, ctx.pixel_size_y)
    return ctx


def assert_rasters_aligned(
        datasets: Dict[str, gdal.Dataset],
        tolerance: float = 1e-6,
    ) -> None:
    """
    Prüft, ob Raster dasselbe Pixelraster haben. Verschobene Raster würden sonst ohne
    Fehlermeldung falsche Resultate liefern.

    :param datasets:    geöffnete Raster nach Name; das erste ist die Referenz
    :type datasets:     dict of osgeo.gdal.Dataset
    :param tolerance:   erlaubte Abweichung der Geotransformation (Standard: 1e-6)
    :type tolerance:    float

    :raises RuntimeError: bei unterschiedlicher Grösse oder Lage
    """
    names = list(datasets.keys())
    ref_ds = datasets[names[0]]
    ref_size = (ref_ds.RasterXSize, ref_ds.RasterYSize)
    ref_gt = ref_ds.GetGeoTransform()
    for name in names[1:]:
        ds = datasets[name]
        size = (ds.RasterXSize, ds.RasterYSize)
        if size != ref_size:
            raise RuntimeError(f"Raster size mismatch: {names[0]}={ref_size} vs {name}={size}")
        gt = ds.GetGeoTransform()
        if any(abs(a - b) > tolerance for a, b in zip(gt, ref_gt)):
            raise RuntimeError(f"Raster geotransform mismatch: {names[0]}={ref_gt} vs {name}={gt}")
    log.info("Raster alignment check passed for: %s", ", ".join(names))


def tile_windows(
        ctx: GridContext,
        margin: int = 0,
    ) -> Iterator[Tuple[int, int, int, int, int]]:
    """
    Durchläuft die Kacheln, optional mit `margin` Zeilen Überlappung auf jeder Seite.

    :param ctx:             Rasterangaben
    :type ctx:              GridContext
    :param margin:          Überlappung in Zeilen (Standard: 0)
    :type margin:           int

    :return:                pro Kachel (tile_start, core_rows, read_row_start, read_row_count, core_offset)
    :rtype:                 iterator of tuple of int
    """
    for tile_start in ctx.tile_starts:
        core_rows = min(ctx.tile_rows, ctx.y_size - tile_start)
        read_row_start = max(0, tile_start - margin)
        read_row_end = min(ctx.y_size, tile_start + core_rows + margin)
        yield (tile_start, core_rows, read_row_start,
               read_row_end - read_row_start, tile_start - read_row_start)


# ----------------------------------------------------------------------
# OGR <-> shapely bridge.
# ----------------------------------------------------------------------
def ogr_to_shapely(ogr_geom: ogr.Geometry) -> BaseGeometry:
    """
    Wandelt eine OGR-Geometrie in shapely um.

    :param ogr_geom:    OGR-Geometrie
    :type ogr_geom:     osgeo.ogr.Geometry

    :return:            shapely-Geometrie
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    return shapely_wkb.loads(bytes(ogr_geom.ExportToWkb()))


def shapely_to_ogr(geom: BaseGeometry) -> ogr.Geometry:
    """
    Wandelt eine shapely-Geometrie in OGR um.

    :param geom:        shapely-Geometrie
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            OGR-Geometrie
    :rtype:             osgeo.ogr.Geometry
    """
    return ogr.CreateGeometryFromWkb(geom.wkb)


# ----------------------------------------------------------------------
# Warping / mask creation.
# ----------------------------------------------------------------------
def resample_raster(
        src_path: str,
        out_path: str,
        resample_alg: str,
        target_res_m: float,
    ) -> None:
    """
    Rechnet ein Raster auf eine neue Auflösung um (GeoTIFF, LZW-komprimiert). Eine bestehende
    Ausgabedatei wird überschrieben.

    :param src_path:        Eingaberaster
    :type src_path:         str
    :param out_path:        Ausgaberaster
    :type out_path:         str
    :param resample_alg:    Methode, z.B. "average", "bilinear", "near"
    :type resample_alg:     str
    :param target_res_m:    Pixelgrösse in m
    :type target_res_m:     float

    :raises RuntimeError:   wenn gdal.Warp fehlschlägt
    """
    if os.path.exists(out_path):
        os.remove(out_path)
    warp_options = gdal.WarpOptions(
        xRes=target_res_m, yRes=target_res_m, resampleAlg=resample_alg,
        format="GTiff", creationOptions=["COMPRESS=LZW", "TILED=YES"],
    )
    ds = gdal.Warp(out_path, src_path, options=warp_options, cropToCutline=True, dstAlpha=True)
    if ds is None:
        raise RuntimeError(f"gdal.Warp failed for {src_path} -> {out_path}")
    ds = None


def create_mask_raster(
        path: str,
        ctx: GridContext,
        dtype: int = gdal.GDT_Byte,
    ) -> gdal.Dataset:
    """
    Erstellt ein leeres Maskenraster (alles 0) auf dem Raster von `ctx` und gibt es zum
    Schreiben geöffnet zurück. Eine bestehende Datei wird überschrieben.

    :param path:            Ausgaberaster
    :type path:             str

    :param ctx:             Rasterangaben
    :type ctx:              GridContext
    :param dtype:           GDAL-Datentyp (Standard: gdal.GDT_Byte)
    :type dtype:            int

    :return:                geöffnetes Raster
    :rtype:                 osgeo.gdal.Dataset
    """
    if os.path.exists(path):
        os.remove(path)
    ds = gtiff_driver.Create(path, ctx.x_size, ctx.y_size, 1, dtype,
                             options=["COMPRESS=LZW", "TILED=YES"])
    ds.SetGeoTransform(ctx.geotransform)
    ds.SetProjection(ctx.projection)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(0)
    band.Fill(0)
    ds.FlushCache()
    return ds


def mask_raster_by_reference(
        target_path: str,
        reference_path: str,
        out_nodata: float = -9999.0,
        tile_rows: int = 1024,
        dilate_border: bool = True,
    ) -> None:
    """
    Setzt ein Raster überall dort auf NoData, wo das Referenzraster ungültig ist, damit
    abgeleitete Raster denselben Datenbereich haben. Erkennt Maskenband, NoData-Wert und NaN.

    :param target_path:     zu änderndes Raster
    :type target_path:      str
    :param reference_path:  Referenzraster
    :type reference_path:   str
    :param out_nodata:      NoData-Wert (Standard: -9999.0)
    :type out_nodata:       float
    :param tile_rows:       Zeilen pro Block (Standard: 1024)
    :type tile_rows:        int
    :param dilate_border:   ungültigen Bereich um ein Pixel vergrössern (Randeffekte) (Standard: True)
    :type dilate_border:    bool
    """
    ref_ds = gdal.Open(reference_path)
    ref_band = ref_ds.GetRasterBand(1)
    ref_nodata = ref_band.GetNoDataValue()
    mask_band = ref_band.GetMaskBand()          # covers alpha band / internal mask / nodata
    flags = ref_band.GetMaskFlags()
    has_real_mask = not (flags & gdal.GMF_ALL_VALID)   # False => every pixel valid, no mask info

    ds = gdal.Open(target_path, gdal.GA_Update)
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(out_nodata)

    x_size, y_size = ds.RasterXSize, ds.RasterYSize
    for tile_start in range(0, y_size, tile_rows):
        core_rows = min(tile_rows, y_size - tile_start)
        ref = ref_band.ReadAsArray(0, tile_start, x_size, core_rows).astype(np.float32)
        val = band.ReadAsArray(0, tile_start, x_size, core_rows)

        invalid = np.isnan(ref)
        if ref_nodata is not None and not np.isnan(ref_nodata):
            invalid |= (ref == ref_nodata)
        if has_real_mask:
            m = mask_band.ReadAsArray(0, tile_start, x_size, core_rows)
            invalid |= (m == 0)                 # mask==0 means transparent/invalid

        if dilate_border:
            invalid = binary_dilation(invalid, structure=np.ones((3, 3)))
        val[invalid] = out_nodata
        band.WriteArray(val, 0, tile_start)

    band.FlushCache()
    ds = None
    ref_ds = None


# ----------------------------------------------------------------------
# Raster <-> vector on the working grid.
# ----------------------------------------------------------------------
def polygonize_mask_to_geoms(
        mask_tif_path: str,
        ctx: GridContext,
    ) -> List[BaseGeometry]:
    """
    Wandelt eine 0/1-Maske in Polygone um (Pixel mit Wert 1).

    :param mask_tif_path:   Maskenraster
    :type mask_tif_path:    str

    :param ctx:             Rasterangaben
    :type ctx:              GridContext

    :return:                Polygone
    :rtype:                 list of shapely.geometry.base.BaseGeometry
    """
    mask_ds = gdal.Open(mask_tif_path)
    mask_band = mask_ds.GetRasterBand(1)

    mem_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp")
    mem_layer = mem_ds.CreateLayer("temp", srs=ctx.srs, geom_type=ogr.wkbMultiPolygon)
    mem_layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))

    log.info("  Running gdal.Polygonize on %s...", os.path.basename(mask_tif_path))
    gdal.Polygonize(mask_band, mask_band, mem_layer, 0, [], callback=None)
    log.info("  Raw feature count: %d", mem_layer.GetFeatureCount())

    mem_layer.SetAttributeFilter("value = 1")
    geoms = [ogr_to_shapely(feat.GetGeometryRef()) for feat in mem_layer]
    mem_layer.SetAttributeFilter(None)

    mem_ds = None
    mask_ds = None
    return geoms


def polygon_pixel_window(
        geom: BaseGeometry,
        ds_x_size: int,
        ds_y_size: int,
        geotransform: GeoTransform,
        pad: int = 1,
    ) -> Optional[PixelWindow]:
    """
    Berechnet das Pixelfenster um die Ausdehnung einer Geometrie (+ Rand), begrenzt auf das Raster.

    :param geom:            Geometrie
    :type geom:             shapely.geometry.base.BaseGeometry
    :param ds_x_size:       Rasterbreite in Pixel
    :type ds_x_size:        int
    :param ds_y_size:       Rasterhöhe in Pixel
    :type ds_y_size:        int
    :param geotransform:    Geotransformation des Rasters
    :type geotransform:     tuple of float
    :param pad:             Rand in Pixel (Standard: 1)
    :type pad:              int

    :return:                (Spalte, Zeile, Breite, Höhe, Geotransformation des Fensters), oder None
    :rtype:                 tuple
    """
    minx, miny, maxx, maxy = geom.bounds
    origin_x, pixel_w, _, origin_y, _, pixel_h = geotransform

    col_min = max(int(np.floor((minx - origin_x) / pixel_w)) - pad, 0)
    row_min = max(int(np.floor((maxy - origin_y) / pixel_h)) - pad, 0)
    col_max = min(int(np.ceil((maxx - origin_x) / pixel_w)) + pad, ds_x_size)
    row_max = min(int(np.ceil((miny - origin_y) / pixel_h)) + pad, ds_y_size)

    width, height = col_max - col_min, row_max - row_min
    if width <= 0 or height <= 0:
        return None

    sub_geotransform = (origin_x + col_min * pixel_w, pixel_w, 0, origin_y + row_min * pixel_h, 0, pixel_h)
    return col_min, row_min, width, height, sub_geotransform


def rasterize_polygon_mask(
        geom: BaseGeometry,
        width: int,
        height: int,
        sub_geotransform: GeoTransform,
        ctx: GridContext,
    ) -> np.ndarray:
    """
    Rastert ein Polygon in eine 0/1-Maske auf einem Ausschnitt (alle berührten Pixel).

    :param geom:                Polygon
    :type geom:                 shapely.geometry.base.BaseGeometry
    :param width:               Breite in Pixel
    :type width:                int
    :param height:              Höhe in Pixel
    :type height:               int
    :param sub_geotransform:    Geotransformation des Ausschnitts
    :type sub_geotransform:     tuple of float

    :param ctx:             Rasterangaben
    :type ctx:              GridContext

    :return:                    Maske, 1 im Polygon
    :rtype:                     numpy.ndarray
    """
    mask_ds = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(sub_geotransform)
    mask_ds.SetProjection(ctx.projection)

    mem_vec_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp_poly")
    mem_vec_layer = mem_vec_ds.CreateLayer("temp_poly", srs=ctx.srs, geom_type=ogr.wkbMultiPolygon)
    feat = ogr.Feature(mem_vec_layer.GetLayerDefn())
    feat.SetGeometry(shapely_to_ogr(geom))
    mem_vec_layer.CreateFeature(feat)

    gdal.RasterizeLayer(mask_ds, [1], mem_vec_layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    mask_arr = mask_ds.GetRasterBand(1).ReadAsArray()
    mask_ds = None
    mem_vec_ds = None
    return mask_arr


def polygon_zonal_values(
        geom: BaseGeometry,
        band: gdal.Band,
        nodata: Optional[float],
        ctx: GridContext,
    ) -> Optional[np.ndarray]:
    """
    Liest die Pixelwerte eines Bands innerhalb eines Polygons (nur aus einem kleinen Fenster).

    :param geom:            Polygon
    :type geom:             shapely.geometry.base.BaseGeometry
    :param band:            Rasterband
    :type band:             osgeo.gdal.Band
    :param nodata:          zu ignorierender NoData-Wert (NaN wird immer ignoriert)
    :type nodata:           float

    :param ctx:             Rasterangaben
    :type ctx:              GridContext

    :return:                gültige Werte, oder None
    :rtype:                 numpy.ndarray
    """
    window = polygon_pixel_window(geom, ctx.x_size, ctx.y_size, ctx.geotransform)
    if window is None:
        return None
    col_min, row_min, width, height, sub_geotransform = window
    mask_arr = rasterize_polygon_mask(geom, width, height, sub_geotransform, ctx)
    sub = band.ReadAsArray(col_min, row_min, width, height).astype(np.float32)

    valid = mask_arr == 1
    if nodata is not None:
        valid &= sub != nodata
    valid &= ~np.isnan(sub)
    if not np.any(valid):
        return None
    return sub[valid]


def rasterize_polygons_with_ids(
        geoms: Sequence[BaseGeometry],
        poly_ids: Sequence[int],
        path: str,
        ctx: GridContext,
    ) -> None:
    """
    Rastert Polygone in ein Int32-Raster, jedes Polygon mit seiner Nummer.

    :param geoms:           Polygone
    :type geoms:            list of shapely.geometry.base.BaseGeometry
    :param poly_ids:        eine Nummer pro Polygon
    :type poly_ids:         list of int
    :param path:            Ausgaberaster
    :type path:             str

    :param ctx:             Rasterangaben
    :type ctx:              GridContext
    """
    label_ds = create_mask_raster(path, ctx, dtype=gdal.GDT_Int32)
    mem_ds = ogr.GetDriverByName("Memory").CreateDataSource("temp_label")
    mem_layer = mem_ds.CreateLayer("temp_label", srs=ctx.srs, geom_type=ogr.wkbMultiPolygon)
    mem_layer.CreateField(ogr.FieldDefn("poly_id", ogr.OFTInteger))
    for geom, pid in zip(geoms, poly_ids):
        feat = ogr.Feature(mem_layer.GetLayerDefn())
        feat.SetGeometry(shapely_to_ogr(geom))
        feat.SetField("poly_id", int(pid))
        mem_layer.CreateFeature(feat)
        feat = None
    gdal.RasterizeLayer(label_ds, [1], mem_layer, options=["ATTRIBUTE=poly_id"])
    label_ds.GetRasterBand(1).FlushCache()
    label_ds = None
    mem_ds = None


def raster_footprint(
        raster_path: str,
        target_res_m: Optional[float] = None,
        simplify_tolerance: float = 0.0,
    ) -> BaseGeometry:
    """
    Gibt die Fläche mit gültigen Daten eines Rasters als Polygon zurück, z.B. den
    Perimeter, auf den ein Höhenmodell zugeschnitten wurde.

    :param raster_path:         Raster
    :type raster_path:          str
    :param target_res_m:        vor dem Umwandeln auf diese Auflösung vergröbern (schneller bei
                                grossen Rastern) (Standard: volle Auflösung)
    :type target_res_m:         float
    :param simplify_tolerance:  Vereinfachung in m (Standard: 0.0, keine)
    :type simplify_tolerance:   float

    :return:                    Polygon
    :rtype:                     shapely.geometry.base.BaseGeometry
    """
    ds = gdal.Open(raster_path)
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)

    x_size, y_size = ds.RasterXSize, ds.RasterYSize
    minx, maxy = gt[0], gt[3]
    maxx, miny = minx + x_size * gt[1], maxy + y_size * gt[5]

    if band.GetMaskFlags() & gdal.GMF_ALL_VALID:
        log.info("  %s declares all pixels valid -- footprint is the full extent.",
                 os.path.basename(raster_path))
        return box(minx, miny, maxx, maxy)

    scale = 1
    if target_res_m:
        scale = max(1, int(round(target_res_m / abs(gt[1]))))
    w, h = max(1, x_size // scale), max(1, y_size // scale)
    mask = band.GetMaskBand().ReadAsArray(buf_xsize=w, buf_ysize=h)

    mem = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
    mem.SetGeoTransform((gt[0], gt[1] * x_size / w, 0, gt[3], 0, gt[5] * y_size / h))
    mem.SetProjection(ds.GetProjection())
    mem_band = mem.GetRasterBand(1)
    mem_band.WriteArray((mask > 0).astype(np.uint8))

    srs = osr.SpatialReference()
    srs.ImportFromWkt(ds.GetProjection())
    vec_ds = ogr.GetDriverByName("Memory").CreateDataSource("footprint")
    layer = vec_ds.CreateLayer("footprint", srs=srs, geom_type=ogr.wkbMultiPolygon)
    layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
    gdal.Polygonize(mem_band, mem_band, layer, 0, [], callback=None)

    layer.SetAttributeFilter("value = 1")
    parts = [ogr_to_shapely(f.GetGeometryRef()) for f in layer]
    vec_ds = None
    mem = None
    ds = None

    if not parts:
        log.warning("  %s has no valid pixels -- falling back to its extent.",
                    os.path.basename(raster_path))
        return box(minx, miny, maxx, maxy)

    footprint = make_valid(dissolve_geoms(parts))
    if simplify_tolerance:
        footprint = make_valid(footprint.simplify(simplify_tolerance, preserve_topology=True))
    log.info("  Footprint of %s: %.1f km2, %d part(s)", os.path.basename(raster_path),
             footprint.area / 1e6, len(getattr(footprint, "geoms", [footprint])))
    return footprint
