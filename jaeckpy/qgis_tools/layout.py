"""
Drucklayouts in QGIS: Kartenblätter aus Rechtecken, Koordinatenticks, PDF-Export, Drucken, Bildschirmkopien.

Diese Funktionen laufen in QGIS (Python-Konsole oder ein aus QGIS gestartetes Skript).
"""

from __future__ import annotations

# Standard libraries
import os

# Standard libraries (typing)
from typing import Literal, Optional, Sequence, Union

# QGIS libraries (only available inside QGIS / its Python environment)
from qgis.core import (
    QgsProject,
    QgsPrintLayout,
    QgsLayoutExporter,
    QgsLayoutItemMap,
    QgsLayoutItemPicture,
    QgsLayoutItemLabel,
    QgsLayoutItemScaleBar,
    QgsLayoutItemPage,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsApplication,
    QgsGeometry,
    QgsLayoutItemMapGrid,
    QgsPointXY,
    QgsUnitTypes,
    QgsRectangle,
)
from qgis.PyQt.QtGui import QColor, QFont
from qgis.utils import iface
from qgis.PyQt.QtPrintSupport import QPrinter

# Local libraries
from .layers import get_rectangle_geometry, rectangle_orientation, set_visible_layers, make_safe_filename


def add_coordinate_ticks(
        map_item: QgsLayoutItemMap,
        interval_x: float = 1000,
        interval_y: float = 1000,
        tick_length: float = 3,
    ) -> QgsLayoutItemMapGrid:
    """
    Fügt einer Layoutkarte Koordinatenticks mit Beschriftung am Rand hinzu (ohne Gitterlinien).

    :param map_item:    Karte im Layout
    :type map_item:     qgis.core.QgsLayoutItemMap
    :param interval_x:  Abstand in m (Standard: 1000)
    :type interval_x:   float
    :param interval_y:  Abstand in m (Standard: 1000)
    :type interval_y:   float
    :param tick_length: Länge der Ticks in mm (Standard: 3)
    :type tick_length:  float

    :return:            Gitter
    :rtype:             qgis.core.QgsLayoutItemMapGrid
    """

    grid = QgsLayoutItemMapGrid("coord_ticks", map_item)
    map_item.grids().addGrid(grid)

    grid.setEnabled(True)

    # spacing
    grid.setIntervalX(interval_x)
    grid.setIntervalY(interval_y)

    # ❗ no grid lines inside map
    grid.setStyle(QgsLayoutItemMapGrid.FrameAnnotationsOnly)

    # coordinate labels
    grid.setAnnotationEnabled(True)
    grid.setAnnotationPrecision(0)
    # --- Important: Set annotation per border side ---
    # Apply labels inside frame (1) for all sides
    # --- Set label position to "Inside frame" for each side ---
    grid.setAnnotationPosition(QgsLayoutItemMapGrid.InsideMapFrame, QgsLayoutItemMapGrid.Top)
    grid.setAnnotationPosition(QgsLayoutItemMapGrid.InsideMapFrame, QgsLayoutItemMapGrid.Bottom)
    grid.setAnnotationPosition(QgsLayoutItemMapGrid.InsideMapFrame, QgsLayoutItemMapGrid.Left)
    grid.setAnnotationPosition(QgsLayoutItemMapGrid.InsideMapFrame, QgsLayoutItemMapGrid.Right)

    # Optional: control label direction relative to ticks
    grid.setAnnotationDirection(QgsLayoutItemMapGrid.Horizontal, QgsLayoutItemMapGrid.Top)
    grid.setAnnotationDirection(QgsLayoutItemMapGrid.Horizontal, QgsLayoutItemMapGrid.Bottom)
    grid.setAnnotationDirection(QgsLayoutItemMapGrid.Vertical, QgsLayoutItemMapGrid.Left)
    grid.setAnnotationDirection(QgsLayoutItemMapGrid.Vertical, QgsLayoutItemMapGrid.Right)

    # frame + ticks
    grid.setFrameStyle(QgsLayoutItemMapGrid.InteriorTicks)
    grid.setFrameWidth(tick_length)
    
    map_item.update()

    return grid


