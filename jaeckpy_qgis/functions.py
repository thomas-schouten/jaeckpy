import os
import re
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
    QgsVectorLayer, 
    QgsVectorFileWriter,
    QgsCoordinateTransformContext, 
    QgsWkbTypes,
    QgsFeature, 
    QgsFields, 
    QgsField, 
    QgsProcessing,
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
    QgsRectangle,
    edit
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtGui import QFont, QFontMetrics, QColor
from qgis.utils import iface
from qgis.PyQt.QtPrintSupport import QPrinter

# Import libraries
from qgis.core import (
    QgsProject, 
)
from qgis.PyQt.QtCore import QVariant
import processing
from datetime import date

# ============================================================
# HELPER FUNCTIONS
# ============================================================

def compute_diagonalfeld(ik30, ik100, ik300, kategorie):
    DIAGONALFELD_KATEGORIES = ["Hm", "St", "Rs"]

    if kategorie in DIAGONALFELD_KATEGORIES:
        if ik30 == 2 or ik100 == 1 or ik300 == 2:
            return "oberes Diagonalfeld"
    return None


def get_target_layer(group, layer_name, fields=None, geometry_type="Polygon", crs=None):
    """
    Finds a layer named layer_name inside group (recursively). If it doesn't
    exist, creates a new memory layer with the given fields and adds it to
    the top of the group.
    """
    for tree_layer in group.findLayers():
        if tree_layer.name() == layer_name:
            return tree_layer.layer()

    # Not found — create it
    if crs is None:
        crs = QgsProject.instance().crs()

    layer = QgsVectorLayer(f"{geometry_type}?crs={crs.authid()}", layer_name, "memory")

    if fields is None:
        fields = [
            QgsField("pq_id", QVariant.String),
            QgsField("change_date", QVariant.String),
        ]

    layer.dataProvider().addAttributes(fields)
    layer.updateFields()

    QgsProject.instance().addMapLayer(layer, False)  # False = don't add to legend root directly
    group.insertLayer(0, layer)

    print(f"  Layer '{layer_name}' not found — created new layer with fields: {[f.name() for f in fields]}")
    return layer


def read_int(feature, col):
    val = feature[col]
    try:
        v = int(val)
        return v if v in [1, 2, 3] else None
    except (TypeError, ValueError):
        return None

# ============================================================
# GET RECTANGLE GEOMETRY FROM LAYER
# ============================================================

def get_rectangle_geometry(layer_name, field_name, value):
    project = QgsProject.instance()
    layers = project.mapLayersByName(layer_name)
    if not layers:
        raise ValueError(f"Layer '{layer_name}' not found")
    layer = layers[0]
    for f in layer.getFeatures():
        if f[field_name] == value:
            return f.geometry()
    raise ValueError(f"Feature '{value}' not found in layer '{layer_name}'")


def rectangle_orientation(layer_name, field_name, value):
    """Return 'NS' if longer north-south, 'EW' if longer east-west"""
    
    # Get layer
    layers = QgsProject.instance().mapLayersByName(layer_name)
    if not layers:
        raise ValueError(f"Layer '{layer_name}' not found")
    layer = layers[0]
    
    # Find feature
    feature = next((f for f in layer.getFeatures() if f[field_name] == value), None)
    if not feature:
        raise ValueError(f"Feature '{value}' not found")
    
    # Bounding box
    bbox = feature.geometry().boundingBox()
    
    if bbox.height() > bbox.width():
        return QgsLayoutItemPage.Orientation.Portrait
    else:
        return QgsLayoutItemPage.Orientation.Landscape


def build_clean_feature(source_feature, target_fields, extra_attrs=None):
    """
    Creates a clean QgsFeature with:
    - geometry only from source
    - attributes ONLY defined in target_fields
    - optional extra attributes via dict
    """

    new_feat = QgsFeature(target_fields)
    new_feat.setGeometry(source_feature.geometry())

    extra_attrs = extra_attrs or {}

    attrs = []
    field_names = [f.name() for f in target_fields]

    for field in target_fields:
        name = field.name()

        if name in extra_attrs:
            attrs.append(extra_attrs[name])

        elif name in source_feature.fields().names():
            attrs.append(source_feature[name])

        else:
            attrs.append(None)

    new_feat.setAttributes(attrs)
    return new_feat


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

