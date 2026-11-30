from qgis.core import QgsProject, QgsField, edit
from PyQt5.QtCore import QVariant

# ── Config ────────────────────────────────────────────────
LAYER_NAME = "Grundlage KpP_IK_Feldaufzeichungen"
COLUMN_NAME = "pq_id"

# get layer
layer = QgsProject.instance().mapLayersByName(LAYER_NAME)[0]

# add field if missing
if COLUMN_NAME not in [f.name() for f in layer.fields()]:
    layer.dataProvider().addAttributes([QgsField(COLUMN_NAME, QVariant.LongLong)])
    layer.updateFields()

idx = layer.fields().indexFromName(COLUMN_NAME)

# find starting value (max existing + 1)
existing_values = [
    f[COLUMN_NAME] for f in layer.getFeatures()
    if f[COLUMN_NAME] not in (None, "", 0)
]

k = max(existing_values) + 1 if existing_values else 1

# fill only empty values
with edit(layer):
    for feature in layer.getFeatures():

        current = feature[COLUMN_NAME]

        # only fill empty / null / zero
        if current in (None, "", 0):

            layer.changeAttributeValue(feature.id(), idx, k)
            k += 1