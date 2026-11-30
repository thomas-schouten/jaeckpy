from qgis.core import QgsStyle, QgsProject
from qgis.PyQt.QtGui import QColor
import qgis

default_style = QgsStyle.defaultStyle()
symbol = default_style.symbol("G-Fels-gr")
sl = symbol.symbolLayer(0).subSymbol().symbolLayer(0)
sl.setStrokeColor(QColor("#2337C6"))  # test with something flashy

# Force replace in every matching rule
for layer in QgsProject.instance().mapLayers().values():
    renderer = layer.renderer()
    if renderer is None or renderer.type() != "RuleRenderer":
        continue
    for rule in renderer.rootRule().children():
        if rule.label() == "G-Fels-gr":
            rule.setSymbol(symbol.clone())  # force overwrite the cloned copy
    layer.triggerRepaint()
    
qgis.utils.iface.mapCanvas().clearCache()
qgis.utils.iface.mapCanvas().refresh()

print("Done.")