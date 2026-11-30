from osgeo import gdal, ogr, osr
import numpy as np
import os
import argparse
from tqdm import tqdm
from shapely.ops import unary_union
from shapely import wkb

gdal.UseExceptions()

# ── Argument parsing ──────────────────────────────────────────────────────────
parser = argparse.ArgumentParser(description="Process DTM to steep slope polygons")
parser.add_argument("--resample",   action="store_true", default=False, help="Run step 0: resample DTM")
parser.add_argument("--mask",       action="store_true", default=False, help="Run step 0b: mask to perimeter")
parser.add_argument("--slope",      action="store_true", default=False, help="Run step 1: compute slope and aspect")
parser.add_argument("--threshold",  action="store_true", default=False, help="Run step 2: threshold slope")
parser.add_argument("--polygonize", action="store_true", default=False, help="Run step 3: polygonize")
parser.add_argument("--filter",     action="store_true", default=False, help="Run step 4: filter and simplify")
parser.add_argument("--strip",      action="store_true", default=False, help="Run step 5: add downslope strip")
parser.add_argument("--buffer",     action="store_true", default=False, help="Run step 6: buffer")
parser.add_argument("--dissolve",   action="store_true", default=False, help="Run step 7: dissolve")
parser.add_argument("--write",      action="store_true", default=False, help="Run step 8: write output")
parser.add_argument("--all",        action="store_true", default=False, help="Run all steps")
parser.add_argument("--skip", nargs="+", default=[], metavar="STEP",
                    help="Skip specific steps, e.g. --skip resample mask")
args = parser.parse_args()

if args.all:
    args.resample   = True
    args.mask       = True
    args.slope      = True
    args.threshold  = True
    args.polygonize = True
    args.filter     = True
    args.strip      = True
    args.buffer     = True
    args.dissolve   = True
    args.write      = True

for step in args.skip:
    if hasattr(args, step):
        setattr(args, step, False)
    else:
        print(f"WARNING: unknown step '{step}' in --skip, ignoring")

# ── Paths ────────────────────────────────────────────────────────────────────
dtm_path       = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\05_Raster\Originale\DTM 2022\DTM 2022_Perimeter_Rechteck.tif"
vector_path    = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Steile_haenge\Steile_haenge.gpkg"
perimeter_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Shape\Syn_Perimeter\Syn_Perimeter.shp"

temp_dir       = r"C:\Temp"
resampled_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\05_Raster\DTM 2022_Perimeter_Rechteck_resampled.tif"
masked_path    = os.path.join(temp_dir, "tmp_masked.tif")
slope_path     = os.path.join(temp_dir, "tmp_slope.tif")
aspect_path    = os.path.join(temp_dir, "tmp_aspect.tif")
binary_path    = os.path.join(temp_dir, "tmp_binary.tif")
polygons_path  = os.path.join(temp_dir, "tmp_polygons.gpkg")

# ── Parameters ───────────────────────────────────────────────────────────────
minimum_slope   = 25
tolerance       = 5
min_area        = 100
buffer_dist     = 2.0
strip_width     = 15.0
inflection_pad  = 2.0
tile_size       = 4096
use_aspect_rays = True
resample_factor = 2

os.makedirs(temp_dir, exist_ok=True)

# ── CRS from DTM ─────────────────────────────────────────────────────────────
src_ds = gdal.Open(dtm_path)
srs = osr.SpatialReference()
srs.ImportFromWkt(src_ds.GetProjection())
src_ds = None


# ── Helpers ───────────────────────────────────────────────────────────────────
def find_strip_depth(dtm_band, gt, start_x, start_y, direction_deg, max_dist, pad, step=1.0):
    angle_rad = np.radians(direction_deg)
    dx = np.sin(angle_rad)
    dy = -np.cos(angle_rad)
    inv_gt_x = 1.0 / gt[1]
    inv_gt_y = 1.0 / gt[5]
    elevations = []
    for d in np.arange(step, max_dist + step, step):
        world_x = start_x + dx * d
        world_y = start_y + dy * d
        px = int((world_x - gt[0]) * inv_gt_x)
        py = int((world_y - gt[3]) * inv_gt_y)
        if px < 0 or py < 0 or px >= dtm_band.XSize or py >= dtm_band.YSize:
            break
        val = dtm_band.ReadAsArray(px, py, 1, 1)[0, 0]
        elevations.append((d, val))
    if len(elevations) < 2:
        return max_dist
    min_elev = elevations[0][1]
    min_dist = elevations[0][0]
    for d, elev in elevations[1:]:
        if elev < min_elev:
            min_elev = elev
            min_dist = d
        elif elev > min_elev:
            return min(min_dist + pad, max_dist)
    return max_dist


