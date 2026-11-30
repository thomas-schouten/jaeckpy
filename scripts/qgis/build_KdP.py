# Import libraries
from qgis.core import (
    QgsProject, QgsVectorLayer, QgsVectorFileWriter,
    QgsCoordinateTransformContext, QgsWkbTypes,
    QgsFeature, QgsFields, QgsField, QgsProcessing
)
from qgis.PyQt.QtCore import QVariant
import processing

# --- Configuration ---
SOURCE_LAYER_NAME = "Grundlage KpP_IK_Feldaufzeichungen"    # Layer mit Polygonen und Information
TARGET_LAYER_NAME = "KdP_Polygon"   # Target Layer mit Polygonen
KATEGORIE_COL     = "Kategorie"     # Spalte mit Kategorie der Polygonen
COLOUR_COL        = "KdP colour"    # 

# Get source layer
source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
if not source_layers:
    raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
source_layer = source_layers[0]

# --- Build a temporary layer to hold filtered features ---
crs_wkt = source_layer.crs().toWkt()
temp_layer = QgsVectorLayer(f"Polygon?crs={crs_wkt}", "temp_filtered", "memory")
temp_layer_data = temp_layer.dataProvider()

# Copy fields from source
temp_layer_data.addAttributes(source_layer.fields())
temp_layer.updateFields()

# --- Filter and copy features ---
features_to_add = []

for feature in source_layer.getFeatures():
    # Select spontaneous and permanent slides
    if feature[KATEGORIE_COL] not in ["pRu", "sRu"]:    # Nur permanente und spontane Rutschungen darstellen
        continue

    # Filter by colour
    if feature[COLOUR_COL] not in ["yellow", "brown"]:  # Nur Rutschungen mit einer explizit definitierte Farbe darstellen
        continue

    # BUG FIX 2: QgsFeature() takes a QgsFields object, not a filter expression
    # Build new feature from attributes and geometry
    new_feature = QgsFeature(source_layer.fields())
    new_feature.setAttributes(feature.attributes())
    new_feature.setGeometry(feature.geometry())
    
    # Append features to list
    features_to_add.append(new_feature)

# Add new features to temporary layer
temp_layer_data.addFeatures(features_to_add)
temp_layer.updateExtents()

# --- Merge adjacent/overlapping polygons of the same colour ---
# We dissolve separately per colour value so same-type polygons are merged together
merged_layers = []

for colour in ["yellow", "brown"]:
    # Select only features of this colour
    expr = f'"{COLOUR_COL}" = \'{colour}\''
    temp_layer.selectByExpression(expr)

    if temp_layer.selectedFeatureCount() == 0:
        continue

    # Dissolve (merge) selected features
    result = processing.run("native:dissolve", {    # Nachbarnpolygonen mit gleiche Farbe zusammenfügen
        "INPUT":  QgsProcessing.TEMPORARY_OUTPUT,   # uses selection below
        "INPUT":  temp_layer,
        "FIELD":  [COLOUR_COL],                     # dissolve by colour group
        "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
    })
    merged_layers.append(result["OUTPUT"])

temp_layer.removeSelection()

# --- Merge both colour results into one layer and add to project ---
if merged_layers:
    if len(merged_layers) == 1:
        final_layer = merged_layers[0]
    else:
        merge_result = processing.run("native:mergevectorlayers", {
            "LAYERS": merged_layers,
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        final_layer = merge_result["OUTPUT"]

    final_layer.setName(TARGET_LAYER_NAME)
    QgsProject.instance().addMapLayer(final_layer)
    print(f"Done — layer '{TARGET_LAYER_NAME}' added with merged polygons.")
else:
    print("No matching features found.")