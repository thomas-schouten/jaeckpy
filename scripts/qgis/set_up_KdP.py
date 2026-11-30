from qgis.core import (
    QgsProject, QgsVectorLayer, QgsVectorFileWriter,
    QgsStyle, QgsCoordinateTransformContext,
    QgsField, QgsRuleBasedRenderer, QgsSymbol
)
from qgis.PyQt.QtCore import QVariant

# -- Config ------------------------------------------------
SOURCE_LAYER_NAME = "Grundlage KpP_IK_Feldaufzeichungen_20260430JF"
STYLE_PATH = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Symbolbaukasten KdP\QGIS\Phaenomene.xml"
GPKG_PATH  = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\KdP.gpkg"

LAYERS = [
    ("KdP_Point",   "Point"),
    ("KdP_Line",    "LineString"),
    ("KdP_Polygon", "Polygon"),
]

# -- Get CRS from source layer -----------------------------
source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
if not source_layers:
    raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
source_crs = source_layers[0].crs()

# -- Import symbols into project style library -------------
default_style = QgsStyle.defaultStyle()
success = default_style.importXml(STYLE_PATH)
print("Style import success:", success)
all_symbols = default_style.symbolNames()
print(f"{len(all_symbols)} symbols loaded:", all_symbols)

# -- Build rule-based renderer from all symbols ------------
def make_renderer(layer):
    renderer = QgsRuleBasedRenderer(QgsSymbol.defaultSymbol(layer.geometryType()))
    root_rule = renderer.rootRule()
    root_rule.removeChildAt(0)

    for symbol_name in all_symbols:
        symbol = default_style.symbol(symbol_name)
        if symbol is None:
            continue

        rule = QgsRuleBasedRenderer.Rule(symbol.clone())
        rule.setLabel(symbol_name)
        rule.setFilterExpression(f'"code" = \'{symbol_name}\'')
        root_rule.appendChild(rule)

    # Fallback for unmatched codes
    fallback = QgsRuleBasedRenderer.Rule(QgsSymbol.defaultSymbol(layer.geometryType()))
    fallback.setLabel("Unknown code")
    fallback.setIsElse(True)
    root_rule.appendChild(fallback)

    return renderer

# -- Create, save and style each layer ---------------------
created_layers = []

for layer_name, geometry_type in LAYERS:
    # Create memory layer with 'code' field
    mem_layer = QgsVectorLayer(geometry_type, layer_name, "memory")
    mem_layer.setCrs(source_crs)
    mem_layer.dataProvider().addAttributes([QgsField("code", QVariant.String)])
    mem_layer.updateFields()

    # Save to GeoPackage
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName  = layer_name
    options.actionOnExistingFile = (
        QgsVectorFileWriter.CreateOrOverwriteFile if layer_name == LAYERS[0][0]
        else QgsVectorFileWriter.CreateOrOverwriteLayer
    )

    error, msg, _, _ = QgsVectorFileWriter.writeAsVectorFormatV3(
        mem_layer,
        GPKG_PATH,
        QgsCoordinateTransformContext(),
        options
    )
    if error != QgsVectorFileWriter.NoError:
        raise Exception(f"Failed to save '{layer_name}': {msg}")

    # Reload from GeoPackage
    gpkg_layer = QgsVectorLayer(f"{GPKG_PATH}|layername={layer_name}", layer_name, "ogr")
    if not gpkg_layer.isValid():
        raise Exception(f"Failed to load '{layer_name}' from GeoPackage.")

    # Apply rule-based renderer
    gpkg_layer.setRenderer(make_renderer(gpkg_layer))
    gpkg_layer.triggerRepaint()

    created_layers.append(gpkg_layer)
    print(f"'{layer_name}' created and styled.")

# -- Create "KdP" group and add layers ---------------------
root = QgsProject.instance().layerTreeRoot()
kdp_group = root.addGroup("KdP")

for layer in created_layers:
    QgsProject.instance().addMapLayer(layer, False)
    kdp_group.addLayer(layer)

print("Done — group 'KdP' ready for digitising.")