def create_layout(
        name: str,
        orientation: "QgsLayoutItemPage.Orientation",
        rect_geom: QgsGeometry,
        rect_name: str,
        scale: float,
        title: str = "Karte",
        north_arrow_path: str = QgsApplication.svgPaths()[0] + "/arrows/NorthArrow_04.svg",
        margin_mm: float = 5,
    ) -> QgsPrintLayout:
    """
    Erstellt ein Drucklayout mit Karte, Platz für die Legende, Nordpfeil und Massstabsbalken.
    Ein Layout mit demselben Namen wird ersetzt.

    :param name:                Name des Layouts
    :type name:                 str
    :param orientation:         Hoch- oder Querformat
    :type orientation:          qgis.core.QgsLayoutItemPage.Orientation
    :param rect_geom:           Geometrie, die den Kartenausschnitt bestimmt
    :type rect_geom:            qgis.core.QgsGeometry
    :param rect_name:           Name des Kartenblatts (wird angezeigt)
    :type rect_name:            str
    :param scale:               Massstabszahl
    :type scale:                float
    :param title:               Titel (Standard: "Karte")
    :type title:                str
    :param north_arrow_path:    SVG des Nordpfeils (Standard: QGIS NorthArrow_04)
    :type north_arrow_path:     str
    :param margin_mm:           Seitenrand in mm (Standard: 5)
    :type margin_mm:            float

    :return:                    Layout
    :rtype:                     qgis.core.QgsPrintLayout
    """
    project = QgsProject.instance()
    manager = project.layoutManager()

    # Remove layout if it exists
    for l in manager.printLayouts():
        if l.name() == name:
            manager.removeLayout(l)

    # Create layout
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name)
    manager.addLayout(layout)

    # PAGE SETUP
    page = layout.pageCollection().pages()[0]
    page.setPageSize("A3", orientation)
    if orientation == QgsLayoutItemPage.Orientation.Landscape:
        paper_width_mm = 420
        paper_height_mm = 297
    else:
        paper_width_mm = 297
        paper_height_mm = 420

    # MAP FRAME
    map_item = QgsLayoutItemMap(layout)
    layout.addItem(map_item)

    map_width = paper_width_mm - 2 * margin_mm
    map_height = paper_height_mm - 2 * margin_mm

    map_item.attemptResize(QgsLayoutSize(map_width, map_height))
    map_item.attemptMove(QgsLayoutPoint(margin_mm, margin_mm), page=0)
    map_item.setExtent(rect_geom.boundingBox())
    map_item.setScale(scale)
    map_item.setCrs(project.crs())
    map_item.setFrameEnabled(True)

    # WHITE LEGEND BOX (top-left, behind map)
    legend_box = QgsLayoutItemLabel(layout)
    legend_box.setText("")
    legend_box.setFrameEnabled(True)
    legend_box.setBackgroundEnabled(True)
    legend_box.setBackgroundColor(QColor("white"))
    legend_box.attemptMove(QgsLayoutPoint(margin_mm, margin_mm))
    legend_box.attemptResize(QgsLayoutSize(65, 23))
    layout.addItem(legend_box)
    legend_box.stackBefore(map_item)  # ensure box is behind map

    # --- NORTH ARROW ---
    north_arrow = QgsLayoutItemPicture(layout)
    north_arrow.setPicturePath(north_arrow_path)

    # Move arrow down to make space for "N" on top
    north_arrow.attemptMove(QgsLayoutPoint(margin_mm + 3, margin_mm + 5))
    north_arrow.attemptResize(QgsLayoutSize(5, 10))
    layout.addItem(north_arrow)

    # --- "N" label on top of arrow ---
    north_label = QgsLayoutItemLabel(layout)
    north_label.setText("N")
    north_label.setFont(QFont("Arial", 12, QFont.Bold))  # bold N
    north_label.attemptMove(QgsLayoutPoint(margin_mm + 4, margin_mm + 2.5))  # center above arrow
    north_label.attemptResize(QgsLayoutSize(8, 8))  # small box just for the N
    layout.addItem(north_label)

    # LEGEND TEXT
    legend = QgsLayoutItemLabel(layout)
    font = QFont("Arial", 12)
    lines = [
        "Gefahrenkarte Zürichsee Rechtsufer",
        title,
        rect_name,
        "Situation 1:10'000"
    ]

    legend.setText("\n".join(lines))
    legend.setFont(font)
    layout.addItem(legend)

    # Let QGIS compute the exact size needed for this text/font in layout units (mm)
    legend.adjustSizeToText()
    text_size = legend.sizeWithUnits()
    text_width_mm = text_size.width() + 2.0    # buffer against word-wrap on the longest line
    text_height_mm = text_size.height() + .25  # buffer against bottom-line clipping

    top_padding_mm = 2.5
    bottom_padding_mm = 2.5
    right_padding_mm = top_padding_mm      # right margin = top margin
    left_text_offset_mm = 12               # left margin bigger, reserved for north arrow

    box_width = left_text_offset_mm + text_width_mm + right_padding_mm
    box_height = top_padding_mm + text_height_mm + bottom_padding_mm

    north_arrow_bottom_mm = 5 + 10
    box_height = max(box_height, north_arrow_bottom_mm + bottom_padding_mm)

    legend_box.attemptResize(QgsLayoutSize(box_width, box_height))

    legend.attemptMove(QgsLayoutPoint(margin_mm + left_text_offset_mm, margin_mm + top_padding_mm))
    legend.attemptResize(QgsLayoutSize(text_width_mm, text_height_mm))
    
    # SCALE BAR with white box behind it
    scale_box = QgsLayoutItemLabel(layout)
    scale_box.setText("")
    scale_box.setFrameEnabled(True)
    scale_box.setBackgroundEnabled(True)
    scale_box.setBackgroundColor(QColor("white"))
    scale_box_width = 65
    scale_box_height = 15
    scale_box.attemptMove(QgsLayoutPoint(paper_width_mm - margin_mm - scale_box_width, margin_mm))
    scale_box.attemptResize(QgsLayoutSize(scale_box_width, scale_box_height))
    layout.addItem(scale_box)

    scale_bar = QgsLayoutItemScaleBar(layout)
    layout.addItem(scale_bar)
    scale_bar.setStyle("Single Box")
    scale_bar.setLinkedMap(map_item)
    scale_bar.applyDefaultSize()
    scale_bar.attemptMove(QgsLayoutPoint(paper_width_mm - margin_mm - scale_box_width + 2, margin_mm + 2))
    
    # ⭐ Add inward ticks
    add_coordinate_ticks(map_item, interval_x=1000, interval_y=1000)

    layout.refresh()
    print(f"✅ Layout '{name}' created")
    return layout


