from qgis.core import QgsProject, QgsLayoutItemMap, QgsRectangle
from qgis.core import QgsLayoutPoint, QgsLayoutSize

def layout_on_rectangle(layout_name, layer_name, rect_name, rectangle_name_field, margin_mm=5):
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

    # --- Open layout in designer ---
    iface.openLayoutDesigner(layout)

    print(f"✅ Layout '{layout_name}' updated to rectangle '{rect_name}'")
    
# ============================================================
# Example usage
# ============================================================

layout_name = "A3_Quer_ThS"
layer_name = "Kartenblaetter"
rectangle_name_field = "Name"
rect_name = "Hinwil Südost"

layout_on_rectangle(
    layout_name,
    layer_name,
    rect_name,
    rectangle_name_field,
    margin_mm=5
)
