"""
Print layouts in QGIS: map sheets from rectangles, coordinate ticks, PDF export, printing, screenshots.

These functions run inside QGIS (Python console or a script run from QGIS).
"""

# Standard libraries
import os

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
    map_item,
    interval_x=1000,
    interval_y=1000,
    tick_length=3,
):
    """
    Add coordinate tick marks (frame ticks pointing inward) to a layout map.
    No grid lines are drawn — only border ticks and coordinates.

    Parameters
    ----------
    map_item : QgsLayoutItemMap
        Layout map item.
    interval_x : float, optional
        Tick spacing in map units (default = 1000).
    interval_y : float, optional
        Tick spacing in map units (default = 1000).
    tick_length : float, optional
        Length of tick marks in mm (default = 3).

    Returns
    -------
    QgsLayoutItemMapGrid
        Created grid object.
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
    name, 
    orientation, 
    rect_geom,
    rect_name, 
    scale, 
    title = "Karte",
    north_arrow_path=QgsApplication.svgPaths()[0] + "/arrows/NorthArrow_04.svg", 
    margin_mm=5
):
    """
    Create a new print layout with a map, legend area, north arrow and scale bar.

    If a layout with the same name exists, it is replaced.

    Parameters
    ----------
    name : str
        Name of the layout.
    orientation : QgsLayoutItemPage.Orientation
        Page orientation (Portrait or Landscape).
    rect_geom : QgsGeometry
        Geometry used to set the map extent.
    scale : float
        Target map scale.
    north_arrow_path : str
        File path to the north arrow image.
    margin_mm : float, optional
        Page margin in millimeters (default = 5).

    Returns
    -------
    QgsPrintLayout
        The created layout.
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


def layout_on_rectangle(layout_name, layer_name, rect_name, rectangle_name_field, margin_mm=5):
    """
    Resize and position an existing layout's map frame to match a rectangle feature.

    The map frame is resized to maintain the rectangle's aspect ratio and
    positioned within the page margins.

    Parameters
    ----------
    layout_name : str
        Name of the existing layout.
    layer_name : str
        Name of the layer containing rectangles.
    rect_name : str
        Attribute value identifying the rectangle.
    rectangle_name_field : str
        Field used to identify the rectangle.
    margin_mm : float, optional
        Page margin in millimeters (default = 5).

    Raises
    ------
    ValueError
        If layout, map item, layer, or feature is not found.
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


def export_layout_to_pdf(rect_name, type, layout, output_path, dpi=300):
    """
    Export a QgsPrintLayout to a PDF file, replacing any existing file with the same name.
    
    Parameters
    ----------
    rect_name : str
        Name of the rectangle (used to name the PDF).
    layout : QgsPrintLayout
        The layout to export.
    output_path : str
        Folder where the PDF will be saved.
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


def print_map_from_layout(layout, printer_name, paper_size=QPrinter.A3, orientation=QPrinter.Portrait):
    """
    Print a QgsPrintLayout to a specified printer.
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
    rectangle_name,
    type="",
    orientation="adjust",
    scale=1e4,
    layout_name="Temp",
    north_arrow_path=QgsApplication.svgPaths()[0] + "/arrows/NorthArrow_04.svg", 
    rectangle_name_field="Name",
    layer_name="Kartenblaetter",
    title="Karte",
    dpi=200,
    margin_mm=5,
    open_map=True,
    save_map=False,
    output_path=os.getcwd(),
    print_map=False,
    printer_name=r"\\SVRZUDC01\Xerox 8045 farbig (ZU 2. OG)"
):
    """
    High-level helper to create a layout and place a rectangle extent on it.

    This function:
    1. Retrieves rectangle geometry
    2. Creates a layout
    3. Fits the layout map frame to the rectangle

    Parameters
    ----------
    rectangle_name : str
        Name of the rectangle feature.
    layout_name : str
        Name of the layout to create.
    orientation : str
        "portrait" or "landscape".
    scale : float
        Map scale.
    north_arrow_path : str
        Path to north arrow image.
    rectangle_name_field : str, optional
        Field containing rectangle names.
    layer_name : str, optional
        Layer containing rectangles.
    margin_mm : float, optional
        Page margin.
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
        print_map_from_layout(layout_name, printer_name)


def print_screen(
        center_x,
        center_y,
        scale,
        page_width,
        page_height,
        OUTPUT_PATH,
        visible_layers=None,
        dpi=300,
    ):

    # -----------------------------
    # Set visible layers
    # -----------------------------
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

    exporter.dpi = dpi  # Set the DPI for the export
    if OUTPUT_PATH.lower().endswith(".pdf"):
        exporter.exportToPdf(
            OUTPUT_PATH,
            QgsLayoutExporter.PdfExportSettings()
        )
    elif OUTPUT_PATH.lower().endswith(".png") or OUTPUT_PATH.lower().endswith(".jpg") or OUTPUT_PATH.lower().endswith(".jpeg"):
        exporter.exportToImage(
            OUTPUT_PATH,
            QgsLayoutExporter.ImageExportSettings()
        )
    else:
        raise ValueError("Unsupported output format. Please use .pdf, .png, .jpg, or .jpeg.")

    print("Created:", OUTPUT_PATH)