def layout_on_rectangle(
        layout_name: str,
        layer_name: str,
        rect_name: str,
        rectangle_name_field: str,
        margin_mm: float = 5,
    ) -> None:
    """
    Passt Grösse und Lage der Karte in einem bestehenden Layout an ein Kartenblatt-Rechteck an
    (Seitenverhältnis bleibt erhalten).

    :param layout_name:             Name des Layouts
    :type layout_name:              str
    :param layer_name:              Ebene mit den Kartenblättern
    :type layer_name:               str
    :param rect_name:               Name des Kartenblatts
    :type rect_name:                str
    :param rectangle_name_field:    Attribut mit dem Namen
    :type rectangle_name_field:     str
    :param margin_mm:               Seitenrand in mm (Standard: 5)
    :type margin_mm:                float

    :raises ValueError:             wenn Layout, Karte, Ebene oder Objekt fehlt
    """
    project = QgsProject.instance()
    manager = project.layoutManager()

    # --- Get existing layout ---
    layout = next((l for l in manager.printLayouts() if l.name() == layout_name), None)
    if not layout:
        raise ValueError(f"Layout '{layout_name}' not found")

    # --- Get the map item ---
    map_item = next((i for i in layout.items() if isinstance(i, QgsLayoutItemMap)), None)
    if not map_item:
        raise ValueError("No map item found in layout")

    # --- Get rectangle layer ---
    layers = project.mapLayersByName(layer_name)
    if not layers:
        raise ValueError(f"Layer '{layer_name}' not found")
    layer = layers[0]

    # --- Find rectangle feature ---
    feature = next((f for f in layer.getFeatures() if f[rectangle_name_field] == rect_name), None)
    if not feature:
        raise ValueError(f"Rectangle '{rect_name}' not found")

    rect_geom = feature.geometry()
    rect_bbox = rect_geom.boundingBox()
    rect_width = rect_bbox.width()
    rect_height = rect_bbox.height()
    rect_aspect = rect_width / rect_height

    # --- Page size ---
    page = layout.pageCollection().pages()[0]
    paper_width_mm = page.pageSize().width()
    paper_height_mm = page.pageSize().height()
    available_width = paper_width_mm - 2 * margin_mm
    available_height = paper_height_mm - 2 * margin_mm
    available_aspect = available_width / available_height

    # --- Resize map frame to match rectangle aspect ratio ---
    if rect_aspect > available_aspect:
        map_width = available_width
        map_height = map_width / rect_aspect
    else:
        map_height = available_height
        map_width = map_height * rect_aspect

    # --- Position map frame at top-left margin and set extent ---
    map_item.attemptResize(QgsLayoutSize(map_width, map_height))
    map_item.attemptMove(QgsLayoutPoint(margin_mm, margin_mm))
    map_item.setExtent(rect_bbox)

    layout.refresh()

    print(f"✅ Layout '{layout_name}' updated to rectangle '{rect_name}'")


