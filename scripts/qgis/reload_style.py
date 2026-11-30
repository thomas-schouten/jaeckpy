from qgis.core import QgsStyle, QgsProject
import qgis

STYLE_PATH = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Symbolbaukasten KdP\QGIS\Phaenomene.xml"

# Reload original symbols
default_style = QgsStyle.defaultStyle()
default_style.importXml(STYLE_PATH)

# Rebuild renderers on all layers
for layer in QgsProject.instance().mapLayers().values():
    renderer = layer.renderer()
    if renderer is None or renderer.type() != "RuleRenderer":
        continue
    for rule in renderer.rootRule().children():
        symbol = default_style.symbol(rule.label())
        if symbol:
            rule.setSymbol(symbol.clone())
    layer.triggerRepaint()

qgis.utils.iface.mapCanvas().clearCache()
qgis.utils.iface.mapCanvas().refresh()
print("Restored.")