# ============================================================
# CREATE LAYOUT
# ============================================================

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


def make_safe_filename(name):
    # Replace anything that's not a letter, number, dash or underscore
    return re.sub(r'[<>:"/\\|?*]', '_', name)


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


def get_rectangles(layer_name):
    # Get the layer
    layers = QgsProject.instance().mapLayersByName(layer_name)
    if not layers:
        raise ValueError(f"Layer {layer_name} not found")
    layer = layers[0]

    # Get all values of the 'Name' field
    rectangle_names = [f["Name"] for f in layer.getFeatures()]

    return rectangle_names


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


def generate_kdp_points_polylines(
        SOURCE_LAYER_NAME,
        TARGET_LAYER_NAME,
        TARGET_LAYER_GROUP=None,
        DEBUG=False
    ):
    """
    Copies all features from the source layer, excludes any outside
    Syn_Perimeter, and writes them to the target layer.
    """

    # --- Get source layer ---
    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    # --- Get target layer ---
    if TARGET_LAYER_GROUP:
        root = QgsProject.instance().layerTreeRoot()
        group = root.findGroup(TARGET_LAYER_GROUP)
        if not group:
            raise Exception(f"Group '{TARGET_LAYER_GROUP}' not found.")

        target_layer = None
        for node in group.findLayers():
            if node.layer().name() == TARGET_LAYER_NAME:
                target_layer = node.layer()
                break

        if target_layer is None:
            raise Exception(f"Layer '{TARGET_LAYER_NAME}' not found in group '{TARGET_LAYER_GROUP}'.")
    else:
        layers = QgsProject.instance().mapLayersByName(TARGET_LAYER_NAME)
        if not layers:
            raise Exception(f"Target layer '{TARGET_LAYER_NAME}' not found.")
        target_layer = layers[0]

    # --- Get Syn_Perimeter layer ---
    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    perimeter_layer = perimeter_layers[0]

    # --- Build perimeter geometry (union of all perimeter features) ---
    perimeter_geom = QgsGeometry()
    for feature in perimeter_layer.getFeatures():
        if perimeter_geom.isEmpty():
            perimeter_geom = feature.geometry()
        else:
            perimeter_geom = perimeter_geom.combine(feature.geometry())

    # --- Filter and copy features ---
    final_features = []
    for feature in source_layer.getFeatures():
        if not feature.geometry().intersects(perimeter_geom):
            continue

        clean = build_clean_feature(
            feature,
            target_layer.fields(),
        )
        final_features.append(clean)

    if DEBUG:
        print(f"Source features:            {source_layer.featureCount()}")
        print(f"Features inside perimeter:  {len(final_features)}")

    # --- Clear and repopulate target layer ---
    target_layer.startEditing()
    target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
    target_layer.addFeatures(final_features)
    target_layer.updateExtents()
    target_layer.commitChanges()

    print(f"Done — '{TARGET_LAYER_NAME}' updated with {len(final_features)} feature(s).")