def export_layout_to_pdf(
        rect_name: str,
        type: str,
        layout: QgsPrintLayout,
        output_path: str,
        dpi: int = 300,
    ) -> None:
    """
    Exportiert ein Layout als ``<output_path>/<type>/<Blatt>_<type>.pdf`` (bzw.
    ``<output_path>/<Blatt>.pdf`` ohne `type`); eine bestehende Datei wird ersetzt.

    :param rect_name:   Name des Kartenblatts (für den Dateinamen)
    :type rect_name:    str
    :param type:        Kartentyp, z.B. "KdP", "IK", "GK"; auch Unterordner ("" = keiner)
    :type type:         str
    :param layout:      Layout
    :type layout:       qgis.core.QgsPrintLayout
    :param output_path: Ordner
    :type output_path:  str
    :param dpi:         Auflösung (Standard: 300)
    :type dpi:          int
    """
    # Ensure folder exists
    if not os.path.exists(output_path):
        os.makedirs(output_path)

    # Sanitize rectangle name to make a safe filename
    rect_name_safe = make_safe_filename(rect_name)

    # Full output path
    output_file = os.path.join(output_path, type, f"{rect_name_safe}_{type}.pdf" if type != "" else f"{rect_name_safe}.pdf")

    # Delete existing file if it exists
    if os.path.exists(output_file):
        os.remove(output_file)
        print(f"⚠️ Existing file '{output_file}' deleted")

    # Export PDF
    exporter = QgsLayoutExporter(layout)
    pdf_settings = QgsLayoutExporter.PdfExportSettings()
    pdf_settings.dpi = dpi
    result = exporter.exportToPdf(output_file, pdf_settings)

    if result == QgsLayoutExporter.Success:
        print(f"✅ Layout '{layout.name()}' saved to '{output_file}'")
    else:
        print(f"❌ Failed to save layout '{layout.name()}'")


def print_map_from_layout(
        layout: QgsPrintLayout,
        printer_name: str,
        paper_size: "QPrinter.PaperSize" = QPrinter.A3,
        orientation: "QPrinter.Orientation" = QPrinter.Portrait,
    ) -> None:
    r"""
    Druckt ein Layout auf einem Drucker.

    :param layout:          Layout
    :type layout:           qgis.core.QgsPrintLayout
    :param printer_name:    Drucker, z.B. "\\SVRZUDC01\Xerox 8045 farbig (ZU 2. OG)"
    :type printer_name:     str
    :param paper_size:      Papierformat (Standard: A3)
    :type paper_size:       QPrinter.PaperSize
    :param orientation:     Ausrichtung (Standard: Hochformat)
    :type orientation:      QPrinter.Orientation
    """
    printer = QPrinter()
    printer.setPrinterName(printer_name)
    printer.setPaperSize(paper_size)
    printer.setOrientation(orientation)
    printer.setFullPage(True)

    exporter = QgsLayoutExporter(layout)
    result = exporter.print(printer)

    if result == QgsLayoutExporter.Success:
        print(f"✅ Layout '{layout.name()}' sent to printer '{printer_name}' successfully")
    else:
        print(f"❌ Printing failed for layout '{layout.name()}'")


