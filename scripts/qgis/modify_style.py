from qgis.core import QgsStyle, QgsProject
from qgis.PyQt.QtGui import QColor
import qgis, base64

STYLE_PATH = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Symbolbaukasten KdP\QGIS\Phaenomene_ThS.xml"
RECOLOUR_SYMBOLS = ["G-Fels-kl", "G-Fels-gr"]
NEW_COLOUR = "#464646"
OLD_COLOUR = "#b4b4b4"
FACTOR = 1

# -- Reload original XML -----------------------------------
default_style = QgsStyle.defaultStyle()
default_style.importXml(STYLE_PATH)

# -- Helper: double size of all layers in a symbol ---------
def double_size(symbol):
    for i in range(symbol.symbolLayerCount()):
        sl = symbol.symbolLayer(i)

        # Double size/width depending on layer type
        if hasattr(sl, 'size'):
            sl.setSize(sl.size() * FACTOR)
        if hasattr(sl, 'width'):
            sl.setWidth(sl.width() * FACTOR)
        if hasattr(sl, 'interval'):
            sl.setInterval(sl.interval() * FACTOR)
        if hasattr(sl, 'offset'):
            sl.setOffset(sl.offset() * FACTOR)

        # Recurse into sub-symbols
        if hasattr(sl, 'subSymbol') and sl.subSymbol():
            double_size(sl.subSymbol())

# -- Helper: recolour embedded SVG base64 ------------------
def recolour_svg(symbol, old_hex, new_hex):
    for i in range(symbol.symbolLayerCount()):
        sl = symbol.symbolLayer(i)
        if sl.layerType() == "SvgMarker":
            raw = sl.path()
            b64 = raw.replace("base64:", "")
            svg = base64.b64decode(b64).decode("utf-8")
            if old_hex in svg:
                svg = svg.replace(old_hex, new_hex)
                sl.setPath("base64:" + base64.b64encode(svg.encode("utf-8")).decode("utf-8"))
                print(f"  SVG recoloured: {old_hex} → {new_hex}")
        if hasattr(sl, 'subSymbol') and sl.subSymbol():
            recolour_svg(sl.subSymbol(), old_hex, new_hex)

# -- Process all symbols -----------------------------------
for symbol_name in default_style.symbolNames():
    symbol = default_style.symbol(symbol_name)
    if symbol is None:
        continue

    # Double size
    double_size(symbol)

    # Recolour if in list
    if symbol_name in RECOLOUR_SYMBOLS:
        print(f"Recolouring {symbol_name}...")
        recolour_svg(symbol, OLD_COLOUR, NEW_COLOUR)
        # Also set QGIS-level colour override as backup
        for i in range(symbol.symbolLayerCount()):
            sl = symbol.symbolLayer(i)
            if hasattr(sl, 'subSymbol') and sl.subSymbol():
                sub_sl = sl.subSymbol().symbolLayer(0)
                sub_sl.setColor(QColor(NEW_COLOUR))
                sub_sl.setStrokeColor(QColor(NEW_COLOUR))
                
    if symbol_name in RECOLOUR_SYMBOLS:
        print(f"Recolouring {symbol_name}...")
        recolour_svg(symbol, OLD_COLOUR, NEW_COLOUR)
        for i in range(symbol.symbolLayerCount()):
            sl = symbol.symbolLayer(i)
            # Recolour the MarkerLine itself
            sl.setColor(QColor(NEW_COLOUR))
            sl.setStrokeColor(QColor(NEW_COLOUR))
            # Recolour the sub-symbol (SvgMarker)
            if hasattr(sl, 'subSymbol') and sl.subSymbol():
                sub_sl = sl.subSymbol().symbolLayer(0)
                sub_sl.setColor(QColor(NEW_COLOUR))
                sub_sl.setStrokeColor(QColor(NEW_COLOUR))

    default_style.addSymbol(symbol_name, symbol, True)

# -- Rebuild renderers on all layers -----------------------
for layer in QgsProject.instance().mapLayers().values():
    renderer = layer.renderer()
    if renderer is None or renderer.type() != "RuleRenderer":
        continue
    for rule in renderer.rootRule().children():
        updated_symbol = default_style.symbol(rule.label())
        if updated_symbol:
            rule.setSymbol(updated_symbol.clone())
    layer.triggerRepaint()
    
for layer in QgsProject.instance().mapLayers().values():
    renderer = layer.renderer()
    if renderer and renderer.type() == "RuleRenderer":
        print(f"\nLayer: {layer.name()}")
        for rule in renderer.rootRule().children():
            print(f"  label='{rule.label()}' | filter='{rule.filterExpression()}'")

qgis.utils.iface.mapCanvas().clearCache()
qgis.utils.iface.mapCanvas().refresh()

# -- Save modified style back to XML ----------------------
# default_style.exportXml(STYLE_PATH, default_style.symbolNames())
# print("Style saved to XML.")

print("Done.")