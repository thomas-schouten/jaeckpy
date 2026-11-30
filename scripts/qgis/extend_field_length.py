from qgis.core import QgsProject, QgsField
from PyQt5.QtCore import QVariant

# --- Configure ---
layer_name = 'Tobel'
field_name = 'Notes'
new_length = 254

# --- Run ---
project = QgsProject.instance()
layers = project.mapLayersByName(layer_name)

if not layers:
    print(f"ERROR: Layer '{layer_name}' not found.")
else:
    layer = layers[0]
    field_idx = layer.fields().indexOf(field_name)

    if field_idx == -1:
        print(f"ERROR: Field '{field_name}' not found.")
    else:
        temp_field_name = 'tmp'  # short enough for Shapefile

        # Step 1: Add temp field with new length
        layer.startEditing()
        layer.addAttribute(QgsField(temp_field_name, QVariant.String, 'String', new_length))
        layer.commitChanges()
        print("Step 1 done: temp field added.")

        # Step 2: Copy values from old field to temp field
        layer.startEditing()
        temp_idx = layer.fields().indexOf(temp_field_name)
        for feat in layer.getFeatures():
            layer.changeAttributeValue(feat.id(), temp_idx, feat[field_name])
        layer.commitChanges()
        print("Step 2 done: values copied.")

        # Step 3: Delete old field
        layer.startEditing()
        old_idx = layer.fields().indexOf(field_name)
        layer.deleteAttribute(old_idx)
        layer.commitChanges()
        print("Step 3 done: old field deleted.")

        # Step 4: Rename temp field to original name
        layer.startEditing()
        temp_idx = layer.fields().indexOf(temp_field_name)
        layer.renameAttribute(temp_idx, field_name)
        layer.commitChanges()
        print("Step 4 done: temp field renamed.")

        print(f"\nDone. Field '{field_name}' now has length {new_length}.")