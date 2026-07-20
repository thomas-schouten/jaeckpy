from qgis.core import QgsVectorLayer
from qgis.core import QgsProject
from qgis import processing

layer_name = "DTM_swissALTI3D_ZSR"

raster = QgsProject.instance().mapLayersByName(layer_name)[0]

result = processing.run("gdal:contour", {
    'INPUT': raster,
    'BAND': 1,
    'INTERVAL': 10,
    'FIELD_NAME': 'ELEV',
    'CREATE_3D': False,
    'IGNORE_NODATA': False,
    'NODATA': None,
    'OFFSET': 0,
    'OUTPUT': 'TEMPORARY_OUTPUT'
})

# Load the resulting layer
contours = QgsVectorLayer(result['OUTPUT'], "Hoehenlinien", "ogr")
QgsProject.instance().addMapLayer(contours)