def build_strip(polygon_geom, dtm_band, aspect_band, dtm_gt, aspect_gt,
                strip_width, inflection_pad, use_aspect_rays, sample_spacing=2.0):
    boundary = polygon_geom.GetBoundary()
    strip_parts = []
    if use_aspect_rays:
        length = boundary.Length()
        num_samples = max(int(length / sample_spacing), 4)
        for i in range(num_samples):
            d = (i / num_samples) * length
            pt = boundary.Value(d)
            wx, wy = pt.GetX(), pt.GetY()
            ax = int((wx - aspect_gt[0]) / aspect_gt[1])
            ay = int((wy - aspect_gt[3]) / aspect_gt[5])
            if ax < 0 or ay < 0 or ax >= aspect_band.XSize or ay >= aspect_band.YSize:
                continue
            aspect_val = aspect_band.ReadAsArray(ax, ay, 1, 1)[0, 0]
            if aspect_val < 0 or aspect_val > 360:
                continue
            depth = find_strip_depth(
                dtm_band, dtm_gt, wx, wy, aspect_val, strip_width, inflection_pad
            )
            angle_rad = np.radians(aspect_val)
            ex = wx + np.sin(angle_rad) * depth
            ey = wy - np.cos(angle_rad) * depth
            line = ogr.Geometry(ogr.wkbLineString)
            line.AddPoint(wx, wy)
            line.AddPoint(ex, ey)
            strip_parts.append(line.Buffer(sample_spacing / 2))
    else:
        outer = polygon_geom.Buffer(strip_width)
        strip_parts.append(outer.Difference(polygon_geom))
    if not strip_parts:
        return None
    strip_geom = strip_parts[0]
    for part in strip_parts[1:]:
        strip_geom = strip_geom.Union(part)
    outer_bound = polygon_geom.Buffer(strip_width)
    strip_geom = strip_geom.Intersection(outer_bound)
    strip_geom = strip_geom.Difference(polygon_geom)
    return strip_geom


def resample_dtm(dtm_path, resampled_path, resample_factor):
    src_ds = gdal.Open(dtm_path)
    gt = src_ds.GetGeoTransform()
    pixel_size = gt[1]
    src_ds = None
    print(f"  Pixel size: {pixel_size}m → resampling to {pixel_size * resample_factor}m")
    with tqdm(total=100, desc="  Resampling", unit="%") as pbar:
        last = [0]
        def warp_progress(complete, message, unknown):
            current = int(complete * 100)
            pbar.update(current - last[0])
            last[0] = current
            return 1
        result = gdal.Warp(
            resampled_path, dtm_path,
            xRes=pixel_size * resample_factor,
            yRes=pixel_size * resample_factor,
            resampleAlg="average",
            creationOptions=["COMPRESS=DEFLATE", "TILED=YES"],
            callback=warp_progress
        )
        result = None
    print(f"  Resampled file size: {os.path.getsize(resampled_path) / 1e6:.1f} MB")


def mask_to_perimeter(resampled_path, masked_path, perimeter_path):
    with tqdm(total=100, desc="  Masking", unit="%") as pbar:
        last = [0]
        def progress(complete, message, unknown):
            current = int(complete * 100)
            pbar.update(current - last[0])
            last[0] = current
            return 1
        result = gdal.Warp(
            masked_path, resampled_path,
            cutlineDSName=perimeter_path,
            cropToCutline=True,
            creationOptions=["COMPRESS=DEFLATE", "TILED=YES"],
            callback=progress
        )
        result = None
    print(f"  Masked file size: {os.path.getsize(masked_path) / 1e6:.1f} MB")