def make_map(
        rectangle_name: str,
        type: str = "",
        orientation: Literal["adjust", "portrait", "landscape"] = "adjust",
        scale: float = 1e4,
        layout_name: str = "Temp",
        north_arrow_path: str = QgsApplication.svgPaths()[0] + "/arrows/NorthArrow_04.svg",
        rectangle_name_field: str = "Name",
        layer_name: str = "Kartenblaetter",
        title: str = "Karte",
        dpi: int = 200,
        margin_mm: float = 5,
        open_map: bool = True,
        save_map: bool = False,
        output_path: str = os.getcwd(),
        print_map: bool = False,
        printer_name: str = r"\\SVRZUDC01\Xerox 8045 farbig (ZU 2. OG)",
    ) -> QgsPrintLayout:
    """
    Erstellt ein Kartenblatt in einem Aufruf: Rechteck holen, Layout erstellen, Karte
    einpassen und optional öffnen, als PDF speichern und/oder drucken.

    :param rectangle_name:          Name des Kartenblatts
    :type rectangle_name:           str
    :param type:                    Kartentyp für Dateiname/Unterordner, z.B. "KdP" (Standard: "")
    :type type:                     str
    :param orientation:             "adjust" (aus der Form des Rechtecks), "portrait" oder
                                    "landscape" (Standard: "adjust")
    :type orientation:              str
    :param scale:                   Massstabszahl (Standard: 10000)
    :type scale:                    float
    :param layout_name:             Name des Layouts (Standard: "Temp")
    :type layout_name:              str
    :param north_arrow_path:        SVG des Nordpfeils (Standard: QGIS NorthArrow_04)
    :type north_arrow_path:         str
    :param rectangle_name_field:    Attribut mit den Namen (Standard: "Name")
    :type rectangle_name_field:     str
    :param layer_name:              Ebene mit den Kartenblättern (Standard: "Kartenblaetter")
    :type layer_name:               str
    :param title:                   Titel (Standard: "Karte")
    :type title:                    str
    :param dpi:                     Auflösung des PDFs (Standard: 200)
    :type dpi:                      int
    :param margin_mm:               Seitenrand in mm (Standard: 5)
    :type margin_mm:                float
    :param open_map:                Layout-Designer öffnen (Standard: True)
    :type open_map:                 bool
    :param save_map:                als PDF speichern (Standard: False)
    :type save_map:                 bool
    :param output_path:             Ordner für das PDF (Standard: aktueller Ordner)
    :type output_path:              str
    :param print_map:               drucken (Standard: False)
    :type print_map:                bool
    :param printer_name:            Drucker (Standard: Xerox 8045, 2. OG)
    :type printer_name:             str

    :return:                        Layout
    :rtype:                         qgis.core.QgsPrintLayout
    """
    # Get rectangle geometry
    rect_geom = get_rectangle_geometry(
        layer_name,
        rectangle_name_field,
        rectangle_name,
    )
    
    # Get page orientation
    if orientation == "adjust":
        page_orientation = rectangle_orientation(
            layer_name,
            rectangle_name_field,
            rectangle_name,
        )
    else:
        page_orientation = (
            QgsLayoutItemPage.Orientation.Portrait
            if orientation.lower() == "portrait"
            else QgsLayoutItemPage.Orientation.Landscape
        )
    
    # Create layout (keep reference)
    layout = create_layout(
        layout_name,
        page_orientation,
        rect_geom,
        rectangle_name,
        scale=scale,
        title=title,
        north_arrow_path=north_arrow_path,
        margin_mm=margin_mm,
    )
    
    # Adjust map to rectangle
    layout_on_rectangle(
        layout_name,
        layer_name,
        rectangle_name,
        rectangle_name_field,
        margin_mm,
    )
    
    if open_map == True:
        # Open layout designer
        iface.openLayoutDesigner(layout)
        
    if save_map == True:
        # Save map
        export_layout_to_pdf(rectangle_name, type, layout, output_path, dpi)

    if print_map == True:
        # Print layout
        print_map_from_layout(layout, printer_name)

    return layout


