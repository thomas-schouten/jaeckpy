"""
Darstellung der Gefahrenebenen: KdP-Symbole aus SVG-Dateien, Farben für IK und GK.

Diese Funktionen laufen in QGIS (Python-Konsole oder ein aus QGIS gestartetes Skript).
"""

from __future__ import annotations

# Standard libraries
import os

# Standard libraries (typing)
from typing import Optional

# QGIS libraries (only available inside QGIS / its Python environment)
from qgis.core import (
    QgsRuleBasedRenderer,
    QgsSvgMarkerSymbolLayer,
    QgsMarkerSymbol,
    QgsLineSymbol,
    QgsFillSymbol,
    QgsSimpleLineSymbolLayer,
    QgsMarkerLineSymbolLayer,
    QgsSymbolLayer,
    QgsProperty,
    QgsUnitTypes,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.utils import iface


def set_kdp_style(
        layer: QgsVectorLayer,
        field_name: Optional[str] = None,
        svg_folder: Optional[str] = None,
        marker_size: float = 4.5,
        line_width: float = .25,
        marker_offset: Optional[float] = None,
        marker_int: Optional[float] = None,
        opacity: float = 0.5,
        DEBUG: bool = False,
    ) -> None:
    """
    Stellt eine KdP-Ebene mit Symbolen aus SVG-Dateien dar: eine Regel pro SVG-Datei für
    Objekte, deren Attribut `field_name` dem Dateinamen (ohne .svg) entspricht.

    - Punkte: SVG als Symbol, gedreht nach dem Attribut "rotation".
    - Linien: rote Linie mit wiederholtem SVG-Symbol (Bl-ak/Bl-wak um 180° gedreht).
    - Flächen: Füllung "yellow" (#f3e600) oder "brown" (#f39323) nach `field_name`.

    :param layer:           Ebene
    :type layer:            qgis.core.QgsVectorLayer
    :param field_name:      Attribut mit Symbolname bzw. Farbe
    :type field_name:       str
    :param svg_folder:      Ordner mit den SVG-Symbolen
    :type svg_folder:       str
    :param marker_size:     Symbolgrösse in mm (Standard: 4.5)
    :type marker_size:      float
    :param line_width:      Linienbreite in mm (Standard: 0.25)
    :type line_width:       float
    :param marker_offset:   Abstand der Symbole von der Linie in mm (Standard: marker_size / 8)
    :type marker_offset:    float
    :param marker_int:      Abstand der Symbole entlang der Linie in mm (Standard: marker_size · 1.25)
    :type marker_int:       float
    :param opacity:         Deckkraft der Flächen (Standard: 0.5)
    :type opacity:          float
    :param DEBUG:           Kontrollausgaben (Standard: False)
    :type DEBUG:            bool
    """
    # Reset rules
    rules = QgsRuleBasedRenderer.Rule(None)

    # Config
    if marker_offset == None:
        marker_offset = marker_size / 8
    
    if marker_int == None:
        marker_int = marker_size * 1.25
    
    # ── DEBUG ──────────────────────────────────────────────────────────────
    if DEBUG is True:
        print("SVG folder:", svg_folder)
        print("Files found:", os.listdir(svg_folder))
        print("Layer field name:", field_name)
        print("Feature count:", layer.featureCount())

        # Check what values are actually in the field
        for f in layer.getFeatures():
            print(repr(f[field_name]))
    # ── END DEBUG ──────────────────────────────────────────────────────────

    for filename in os.listdir(svg_folder):
        if not filename.lower().endswith(".svg"):
            continue

        name = os.path.splitext(filename)[0]
        svg_path = os.path.join(svg_folder, filename)

        if layer.geometryType() == 0:  # Point
            svg_layer = QgsSvgMarkerSymbolLayer(svg_path)
            svg_layer.setSize(marker_size)
            svg_layer.setSizeUnit(QgsUnitTypes.RenderMillimeters)
            svg_layer.setDataDefinedProperty(
                QgsSymbolLayer.PropertyAngle,
                QgsProperty.fromField("rotation")
            )
            symbol = QgsMarkerSymbol()
            symbol.changeSymbolLayer(0, svg_layer)

        if layer.geometryType() == 1:  # Line
            line_layer = QgsSimpleLineSymbolLayer()
            line_layer.setColor(QColor("#b71c1c"))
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

            marker_line.setOffsetAlongLine(marker_int / 2)
            marker_line.setOffsetAlongLineUnit(QgsUnitTypes.RenderMillimeters)

            symbol = QgsLineSymbol()
            symbol.changeSymbolLayer(0, line_layer)
            symbol.appendSymbolLayer(marker_line)
        
        if layer.geometryType() == 2:  # Polygon
            for colour_value, hex_colour in [("yellow", "#f3e600"), ("brown", "#f39323")]:
                symbol = QgsFillSymbol()
                symbol_layer = symbol.symbolLayer(0)
                symbol_layer.setFillColor(QColor(hex_colour))
                symbol_layer.setStrokeColor(QColor("black"))
                symbol_layer.setStrokeWidth(0.1)
                symbol_layer.setStrokeStyle(Qt.SolidLine)
                symbol.setOpacity(opacity)

                rule = QgsRuleBasedRenderer.Rule(symbol)
                rule.setLabel(colour_value)
                rule.setFilterExpression(f'"{field_name}" = \'{colour_value}\'')
                rules.appendChild(rule)

            renderer = QgsRuleBasedRenderer(rules)
            layer.setRenderer(renderer)
            layer.triggerRepaint()
            iface.layerTreeView().refreshLayerSymbology(layer.id())
            return  # done, no need to fall through to the SVG rule logic below

        rule = QgsRuleBasedRenderer.Rule(symbol)
        rule.setLabel(name)
        rule.setFilterExpression(f'"{field_name}" = \'{name}\'')
        rules.appendChild(rule)

    renderer = QgsRuleBasedRenderer(rules)
    layer.setRenderer(renderer)
    layer.triggerRepaint()
    iface.layerTreeView().refreshLayerSymbology(layer.id())


def set_ik_style(
        layer: QgsVectorLayer,
        field_name: str = "int",
        opacity: float = 0.5,
    ) -> None:
    """
    Färbt IK-Flächen nach Intensität, ohne Umrandung: 0 transparent, 1 gelb, 2 blau, 3 rot.

    :param layer:       Ebene
    :type layer:        qgis.core.QgsVectorLayer
    :param field_name:  Attribut mit der Intensität (Standard: "int")
    :type field_name:   str
    :param opacity:     Deckkraft (Standard: 0.5)
    :type opacity:      float
    """
    INTENSITY_STYLES = {
        0: {"fill": None},
        1: {"fill": "#c0ffc0"},
        2: {"fill": "#56ff00"},
        3: {"fill": "#2cc000"},
    }

    rules = QgsRuleBasedRenderer.Rule(None)

    for intensity, style in INTENSITY_STYLES.items():
        sym = QgsFillSymbol.createSimple({})

        if style["fill"] is None:
            # Fully transparent, no border
            sym.symbolLayer(0).setBrushStyle(Qt.NoBrush)
        else:
            sym.symbolLayer(0).setColor(QColor(style["fill"]))
            sym.setOpacity(opacity)

        # No edge in either case
        sym.symbolLayer(0).setStrokeStyle(Qt.NoPen)

        rule = QgsRuleBasedRenderer.Rule(sym)
        rule.setFilterExpression(f'"{field_name}" = {intensity}')
        rule.setLabel(str(intensity))
        rules.appendChild(rule)

    renderer = QgsRuleBasedRenderer(rules)
    layer.setRenderer(renderer)
    layer.triggerRepaint()


def set_gk_style(
        layer: QgsVectorLayer,
        field_name: str = "matrix_nr",
        kategorie: Optional[str] = None,
        opacity: float = 0.5,
    ) -> None:
    """
    Färbt Gefahrenkarten-Flächen nach Matrixnummer.

    - Hm/St/Rs, Skala 1-9: 1-3 gelb (gering), 4-6 blau (mittel), 7-9 rot (erheblich).
    - Rp, Skala 1-3: 1 gelb, 2 blau, 3 rot.

    :param layer:       Ebene
    :type layer:        qgis.core.QgsVectorLayer
    :param field_name:  Attribut mit der Matrixnummer (Standard: "matrix_nr")
    :type field_name:   str
    :param kategorie:   Prozess; "Rp" wählt die Skala 1-3 (Standard: Skala 1-9)
    :type kategorie:    str
    :param opacity:     Deckkraft (Standard: 0.5)
    :type opacity:      float
    """
    # Full 9-step scale: 3 shades per colour band, darkest = most severe within its band
    GK_STYLES_9 = {
        1: "#ede417", 2: "#7ecef1", 3: "#7ecef1",
        4: "#7ecef1", 5: "#7ecef1", 6: "#e41d1c",
        7: "#e41d1c", 8: "#e41d1c", 9: "#e41d1c",
    }

    # Rp uses only the three base colours, one per severity level
    GK_STYLES_3 = {
        1: "#ede417",  # gelb
        2: "#7ecef1",  # blau
        3: "#e41d1c",  # rot
    }

    styles = GK_STYLES_3 if kategorie == "Rp" else GK_STYLES_9

    rules = QgsRuleBasedRenderer.Rule(None)

    for value, color_hex in styles.items():
        sym = QgsFillSymbol.createSimple({})
        sym.symbolLayer(0).setColor(QColor(color_hex))
        sym.symbolLayer(0).setStrokeColor(QColor(color_hex))
        sym.symbolLayer(0).setStrokeWidth(0.5)
        sym.setOpacity(opacity)

        rule = QgsRuleBasedRenderer.Rule(sym)
        rule.setFilterExpression(f'"{field_name}" = {value}')
        rule.setLabel(str(value))
        rules.appendChild(rule)

    # Catch-all for anything outside the expected range (e.g. NULL), fully transparent
    else_sym = QgsFillSymbol.createSimple({})
    else_sym.symbolLayer(0).setBrushStyle(Qt.NoBrush)
    else_sym.symbolLayer(0).setStrokeStyle(Qt.NoPen)
    else_rule = QgsRuleBasedRenderer.Rule(else_sym)
    else_rule.setFilterExpression("ELSE")
    else_rule.setLabel("kein Wert")
    rules.appendChild(else_rule)

    renderer = QgsRuleBasedRenderer(rules)
    layer.setRenderer(renderer)
    layer.triggerRepaint()
