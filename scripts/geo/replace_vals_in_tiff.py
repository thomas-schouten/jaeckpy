"""
Streamed version: replace all 0 values with NaN in an existing GeoTIFF,
processing the raster in row-blocks instead of loading it fully into memory.
"""

# %%
import numpy as np
from osgeo import gdal
from tqdm import tqdm

INPUT_FILE = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\4_Raster\DTM_swissALTI3D_ZSR.tif"

# Number of rows to process per chunk — adjust lower if memory is still tight,
# higher for fewer (faster) I/O calls if you have more RAM to spare.
BLOCK_ROWS = 512

ds = gdal.Open(INPUT_FILE, gdal.GA_Update)
if ds is None:
    raise RuntimeError(f"Could not open file: {INPUT_FILE}")

band = ds.GetRasterBand(1)
data_type = band.DataType
print("Band data type:", gdal.GetDataTypeName(data_type))
if data_type not in (gdal.GDT_Float32, gdal.GDT_Float64):
    raise RuntimeError(
        "Band is not a float type — NaN cannot be stored. "
        "Convert the raster to Float32 first (e.g. via gdal.Translate)."
    )

x_size = band.XSize
y_size = band.YSize
print("Raster size:", x_size, "x", y_size)

zero_count = 0

for y_off in tqdm(range(0, y_size, BLOCK_ROWS), desc="Processing rows"):
    rows_to_read = min(BLOCK_ROWS, y_size - y_off)

    chunk = band.ReadAsArray(0, y_off, x_size, rows_to_read).astype(np.float32)
    zero_count += int(np.sum(chunk == 0))

    chunk[chunk == 0] = np.nan

    band.WriteArray(chunk, 0, y_off)

print("Pixels equal to 0 (replaced with NaN):", zero_count)

band.SetNoDataValue(np.nan)
band.FlushCache()

ds = None  # closes and saves the file

print("Done")

# %%