# ── Main ──────────────────────────────────────────────────────────────────────
processing_path = masked_path if os.path.exists(masked_path) else resampled_path

try:
    # ── Step 0: Resample ─────────────────────────────────────────────────────
    if args.resample:
        print("Step 0: resampling DTM...")
        resample_dtm(dtm_path, resampled_path, resample_factor)
        print("Step 0 done\n")

    # ── Step 0b: Mask ─────────────────────────────────────────────────────────
    if args.mask:
        print("Step 0b: masking to perimeter...")
        mask_to_perimeter(resampled_path, masked_path, perimeter_path)
        processing_path = masked_path
        print("Step 0b done\n")

    # ── Step 1: Slope and aspect ──────────────────────────────────────────────
    if args.slope:
        print("Step 1: computing slope and aspect...")
        with tqdm(total=2, desc="  DEM processing", unit="step") as pbar:
            gdal.DEMProcessing(slope_path,  processing_path, "slope",  computeEdges=True)
            pbar.update(1)
            gdal.DEMProcessing(aspect_path, processing_path, "aspect", computeEdges=True)
            pbar.update(1)
        print("Step 1 done\n")

    # ── Step 2: Threshold ─────────────────────────────────────────────────────
    if args.threshold:
        print("Step 2: thresholding slope...")
        src_ds = gdal.Open(slope_path)
        src_band = src_ds.GetRasterBand(1)
        nodata = src_band.GetNoDataValue()
        cols = src_ds.RasterXSize
        rows = src_ds.RasterYSize
        driver = gdal.GetDriverByName("GTiff")
        bin_ds = driver.Create(
            binary_path, cols, rows, 1, gdal.GDT_Byte,
            options=["COMPRESS=DEFLATE", "TILED=YES"]
        )
        bin_ds.SetGeoTransform(src_ds.GetGeoTransform())
        bin_ds.SetProjection(src_ds.GetProjection())
        bin_band = bin_ds.GetRasterBand(1)
        bin_band.SetNoDataValue(0)
        x_tiles = list(range(0, cols, tile_size))
        y_tiles = list(range(0, rows, tile_size))
        with tqdm(total=len(x_tiles) * len(y_tiles), desc="  Tiles", unit="tile") as pbar:
            for y in y_tiles:
                for x in x_tiles:
                    win_cols = min(tile_size, cols - x)
                    win_rows = min(tile_size, rows - y)
                    data = src_band.ReadAsArray(x, y, win_cols, win_rows)
                    binary = (data > minimum_slope).astype(np.uint8)
                    if nodata is not None:
                        binary[data == nodata] = 0
                    bin_band.WriteArray(binary, x, y)
                    pbar.update(1)
        bin_ds.FlushCache()
        bin_ds = None
        src_ds = None
        print("Step 2 done\n")

    # ── Step 3: Polygonize ────────────────────────────────────────────────────
    if args.polygonize:
        print("Step 3: polygonizing...")
        bin_ds = gdal.Open(binary_path)
        bin_band = bin_ds.GetRasterBand(1)
        ogr_driver = ogr.GetDriverByName("GPKG")
        vec_ds = ogr_driver.CreateDataSource(polygons_path)
        layer = vec_ds.CreateLayer("slopes", srs=srs)
        layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
        with tqdm(total=100, desc="  Polygonizing", unit="%") as pbar:
            last = [0]
            def progress_cb(complete, message, unknown):
                current = int(complete * 100)
                pbar.update(current - last[0])
                last[0] = current
                return 1
            gdal.Polygonize(bin_band, bin_band, layer, 0, [], callback=progress_cb)
        vec_ds = None
        bin_ds = None
        print("Step 3 done\n")

    # ── Step 4: Filter ────────────────────────────────────────────────────────
    if args.filter:
        print("Step 4: filtering and simplifying...")
        src_vec = ogr.Open(polygons_path)
        src_layer = src_vec.GetLayer("slopes")
        total_features = src_layer.GetFeatureCount()
        steep_geoms = []
        with tqdm(total=total_features, desc="  Filtering", unit="feat") as pbar:
            for feature in src_layer:
                if feature.GetField("value") == 1:
                    geom = feature.GetGeometryRef().Clone()
                    geom = geom.Simplify(tolerance)
                    if geom is not None and geom.GetArea() >= min_area:
                        steep_geoms.append(geom)
                pbar.update(1)
        src_vec = None
        print(f"  {len(steep_geoms)} polygons after filtering\n")

    # ── Step 5: Strip ─────────────────────────────────────────────────────────
    if args.strip:
        print(f"Step 5: adding downslope strip ({'aspect rays' if use_aspect_rays else 'uniform offset'})...")
        dtm_ds      = gdal.Open(processing_path)
        dtm_band    = dtm_ds.GetRasterBand(1)
        dtm_gt      = dtm_ds.GetGeoTransform()
        aspect_ds   = gdal.Open(aspect_path)
        aspect_band = aspect_ds.GetRasterBand(1)
        aspect_gt   = aspect_ds.GetGeoTransform()
        combined_geoms = []
        with tqdm(total=len(steep_geoms), desc="  Strip", unit="poly") as pbar:
            for geom in steep_geoms:
                strip = build_strip(
                    geom, dtm_band, aspect_band, dtm_gt, aspect_gt,
                    strip_width, inflection_pad, use_aspect_rays
                )
                combined_geoms.append(
                    geom.Union(strip) if strip is not None and strip.IsValid() else geom
                )
                pbar.update(1)
        dtm_ds = None
        aspect_ds = None
        print("Step 5 done\n")
    else:
        combined_geoms = steep_geoms  # pass through if strip skipped

    # ── Step 6: Buffer ────────────────────────────────────────────────────────
    if args.buffer:
        print(f"Step 6: buffering {buffer_dist}m...")
        buffered_geoms = []
        with tqdm(total=len(combined_geoms), desc="  Buffering", unit="poly") as pbar:
            for geom in combined_geoms:
                buffered_geoms.append(geom.Buffer(buffer_dist))
                pbar.update(1)
        print("Step 6 done\n")
    else:
        buffered_geoms = combined_geoms

    # ── Step 7: Dissolve ──────────────────────────────────────────────────────
    if args.dissolve:
        print("Step 7: dissolving adjacent polygons...")
        with tqdm(total=1, desc="  Dissolving", bar_format="{l_bar}{bar}| {elapsed}"):
            shapely_geoms = [wkb.loads(bytes(g.ExportToWkb())) for g in buffered_geoms]
            merged = unary_union(shapely_geoms)
        final_geoms = []
        if merged.geom_type == "MultiPolygon":
            for poly in merged.geoms:
                final_geoms.append(ogr.CreateGeometryFromWkb(poly.wkb))
        else:
            final_geoms.append(ogr.CreateGeometryFromWkb(merged.wkb))
        print(f"  {len(final_geoms)} polygons after dissolve\n")
    else:
        final_geoms = buffered_geoms

    # ── Step 8: Write ─────────────────────────────────────────────────────────
    if args.write:
        print("Step 8: writing output...")
        ogr_driver = ogr.GetDriverByName("GPKG")
        if os.path.exists(vector_path):
            ogr_driver.DeleteDataSource(vector_path)
        out_ds = ogr_driver.CreateDataSource(vector_path)
        out_layer = out_ds.CreateLayer("steile_haenge", srs=srs)
        out_layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
        out_defn = out_layer.GetLayerDefn()
        with tqdm(total=len(final_geoms), desc="  Writing", unit="feat") as pbar:
            for geom in final_geoms:
                feat = ogr.Feature(out_defn)
                feat.SetGeometry(geom)
                feat.SetField("value", 1)
                out_layer.CreateFeature(feat)
                pbar.update(1)
        out_ds = None
        print(f"Step 8 done: {len(final_geoms)} polygons written to {vector_path}\n")

finally:
    print("Cleaning up...")
    for f in [masked_path, slope_path, aspect_path, binary_path, polygons_path]:
        if os.path.exists(f):
            os.remove(f)
    print("All done.")