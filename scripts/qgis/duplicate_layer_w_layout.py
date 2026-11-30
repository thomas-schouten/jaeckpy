from qgis.core import (
    QgsProject, QgsVectorLayer, QgsVectorFileWriter,
    QgsCoordinateTransformContext, QgsWkbTypes
)
import os
import time

# -- Config ------------------------------------------------
SOURCE_GROUP_NAME = "Intensitätskarten"
NEW_GROUP_NAME    = "Intensitätskarten_TEST"
GPKG_PATH         = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\241023_Intensitaetskarten_Greifensee_TEST2.gpkg"

# -- Helper: save empty layer to GeoPackage ----------------
def save_layer_to_gpkg(layer, gpkg_path, layer_name):
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName  = layer_name
    options.actionOnExistingFile = (
        QgsVectorFileWriter.CreateOrOverwriteLayer
        if os.path.exists(gpkg_path)
        else QgsVectorFileWriter.CreateOrOverwriteFile
    )
    error, msg, _, _ = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer,
        gpkg_path,
        QgsCoordinateTransformContext(),
        options,
    )
    if error != QgsVectorFileWriter.NoError:
        print(f"  ERROR saving '{layer_name}': {msg}")
        return False
    return True

# -- Main --------------------------------------------------
root = QgsProject.instance().layerTreeRoot()

source_group = root.findGroup(SOURCE_GROUP_NAME)
if not source_group:
    raise Exception(f"Source group '{SOURCE_GROUP_NAME}' not found.")

existing_test_group = root.findGroup(NEW_GROUP_NAME)
if existing_test_group:
    root.removeChildNode(existing_test_group)
    print(f"Removed existing group '{NEW_GROUP_NAME}'.")

new_group = root.addGroup(NEW_GROUP_NAME)
print(f"Created group '{NEW_GROUP_NAME}'.")

created     = 0
failed      = 0
loaded_layers = []  # <-- track all gpkg layers added to project

for tree_layer in source_group.findLayers():
    src_layer  = tree_layer.layer()
    layer_name = src_layer.name()

    if not src_layer.isValid():
        print(f"  SKIPPING '{layer_name}' — layer is not valid.")
        failed += 1
        continue

    geom_type = QgsWkbTypes.displayString(src_layer.wkbType())
    crs_str   = src_layer.crs().authid()

    mem_layer = QgsVectorLayer(f"{geom_type}?crs={crs_str}", layer_name, "memory")
    pr = mem_layer.dataProvider()
    pr.addAttributes(src_layer.fields().toList())
    mem_layer.updateFields()

    saved = save_layer_to_gpkg(mem_layer, GPKG_PATH, layer_name)
    del mem_layer  # <-- release memory layer immediately after saving
    if not saved:
        failed += 1
        continue

    time.sleep(0.5)

    gpkg_layer = QgsVectorLayer(
        f"{GPKG_PATH}|layername={layer_name}|option:update=yes", layer_name, "ogr"
    )
    if not gpkg_layer.isValid():
        print(f"  WARNING: Reloaded layer '{layer_name}' is not valid.")
        failed += 1
        continue

    gpkg_layer.setRenderer(src_layer.renderer().clone())
    gpkg_layer.triggerRepaint()
    QgsProject.instance().addMapLayer(gpkg_layer, False)
    new_group.addLayer(gpkg_layer)

    loaded_layers.append(gpkg_layer)  # <-- track it
    print(f"  Duplicated '{layer_name}'.")
    created += 1

print(f"\nDone! {created} layers duplicated, {failed} failed.")

# -- Cleanup -----------------------------------------------
for layer in loaded_layers:
    if layer.isEditable():
        layer.rollBack()
    layer.dataProvider().reloadData()

del loaded_layers
del new_group
del root
del source_group