def print_screen(
        center_x: float,
        center_y: float,
        scale: float,
        page_width: float,
        page_height: float,
        OUTPUT_PATH: str,
        visible_layers: Optional[Sequence[str]] = None,
        dpi: int = 300,
    ) -> None:
    """
    Exportiert einen Kartenausschnitt ohne Rahmen um einen Mittelpunkt in einem bestimmten
    Massstab als PDF oder Bild (Layout "Auto Map", wird jedes Mal ersetzt).

    :param center_x:        Ostwert des Mittelpunkts
    :type center_x:         float
    :param center_y:        Nordwert des Mittelpunkts
    :type center_y:         float
    :param scale:           Massstabszahl
    :type scale:            float
    :param page_width:      Seitenbreite in mm
    :type page_width:       float
    :param page_height:     Seitenhöhe in mm
    :type page_height:      float
    :param OUTPUT_PATH:     Datei: .pdf, .png, .jpg oder .jpeg
    :type OUTPUT_PATH:      str
    :param visible_layers:  sichtbare Ebenen, alle anderen werden ausgeblendet (Standard: unverändert)
    :type visible_layers:   list of str
    :param dpi:             Auflösung (Standard: 300)
    :type dpi:              int

    :raises ValueError:     bei nicht unterstütztem Dateiformat
    """
    if visible_layers is not None:
        set_visible_layers(visible_layers)

    project = QgsProject.instance()

    # -----------------------------
    # Remove any existing layout with the same name
    # -----------------------------
    layout_manager = project.layoutManager()
    existing = layout_manager.layoutByName("Auto Map")
    if existing is not None:
        layout_manager.removeLayout(existing)

    # -----------------------------
    # Create layout
    # -----------------------------
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName("Auto Map")

    page = layout.pageCollection().pages()[0]
    page.setPageSize(
        QgsLayoutSize(
            page_width,
            page_height,
            QgsUnitTypes.LayoutMillimeters
        )
    )

    layout_manager.addLayout(layout)

    # -----------------------------
    # Add map frame
    # -----------------------------
    map_item = QgsLayoutItemMap(layout)

    map_item.attemptMove(
        QgsLayoutPoint(
            0,
            0,
            QgsUnitTypes.LayoutMillimeters
        )
    )

    map_item.attemptResize(
        QgsLayoutSize(
            page_width,
            page_height,
            QgsUnitTypes.LayoutMillimeters
        )
    )

    layout.addLayoutItem(map_item)

    # -----------------------------
    # Use current visible layers
    # -----------------------------
    map_layers = []

    if visible_layers is None:
        # If no specific visible layers are provided, use all layers in the project
        map_layers = list(project.mapLayers().values())

    else:
        for name in visible_layers:
            layers = project.mapLayersByName(name)
            if layers:
                map_layers.append(layers[0])

        map_item.setLayers(map_layers)

    # -----------------------------
    # Centre and scale
    # -----------------------------
    # Give the map item an initial (arbitrary size) extent centered on the target point
    center_point = QgsPointXY(center_x, center_y)
    initial_extent = QgsRectangle(
        center_point.x() - 1,
        center_point.y() - 1,
        center_point.x() + 1,
        center_point.y() + 1
    )
    map_item.setExtent(initial_extent)

    # Now rescale around that same center
    map_item.setScale(scale)

    # -----------------------------
    # Export
    # -----------------------------
    exporter = QgsLayoutExporter(layout)

    if OUTPUT_PATH.lower().endswith(".pdf"):
        pdf_settings = QgsLayoutExporter.PdfExportSettings()
        pdf_settings.dpi = dpi
        exporter.exportToPdf(OUTPUT_PATH, pdf_settings)
    elif OUTPUT_PATH.lower().endswith((".png", ".jpg", ".jpeg")):
        image_settings = QgsLayoutExporter.ImageExportSettings()
        image_settings.dpi = dpi
        exporter.exportToImage(OUTPUT_PATH, image_settings)
    else:
        raise ValueError("Unsupported output format. Please use .pdf, .png, .jpg, or .jpeg.")

    print("Created:", OUTPUT_PATH)
