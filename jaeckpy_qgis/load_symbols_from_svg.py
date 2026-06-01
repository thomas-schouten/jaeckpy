import os

layer = QgsProject.instance().mapLayersByName("KdP_Line")[0]
field_name = "code"
svg_folder = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\J_Symbole"

rules = QgsRuleBasedRenderer.Rule(None)

# Config
marker_size = 4.5
line_width = .25
marker_offset = marker_size / 8
marker_int = marker_size * 2

for filename in os.listdir(svg_folder):
    if not filename.lower().endswith(".svg"):
        continue

    name = os.path.splitext(filename)[0]
    svg_path = os.path.join(svg_folder, filename)

    if layer.geometryType() == 1:  # Line
        line_layer = QgsSimpleLineSymbolLayer()
        line_layer.setColor(QColor("black"))
        line_layer.setWidth(line_width)

        svg_marker = QgsSvgMarkerSymbolLayer(svg_path)
        svg_marker.setSize(marker_size)
        svg_marker.setSizeUnit(QgsUnitTypes.RenderMillimeters)
        
        if name in ("Bl-ak", "Bl-wak"):
            svg_marker.setAngle(180)

        marker_symbol = QgsMarkerSymbol()
        marker_symbol.changeSymbolLayer(0, svg_marker)

        marker_line = QgsMarkerLineSymbolLayer()
        marker_line.setSubSymbol(marker_symbol)
        marker_line.setPlacement(QgsMarkerLineSymbolLayer.Interval)
        marker_line.setInterval(marker_int)
        marker_line.setIntervalUnit(QgsUnitTypes.RenderMillimeters)
        marker_line.setOffset(marker_offset)
        marker_line.setOffsetUnit(QgsUnitTypes.RenderMillimeters)

        symbol = QgsLineSymbol()
        symbol.changeSymbolLayer(0, line_layer)
        symbol.appendSymbolLayer(marker_line)

    else:  # Point or Polygon
        svg_layer = QgsSvgMarkerSymbolLayer(svg_path)
        svg_layer.setSize(marker_size)
        svg_layer.setSizeUnit(QgsUnitTypes.RenderMillimeters)
        svg_layer.setDataDefinedProperty(
            QgsSymbolLayer.PropertyAngle,
            QgsProperty.fromField("rotation")
        )
        symbol = QgsMarkerSymbol()
        symbol.changeSymbolLayer(0, svg_layer)

    rule = QgsRuleBasedRenderer.Rule(symbol)
    rule.setLabel(name)
    rule.setFilterExpression(f'"{field_name}" = \'{name}\'')
    rules.appendChild(rule)

renderer = QgsRuleBasedRenderer(rules)
layer.setRenderer(renderer)
layer.triggerRepaint()
iface.layerTreeView().refreshLayerSymbology(layer.id())