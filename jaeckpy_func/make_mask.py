# %%
# Import libraries
import os
import subprocess

import geopandas as gpd
import pandas as pd
from shapely.geometry import Polygon, MultiPolygon
from osgeo import gdal

def remove_holes(geom):
    if geom.geom_type == 'Polygon':
        return Polygon(geom.exterior)

    elif geom.geom_type == 'MultiPolygon':
        return MultiPolygon([
            Polygon(poly.exterior) for poly in geom.geoms
        ])

    return geom

# %% Read data
release_areas = gpd.read_file("/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Hangmuren_Greifensee/Hangmuren_klassifiziert_Greifensee.gpkg", layer="release_area")
runout_strips = gpd.read_file("/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Hangmuren_Greifensee/Hangmuren_klassifiziert_Greifensee.gpkg", layer="runout_strip")
perimeter = gpd.read_file("/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Untersuchungsperimeter/Syn_Perimeter.shp")
# %% Merge layers into a single GeoDataFrame
data = gpd.GeoDataFrame(pd.concat([release_areas, runout_strips], ignore_index=True), crs=release_areas.crs)
data.plot()

# %% Dissolve adjacent polygons and split the resulting multipolygons into individual polygons
dissolved_data = data.dissolve()
split_data = dissolved_data.explode(index_parts=False)

# %% Save the dissolved data to a new Shapefile
# split_data.to_file("/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Hangmuren_mask.shp", driver="ESRI Shapefile")

# %% Load the split data from the Shapefile
split_data = gpd.read_file("/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Hangmuren_mask.shp")

# Add buffer of 10 meters to the geometries
buffered_data = split_data.copy()
buffered_data['geometry'] = buffered_data['geometry'].buffer(30)

# Dissolve and split the buffered geometries to remove overlaps
dissolved_buffered_data = buffered_data.dissolve()
split_buffered_data = dissolved_buffered_data.explode(index_parts=False)

# Remove internal rings from the geometries
split_buffered_data['geometry'] = split_buffered_data['geometry'].apply(remove_holes)

# Save the buffered data to a new Shapefile
split_buffered_data.to_file("/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Hangmuren_mask_buffered.shp", driver="ESRI Shapefile")

# %% Load the elevation raster
_project_name = "241023 Revision GK Greifensee"; _suffix = "Greifensee"
MAC_DIR = rf"/Users/thomas/Documents/_Jaeckli/{_project_name}"
cutline_shapefile = os.path.join(MAC_DIR, "Hangmuren_mask_buffered.shp")
elevation_raster = os.path.join(MAC_DIR, f"DTM_swissALTI3D", f"DTM_swissALTI3D_{_suffix}.tif")
output_raster = os.path.join(MAC_DIR, f"DTM_swissALTI3D", f"DTM_swissALTI3D_{_suffix}_masked.tif")

# Mask the slope raster with the buffered polygons
gdal.Warp(
    output_raster,
    elevation_raster,
    format="GTiff",
    cutlineDSName=cutline_shapefile,
    cropToCutline=True,
    dstNodata=float("nan"),
    outputType=gdal.GDT_Float32,
    creationOptions=["COMPRESS=LZW", "TILED=YES"],
)

# %% 
import rasterio
from rasterio.mask import mask
import geopandas as gpd

cutline = gpd.read_file(cutline_shapefile)

with rasterio.open(elevation_raster) as src:
    cutline = cutline.to_crs(src.crs)

    out_image, out_transform = mask(
        src,
        cutline.geometry,
        crop=True,
        nodata=float("nan")
    )

    out_meta = src.meta.copy()
    out_meta.update(
        driver="GTiff",
        height=out_image.shape[1],
        width=out_image.shape[2],
        transform=out_transform,
        dtype="float32",
        nodata=float("nan"),
        compress="lzw"
    )

    with rasterio.open(output_raster, "w", **out_meta) as dst:
        dst.write(out_image.astype("float32"))

print(f"Masked raster saved to: {output_raster}")