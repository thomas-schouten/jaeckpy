# Import libraries
from qgis.core import (
    QgsProject, QgsVectorLayer, QgsVectorFileWriter,
    QgsCoordinateTransformContext, QgsWkbTypes,
    QgsFeature, QgsFields, QgsField, QgsProcessing
)
from qgis.PyQt.QtCore import QVariant
import processing

# -- Config ------------------------------------------------
SOURCE_LAYER_NAME = "Grundlage KpP_IK_Feldaufzeichungen_20260430JF"
KATEGORIE_COL     = "Kategorie"
COLOUR_COL        = "KdP colour"

# Get source layer
source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
if not source_layers:
    raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
source_layer = source_layers[0]

# Get field index once — needed for changeAttributeValue()
colour_field_idx = source_layer.fields().indexOf(COLOUR_COL)
if colour_field_idx == -1:
    raise Exception(f"Field '{COLOUR_COL}' not found in layer.")

# Open edit session
source_layer.startEditing()

for feature in source_layer.getFeatures():
    # Select spontaneous and permanent slides only
    if feature[KATEGORIE_COL] not in ["pRu", "sRu"]:
        continue

    # Set colour to yellow by default
    source_layer.changeAttributeValue(feature.id(), colour_field_idx, "yellow")

# Commit changes
if source_layer.commitChanges():
    print("Changes committed successfully.")
else:
    source_layer.rollBack()
    raise Exception(f"Failed to commit changes: {source_layer.commitErrors()}")