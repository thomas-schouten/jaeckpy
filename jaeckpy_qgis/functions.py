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
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtGui import QFont, QColor
from qgis.utils import iface
from qgis.PyQt.QtPrintSupport import QPrinter

# Import libraries
from qgis.core import (
    QgsProject, 
)
from qgis.PyQt.QtCore import QVariant
import processing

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
    north_arrow_path=QgsApplication.svgPaths()[0] + "/arrows/NorthArrow_04.svg", 
    margin_mm=5):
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
    legend.setText(
        f"Gefahrenkarte Greifensee\n"
        f"Kartierungsgrundlage {rect_name}\n"
        "Situation 1:10'000"
    )
    legend.setFont(QFont("Arial", 12))
    legend.attemptMove(QgsLayoutPoint(margin_mm + 12, margin_mm + 2.5))
    legend.attemptResize(QgsLayoutSize(50, 20))
    layout.addItem(legend)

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


def export_layout_to_pdf(rect_name, layout, output_path):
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
    output_file = os.path.join(output_path, f"{rect_name_safe}.pdf")

    # Delete existing file if it exists
    if os.path.exists(output_file):
        os.remove(output_file)
        print(f"⚠️ Existing file '{output_file}' deleted")

    # Export PDF
    exporter = QgsLayoutExporter(layout)
    result = exporter.exportToPdf(output_file, QgsLayoutExporter.PdfExportSettings())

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
    orientation="adjust",
    scale=1e4,
    layout_name="Temp",
    north_arrow_path=QgsApplication.svgPaths()[0] + "/arrows/NorthArrow_04.svg", 
    rectangle_name_field="Name",
    layer_name="Kartenblaetter",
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
        export_layout_to_pdf(rectangle_name, layout, output_path)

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
        DEBUG=False
    ):
    """
    Extracts features from the source layer where:
      - KATEGORIE_COL is 'pRu' or 'sRu'
      - COLOUR_COL is 'yellow' or 'brown'
    Merges adjacent/overlapping polygons per colour group,
    then writes the result to the target layer (only the COLOUR_COL field is kept).
    """
    print("hello")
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
        if feature[KATEGORIE_COL] not in ["pRu", "sRu"]:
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

    # --- Clip dissolved polygons to Syn_Perimeter ---
    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    
    clip_result = processing.run("native:clip", {
        "INPUT": dissolved_layer,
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


def set_visible_layers(visible_layers):
    project = QgsProject.instance()
    root = project.layerTreeRoot()

    for lyr in project.mapLayers().values():
        node = root.findLayer(lyr.id())
        if not node:
            continue

        node.setItemVisibilityChecked(lyr.name() in visible_layers)


def set_style(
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
        marker_int = marker_size * 2
    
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