def generate_kdp_polygons(
        SOURCE_LAYER_NAME,
        TARGET_LAYER_NAME,
        KATEGORIE_COL,
        COLOUR_COL,
        TARGET_LAYER_GROUP=None,
        SMOOTH=True,
        SMOOTH_ITERATIONS=1,
        SMOOTH_OFFSET=0.2,
        SMOOTH_MAX_ANGLE=180,
        DEBUG=False
    ):
    """
    Extracts features from the source layer where:
      - KATEGORIE_COL is 'pRu' or 'sRu'
      - COLOUR_COL is 'yellow' or 'brown'
    Merges adjacent/overlapping polygons per colour group,
    then writes the result to the target layer (only the COLOUR_COL field is kept).
    """
    # --- Get source layer ---
    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    # ── DEBUG ──────────────────────────────────────────────────────────────
    if DEBUG is True:
        field_names = [f.name() for f in source_layer.fields()]
        print("Fields in source layer:", field_names)
        print(f"KATEGORIE_COL {repr(KATEGORIE_COL)} present: {KATEGORIE_COL in field_names}")
        print(f"COLOUR_COL    {repr(COLOUR_COL)}     present: {COLOUR_COL in field_names}")

        # Sample the first 5 features to see what values come back
        for i, feat in enumerate(source_layer.getFeatures()):
            kat = feat[KATEGORIE_COL]
            col = feat[COLOUR_COL]
            print(f"  feature {i}: Kategorie={repr(kat)}  KdP colour={repr(col)}")
            if i >= 4:
                break

        # Count how many would pass each filter
        n_kat   = sum(1 for f in source_layer.getFeatures() if f[KATEGORIE_COL] in ["pRu", "sRu"])
        n_col   = sum(1 for f in source_layer.getFeatures() if f[COLOUR_COL]    in ["yellow", "brown"])
        n_both  = sum(1 for f in source_layer.getFeatures()
                    if f[KATEGORIE_COL] in ["pRu", "sRu"] and f[COLOUR_COL] in ["yellow", "brown"])
        print(f"Pass Kategorie filter: {n_kat}")
        print(f"Pass colour filter:    {n_col}")
        print(f"Pass both filters:     {n_both}")
        raise Exception("DEBUG STOP")
    
    # ── END DEBUG ──────────────────────────────────────────────────────────

    # --- Get target layer ---
    if TARGET_LAYER_GROUP:
        root = QgsProject.instance().layerTreeRoot()
        group = root.findGroup(TARGET_LAYER_GROUP)
        if not group:
            raise Exception(f"Group '{TARGET_LAYER_GROUP}' not found.")

        target_layer = None
        for node in group.findLayers():
            if node.layer().name() == TARGET_LAYER_NAME:
                target_layer = node.layer()
                break

        if target_layer is None:
            raise Exception(f"Layer '{TARGET_LAYER_NAME}' not found in group '{TARGET_LAYER_GROUP}'.")
        
    else:
        layers = QgsProject.instance().mapLayersByName(TARGET_LAYER_NAME)
        if not layers:
            raise Exception(f"Target layer '{TARGET_LAYER_NAME}' not found.")
        target_layer = layers[0]

   # --- Build temporary layer from filtered source features ---
    crs_wkt = source_layer.crs().toWkt()
    temp_layer = QgsVectorLayer(f"Polygon?crs={crs_wkt}", "temp_filtered", "memory")
    temp_provider = temp_layer.dataProvider()
    temp_provider.addAttributes(source_layer.fields())
    temp_layer.updateFields()
    temp_fields = temp_layer.fields()

    features_to_add = []
    for feature in source_layer.getFeatures():
        if feature[KATEGORIE_COL] not in ["Rp", "Rs"]:
            continue
        if feature[COLOUR_COL] not in ["yellow", "brown"]:
            continue

        new_feature = build_clean_feature(
            feature,
            temp_fields,
            extra_attrs={COLOUR_COL: feature[COLOUR_COL]}
        )
        features_to_add.append(new_feature)

    if not features_to_add:
        print("No matching features found.")
        return

    temp_provider.addFeatures(features_to_add)
    temp_layer.updateExtents()
    print(f"Features added to temp_layer: {temp_layer.featureCount()}")

    # --- Dissolve per colour, then split multiparts back into single polygons ---
    merged_layers = []
    for colour in ["yellow", "brown"]:
        extract_result = processing.run("native:extractbyexpression", {
            "INPUT": temp_layer,
            "EXPRESSION": f'"{COLOUR_COL}" = \'{colour}\'',
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        extracted = extract_result["OUTPUT"]

        if extracted.featureCount() == 0:
            continue

        # Merge adjacent/overlapping polygons of the same colour
        dissolve_result = processing.run("native:dissolve", {
            "INPUT": extracted,
            "FIELD": [COLOUR_COL],
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })

        # Split multipart polygons back into individual features,
        # so spatially separate clusters remain as separate polygons
        singlepart_result = processing.run("native:multiparttosingleparts", {
            "INPUT": dissolve_result["OUTPUT"],
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        merged_layers.append(singlepart_result["OUTPUT"])

    if not merged_layers:
        print("No matching features found after dissolve.")
        return

    # --- Merge both colour results into one layer ---
    if len(merged_layers) == 1:
        dissolved_layer = merged_layers[0]
    else:
        merge_result = processing.run("native:mergevectorlayers", {
            "LAYERS": merged_layers,
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        dissolved_layer = merge_result["OUTPUT"]

    # --- Smooth polygons (Optional) ---
    if SMOOTH:
        smooth_result = processing.run("native:smoothgeometry", {
            "INPUT": dissolved_layer,
            "ITERATIONS": SMOOTH_ITERATIONS,
            "OFFSET": SMOOTH_OFFSET,
            "MAX_ANGLE": SMOOTH_MAX_ANGLE,
            "OUTPUT": "memory:",
        })
        smoothed_layer = smooth_result["OUTPUT"]
    else:
        smoothed_layer = dissolved_layer

    # --- Clip dissolved polygons to Syn_Perimeter ---
    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    
    clip_result = processing.run("native:clip", {
        "INPUT": smoothed_layer,
        "OVERLAY": perimeter_layers[0],
        "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
    })
    dissolved_layer = clip_result["OUTPUT"]

    # --- Map features to target layer fields ---
    final_features = []
    for feature in dissolved_layer.getFeatures():
        clean = build_clean_feature(
            feature,
            target_layer.fields(),
            extra_attrs={COLOUR_COL: feature[COLOUR_COL]}
        )
        final_features.append(clean)

    # --- Clear and repopulate target layer ---
    target_layer.startEditing()
    target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
    target_layer.addFeatures(final_features)
    target_layer.updateExtents()
    target_layer.commitChanges()

    print(f"Done — '{TARGET_LAYER_NAME}' updated with {len(final_features)} polygon(s).")


def generate_ik_polygons(
        SOURCE_LAYER_NAME,
        KATEGORIE_COL,
        PROCESSES=None,
        TARGET_LAYER_GROUP=None,
        RECURRENCES=[30, 100, 300, 1000],
        PQ_ID_COL="pq_id",
        SMOOTH=True,
        SMOOTH_ITERATIONS=1,
        SMOOTH_OFFSET=0.2,
        SMOOTH_MAX_ANGLE=180,
        DEBUG=False
    ):
    today = date.today().isoformat()

    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    if TARGET_LAYER_GROUP:
        root  = QgsProject.instance().layerTreeRoot()
        group = root.findGroup(TARGET_LAYER_GROUP)
        if not group:
            raise Exception(f"Group '{TARGET_LAYER_GROUP}' not found in layer tree.")

    PROCESS_MAP = {
        "Hm":  {"p_typ": 13,   "recurrence": True},
        "St":  {"p_typ": 11,   "recurrence": True},
        "Rs":  {"p_typ": 12,   "recurrence": True},
        "Rp":  {"p_typ": None, "recurrence": False},
        "nnG": {"p_typ": None, "recurrence": False},
    }

    from collections import defaultdict
    # buckets[target_name][attr_key] = {"features": [...], "attrs": {...}}
    # attr_key is a tuple of the "variable" attrs (the ones that differ per feature,
    # e.g. int_30, pq_id) so geometries only ever get grouped with attrs that match exactly.
    buckets = defaultdict(lambda: defaultdict(lambda: {"features": [], "attrs": None}))

    skipped = 0

    for feature in source_layer.getFeatures():
        kategorie = feature[KATEGORIE_COL]
        if not kategorie or str(kategorie).strip() == 'NULL' or kategorie not in PROCESS_MAP:
            skipped += 1
            continue
        if PROCESSES is not None and kategorie not in PROCESSES:
            skipped += 1
            continue

        proc     = PROCESS_MAP[kategorie]
        p_typ    = proc["p_typ"]
        pq_id    = feature[PQ_ID_COL]
        geometry = feature.geometry()

        if proc["recurrence"]:
            ik30   = read_int(feature, "IK30")
            ik100  = read_int(feature, "IK100")
            ik300  = read_int(feature, "IK300")
            ik1000 = read_int(feature, "IK1000")
            ik_vals = {30: ik30, 100: ik100, 300: ik300, 1000: ik1000}

            for recurrence in RECURRENCES:
                ik_val = ik_vals[recurrence]
                if ik_val is None:
                    continue

                target_name = f"{kategorie}_ik{recurrence}"
                attrs = {
                    "pq_id":             pq_id,
                    "p_typ":             p_typ,
                    f"int_{recurrence}": ik_val,
                    "change_date":       today,
                }
                # Key on the actual intensity value (and pq_id, in case you want to
                # keep provenance separate too) — geometries only dissolve together
                # when every attribute matches exactly.
                attr_key = (ik_val,)

                b = buckets[target_name][attr_key]
                b["features"].append(geometry)
                b["attrs"] = attrs  # identical for every feature sharing this attr_key

        elif kategorie == "Rp":
            ik_val = read_int(feature, "IK pRu")
            if ik_val is None:
                skipped += 1
                continue
            target_name = f"{kategorie}_ik"
            attrs = {
                "pq_id":       pq_id,
                "int":         ik_val,
                "change_date": today,
            }
            attr_key = (ik_val,)
            b = buckets[target_name][attr_key]
            b["features"].append(geometry)
            b["attrs"] = attrs

        elif kategorie == "nnG":
            target_name = f"{kategorie}"
            attrs = {
                "pq_id":       pq_id,
                "change_date": today,
            }
            attr_key = ("nnG",)  # no varying attribute, everything dissolves together
            b = buckets[target_name][attr_key]
            b["features"].append(geometry)
            b["attrs"] = attrs

    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    perimeter_layer = perimeter_layers[0]

    copied = 0
    crs_wkt = source_layer.crs().toWkt()

    for target_name, attr_groups in buckets.items():
        target_layer = get_target_layer(group, target_name)
        if not target_layer:
            print(f"  Target layer '{target_name}' not found, skipping.")
            continue

        target_fields = [f.name() for f in target_layer.fields()]
        all_new_features = []

        # Process each attribute group separately: dissolve only geometries
        # that share the exact same attrs, so attrs never get misassigned.
        for attr_key, group_data in attr_groups.items():
            temp_layer = QgsVectorLayer(f"Polygon?crs={crs_wkt}", "tmp", "memory")
            temp_provider = temp_layer.dataProvider()
            temp_provider.addAttributes([QgsField("dissolve_dummy", QVariant.Int)])
            temp_layer.updateFields()

            temp_features = []
            for geom in group_data["features"]:
                f = QgsFeature(temp_layer.fields())
                f.setGeometry(geom.convertToType(QgsWkbTypes.PolygonGeometry, False))
                f["dissolve_dummy"] = 1
                temp_features.append(f)
            temp_provider.addFeatures(temp_features)
            temp_layer.updateExtents()

            fix_result = processing.run("native:fixgeometries", {
                "INPUT": temp_layer,
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })
            dissolve_result = processing.run("native:dissolve", {
                "INPUT": fix_result["OUTPUT"],
                "FIELD": [],
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })
            singlepart_result = processing.run("native:multiparttosingleparts", {
                "INPUT": dissolve_result["OUTPUT"],
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })

            if SMOOTH:
                smooth_result = processing.run("native:smoothgeometry", {
                    "INPUT": singlepart_result["OUTPUT"],
                    "ITERATIONS": SMOOTH_ITERATIONS,
                    "OFFSET": SMOOTH_OFFSET,
                    "MAX_ANGLE": SMOOTH_MAX_ANGLE,
                    "OUTPUT": "memory:",
                })
                smoothed_layer = smooth_result["OUTPUT"]
            else:
                smoothed_layer = singlepart_result["OUTPUT"]

            clip_result = processing.run("native:clip", {
                "INPUT": smoothed_layer,
                "OVERLAY": perimeter_layer,
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })
            clipped_layer = clip_result["OUTPUT"]

            # Attrs here are safe: every part in this attr_key group truly shares them.
            attrs = group_data["attrs"]
            for feat in clipped_layer.getFeatures():
                geom = feat.geometry()
                parts = geom.asGeometryCollection() if geom.isMultipart() else [geom]
                for part in parts:
                    new_feat = QgsFeature(target_layer.fields())
                    new_feat.setGeometry(part)
                    for col, val in attrs.items():
                        if col in target_fields:
                            new_feat[col] = val
                    all_new_features.append(new_feat)

        with edit(target_layer):
            target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
            target_layer.addFeatures(all_new_features)

        copied += len(all_new_features)
        print(f"  {target_name}: {len(all_new_features)} polygon(s) written")

    print(f"\nDone! {copied} features written, {skipped} skipped.")


def compute_matrix_number(kategorie, ik30=None, ik100=None, ik300=None, base_rp=None, kriterien=None):
    """
    Returns the final hazard matrix number for one source feature.
    Recurrence processes (Hm/St/Rs): worst case across IK30/IK100/IK300 (IK1000 ignored).
    Rp: base intensity (1/2/3) shifted by reactivation modifier (Kriterien code).
    """
    if kategorie == "Rp":
        if base_rp is None:
            return None
        # Kriterien: 0=keine, 1=D, 2=R, 3=DD, 4=RR, 5=T
        shift = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: -1}.get(kriterien, 0)
        return max(1, min(3, base_rp + shift))

    MATRIX = {
        (3, 30): 9, (3, 100): 8, (3, 300): 7,
        (2, 30): 6, (2, 100): 5, (2, 300): 4,
        (1, 30): 3, (1, 100): 2, (1, 300): 1,
    }
    candidates = []
    for ik_val, rec in [(ik30, 30), (ik100, 100), (ik300, 300)]:
        if ik_val is not None:
            candidates.append(MATRIX[(ik_val, rec)])
    return max(candidates) if candidates else None


def resolve_overlaps(features):
    """
    features: list of (QgsGeometry, matrix_number) for ONE process.
    Where two input polygons overlap, the higher matrix_number wins the overlap area;
    the lower one keeps only whatever isn't covered by a higher-numbered polygon.
    Returns a flat list of (geometry, matrix_number) with no overlaps remaining.
    """
    sorted_feats = sorted(features, key=lambda x: x[1], reverse=True)

    result = []
    covered = None  # union of all higher-priority geometries processed so far

    for geom, num in sorted_feats:
        remaining = geom.difference(covered) if covered is not None and not covered.isEmpty() else QgsGeometry(geom)
        if not remaining.isEmpty() and remaining.area() > 0:
            result.append((remaining, num))
        covered = geom if covered is None else covered.combine(geom)

    return result


def generate_gefahrenkarte(
        SOURCE_LAYER_NAME,
        KATEGORIE_COL,
        PROCESSES=None,
        TARGET_LAYER_GROUP="GK",
        PQ_ID_COL="pq_id",
        MATRIX_FIELD="matrix_nr",
        SMOOTH=True,
        SMOOTH_ITERATIONS=1,
        SMOOTH_OFFSET=0.2,
        SMOOTH_MAX_ANGLE=180,
        DEBUG=False
    ):
    today = date.today().isoformat()

    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    if DEBUG:
        print(f"=== DEBUG: Source layer '{SOURCE_LAYER_NAME}' ===")
        print(f"  Feature count: {source_layer.featureCount()}")
        print(f"  PROCESSES filter: {PROCESSES}")

    root = QgsProject.instance().layerTreeRoot()
    group = root.findGroup(TARGET_LAYER_GROUP)
    if not group:
        group = root.insertGroup(0, TARGET_LAYER_GROUP)
        print(f"  Group '{TARGET_LAYER_GROUP}' not found — created new group.")

    RECURRENCE_KATS = {"Hm", "St", "Rs"}

    from collections import defaultdict
    buckets = defaultdict(list)  # kategorie -> list of (geometry, matrix_number)

    skipped_null_kat = 0
    skipped_not_in_processes = 0
    skipped_nng = 0
    skipped_no_matrix_num = 0
    read_count = 0

    for feature in source_layer.getFeatures():
        kategorie = feature[KATEGORIE_COL]
        if not kategorie or str(kategorie).strip() == "NULL":
            skipped_null_kat += 1
            continue
        if PROCESSES is not None and kategorie not in PROCESSES:
            skipped_not_in_processes += 1
            continue
        if kategorie == "nnG":
            skipped_nng += 1
            continue

        geometry = feature.geometry()
        if not geometry.isGeosValid():
            geometry = geometry.makeValid()

        if kategorie in RECURRENCE_KATS:
            ik30  = read_int(feature, "IK30")
            ik100 = read_int(feature, "IK100")
            ik300 = read_int(feature, "IK300")
            num = compute_matrix_number(kategorie, ik30=ik30, ik100=ik100, ik300=ik300)
            if DEBUG and read_count < 10:
                print(f"  [{kategorie}] fid={feature.id()} ik30={ik30} ik100={ik100} ik300={ik300} -> num={num}")
        elif kategorie == "Rp":
            base_rp = read_int(feature, "IK pRu")
            try:
                kriterien = int(feature["Kriterien"])
            except (TypeError, ValueError):
                kriterien = 0
            num = compute_matrix_number(kategorie, base_rp=base_rp, kriterien=kriterien)
            if DEBUG and read_count < 10:
                print(f"  [{kategorie}] fid={feature.id()} base_rp={base_rp} kriterien={kriterien} -> num={num}")
        else:
            continue

        read_count += 1

        if num is None:
            skipped_no_matrix_num += 1
            continue

        buckets[kategorie].append((geometry, num))

    if DEBUG:
        print("=== DEBUG: Skip counts ===")
        print(f"  Null/empty Kategorie:     {skipped_null_kat}")
        print(f"  Not in PROCESSES filter:  {skipped_not_in_processes}")
        print(f"  nnG (excluded always):    {skipped_nng}")
        print(f"  num=None (matrix lookup): {skipped_no_matrix_num}")
        print("=== DEBUG: Buckets before overlap resolution ===")
        for kategorie, feats in buckets.items():
            nums = [n for _, n in feats]
            print(f"  {kategorie}: {len(feats)} features, matrix numbers present: {sorted(set(nums))}")
        if not buckets:
            print("  !!! buckets is EMPTY — nothing will be written. Check filters above. !!!")

    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    perimeter_layer = perimeter_layers[0]

    crs_wkt = source_layer.crs().toWkt()
    written = 0

    for kategorie, feats in buckets.items():
        resolved = resolve_overlaps(feats)

        if DEBUG:
            print(f"=== DEBUG: '{kategorie}' after resolve_overlaps ===")
            print(f"  Input features: {len(feats)} -> Resolved pieces: {len(resolved)}")
            empty_count = sum(1 for g, n in resolved if g.isEmpty())
            print(f"  Empty geometries among resolved: {empty_count}")

        target_name = f"{kategorie}_gk"
        fields = [
            QgsField("pq_id", QVariant.String),
            QgsField(MATRIX_FIELD, QVariant.Int),
            QgsField("change_date", QVariant.String),
        ]
        target_layer = get_target_layer(group, target_name, fields=fields)
        if not target_layer:
            print(f"  Target layer '{target_name}' could not be created, skipping.")
            continue

        if DEBUG:
            print(f"  Target layer '{target_name}' fields: {[f.name() for f in target_layer.fields()]}")

        target_fields = [f.name() for f in target_layer.fields()]
        new_features = []

        temp_layer = QgsVectorLayer(f"Polygon?crs={crs_wkt}", "tmp", "memory")
        temp_provider = temp_layer.dataProvider()
        temp_provider.addAttributes([QgsField(MATRIX_FIELD, QVariant.Int)])
        temp_layer.updateFields()

        temp_features = []
        for geom, num in resolved:
            f = QgsFeature(temp_layer.fields())
            f.setGeometry(geom.convertToType(QgsWkbTypes.PolygonGeometry, False))
            f[MATRIX_FIELD] = num
            temp_features.append(f)
        temp_provider.addFeatures(temp_features)
        temp_layer.updateExtents()

        if DEBUG:
            print(f"  temp_layer feature count after add: {temp_layer.featureCount()}")

        fix_result = processing.run("native:fixgeometries", {
            "INPUT": temp_layer, "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        dissolve_result = processing.run("native:dissolve", {
            "INPUT": fix_result["OUTPUT"], "FIELD": [MATRIX_FIELD],
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        singlepart_result = processing.run("native:multiparttosingleparts", {
            "INPUT": dissolve_result["OUTPUT"], "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })

        if DEBUG:
            print(f"  after fixgeometries: {fix_result['OUTPUT'].featureCount()} features")
            print(f"  after dissolve:      {dissolve_result['OUTPUT'].featureCount()} features")
            print(f"  after singleparts:   {singlepart_result['OUTPUT'].featureCount()} features")

        if SMOOTH:
            smooth_result = processing.run("native:smoothgeometry", {
                "INPUT": singlepart_result["OUTPUT"],
                "ITERATIONS": SMOOTH_ITERATIONS,
                "OFFSET": SMOOTH_OFFSET,
                "MAX_ANGLE": SMOOTH_MAX_ANGLE,
                "OUTPUT": "memory:",
            })
            smoothed_layer = smooth_result["OUTPUT"]
        else:
            smoothed_layer = singlepart_result["OUTPUT"]

        if DEBUG:
            print(f"  after smooth (SMOOTH={SMOOTH}): {smoothed_layer.featureCount()} features")

        clip_result = processing.run("native:clip", {
            "INPUT": smoothed_layer, "OVERLAY": perimeter_layer,
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        clipped_layer = clip_result["OUTPUT"]

        if DEBUG:
            print(f"  after clip to perimeter: {clipped_layer.featureCount()} features")
            if clipped_layer.featureCount() == 0:
                print(f"  !!! Clip produced 0 features — geometry may not overlap 'Syn_Perimeter'. !!!")

        for feat in clipped_layer.getFeatures():
            geom = feat.geometry()
            parts = geom.asGeometryCollection() if geom.isMultipart() else [geom]
            for part in parts:
                new_feat = QgsFeature(target_layer.fields())
                new_feat.setGeometry(part)
                if MATRIX_FIELD in target_fields:
                    new_feat[MATRIX_FIELD] = feat[MATRIX_FIELD]
                if "change_date" in target_fields:
                    new_feat["change_date"] = today
                new_features.append(new_feat)

        if DEBUG:
            print(f"  new_features built: {len(new_features)}")
            if new_features:
                sample = new_features[0]
                print(f"  sample feature attrs: {dict(zip(target_fields, sample.attributes()))}")

        with edit(target_layer):
            target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
            target_layer.addFeatures(new_features)

        written += len(new_features)
        print(f"  {target_name}: {len(new_features)} polygon(s) written")

    print(f"\nDone! {written} features written.")


def set_visible_layers(visible_layers):
    project = QgsProject.instance()
    root = project.layerTreeRoot()

    for lyr in project.mapLayers().values():
        node = root.findLayer(lyr.id())
        if not node:
            continue

        node.setItemVisibilityChecked(lyr.name() in visible_layers)


def set_kdp_style(
        layer,
        field_name = None,
        svg_folder = None,
        marker_size = 4.5,
        line_width = .25,
        marker_offset = None,
        marker_int = None,
        opacity = 0.5,
        DEBUG=False
    ):
    """
    Function zum Hochladen von Symbolen von .svg-Datei.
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


def set_ik_style(layer, field_name="int", opacity=0.5):
    """
    Colours polygons by intensity value (int):
      0 - transparent, no edge
      1 - yellow
      2 - blue  
      3 - red
    Never draws an edge/border, regardless of intensity.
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


def set_gk_style(layer, field_name="matrix_nr", kategorie=None, opacity=0.5):
    """
    Colours polygons by final hazard matrix number:
      Recurrence processes (Hm/St/Rs), 1-9 scale:
        1-3 = gelb (geringe Gefährdung)
        4-6 = blau (mittlere Gefährdung)
        7-9 = rot  (erhebliche Gefährdung)
      Rp, 1-3 scale:
        1 = gelb, 2 = blau, 3 = rot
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