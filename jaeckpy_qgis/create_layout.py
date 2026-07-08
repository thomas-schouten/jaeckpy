from qgis.core import (
    QgsProject,
    QgsPrintLayout,
    QgsLayoutItemMap,
    QgsLayoutItemPicture,
    QgsLayoutItemLabel,
    QgsLayoutItemScaleBar,
    QgsLayoutItemPage,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsApplication
)
from qgis.PyQt.QtGui import QFont, QColor
from qgis.core import QgsLayoutItemMapGrid, QgsPointXY


# ============================================================
# USER SETTINGS
# ============================================================

layout_name_landscape = "A3_Quer_ThS"
layout_name_portrait = "A3_Hoch_ThS"

rectangle_layer_name = "Karteblaetter"
rectangle_name_field = "Name"
rectangle_name = "Hinwil Ost"

scale = 10000

# QGIS built-in north arrow
north_arrow_path = QgsApplication.svgPaths()[0] + "/arrows/NorthArrow_04.svg"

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
    
#    # --- Manually add safe labels ---
#    interval_x = 1
#    interval_y = 1
#    extent = map_item.extent()
#
#    # Generate tick positions
#    x_ticks = [extent.xMinimum() + i * interval_x for i in range(int((extent.width()) // interval_x) + 1)]
#    y_ticks = [extent.yMinimum() + i * interval_y for i in range(int((extent.height()) // interval_y) + 1)]
#
#    font = QFont("Arial", 8)
#
#    # Map frame in mm
#    frame_rect = map_item.rectWithFrame()
#
#    def map_to_layout_coords(map_x, map_y):
#        """Convert map coordinates to layout millimeters."""
#        # Step 1: Map → item coordinates
#        item_coords = map_item.mapToItemCoords(QgsPointXY(map_x, map_y))
#        # Step 2: Item → layout coordinates
#        layout_x = map_item.pos().x() + item_coords.x()
#        layout_y = map_item.pos().y() + item_coords.y()
#        return layout_x, layout_y
#
#    def add_label(text, layout_x, layout_y):
#        """Add a label if it fits inside the map frame."""
#        if frame_rect.contains(layout_x, layout_y):
#            label = QgsLayoutItemLabel(layout)
#            label.setText(text)
#            label.setFont(font)
#            label.adjustSizeToText()
#            label.attemptMove(QgsLayoutPoint(layout_x, layout_y, QgsUnitTypes.LayoutMillimeters))
#            layout.addLayoutItem(label)
#
#    # Example: bottom ticks
#    for x in x_ticks:
#        lx, ly = map_to_layout_coords(x, extent.yMinimum())
#        if frame_rect.contains(lx, ly):
#            add_label(f"{x:.2f}", lx, frame_rect.bottom() - 4)
#
#    print("✅ Map with frame and safe tick labels created (QGIS 3.28).")

    # frame + ticks
    grid.setFrameStyle(QgsLayoutItemMapGrid.InteriorTicks)
    grid.setFrameWidth(tick_length)
    
    # --- Custom label filter: hide labels that would be outside or overlapping ---
#    def safe_label(value, side):
#        """
#        Return label text or '' if it would be outside the map frame.
#        This is a simplified check — in production, you'd measure text width/height.
#        """
#        # Map frame in mm
#        frame_rect = map_item.rectWithFrame()
#        # Approximate label size in mm
#        label_len_mm = len(str(value)) * 2.5  # rough estimate
#        if side in (QgsLayoutItemMapGrid.Top, QgsLayoutItemMapGrid.Bottom):
#            if label_len_mm > frame_rect.width():
#                return ""  # too long for map width
#        else:
#            if label_len_mm > frame_rect.height():
#                return ""  # too long for map height
#        return str(value)
#
#    # Apply custom annotation format
#    grid.setAnnotationFormatFunction(safe_label)
    
    map_item.update()

    return grid

# ============================================================
# CREATE LAYOUT
# ============================================================

def create_layout(rectangle_name, rectangle_type, orientation, rect_geom, scale, north_arrow_path, margin_mm=5):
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
        f"{rectangle_type} {rectangle_name}\n"
        "Situation 1:10'000"
    )
    legend.setFont(QFont("Arial", 12))
    legend.attemptMove(QgsLayoutPoint(margin_mm + 12, margin_mm + 2.5))
    legend.attemptResize(QgsLayoutSize(50, 20))
    layout.addItem(legend)

    # ---------------------------------------------------
    # SCALE BAR with white box behind it
    # ---------------------------------------------------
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
    print(f"✅ Layout '{rectangle_name}' created")
    return layout


# ============================================================
# RUN
# ============================================================

rect_geom = get_rectangle_geometry(
    rectangle_layer_name,
    rectangle_name_field,
    rectangle_name
)

create_layout(
    layout_name_landscape,
    
    QgsLayoutItemPage.Orientation.Landscape,
    rect_geom,
    scale,
    north_arrow_path,
    margin_mm=5
)

create_layout(
    layout_name_portrait,
    QgsLayoutItemPage.Orientation.Portrait,
    rect_geom,
    scale,
    north_arrow_path,
    margin_mm=5
)
