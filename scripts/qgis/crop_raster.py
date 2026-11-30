import os
from qgis.core import (
    QgsProject, QgsRasterLayer, QgsRectangle,
    QgsRasterFileWriter, QgsRasterPipe, QgsCoordinateReferenceSystem
)

wms_layer = QgsProject.instance().mapLayersByName('DTM Relief aktuell (2022)')[0]
mask_layer = QgsProject.instance().mapLayersByName('Peri_ZSR')[0]

extent = mask_layer.extent()
crs = wms_layer.crs()

# Choose resolution (meters per pixel) — adjust to match the WMS's native resolution if known
resolution = 1.0
width = int((extent.xMaximum() - extent.xMinimum()) / resolution)
height = int((extent.yMaximum() - extent.yMinimum()) / resolution)
print("Output size (px):", width, height)

output_path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\260036 Revison GK rechtes Zürichseeufer\G_GIS\4_Raster"
output_file = os.path.join(output_path, "DTM Relief aktuell (2022) ZSR.tif")

pipe = QgsRasterPipe()
provider = wms_layer.dataProvider()
pipe.set(provider.clone())

writer = QgsRasterFileWriter(output_file)
writer.setOutputFormat('GTiff')

error = writer.writeRaster(pipe, width, height, extent, crs)

print("Write error code:", error)  # 0 means success
print("File exists:", os.path.exists(output_file))

if error == 0:
    clipped_layer = QgsRasterLayer(output_file, 'DTM Relief aktuell (2022)_ZSR')
    if clipped_layer.isValid():
        QgsProject.instance().addMapLayer(clipped_layer)
        print("Layer added to project.")
    else:
        print("WARNING: written file is not a valid raster.")