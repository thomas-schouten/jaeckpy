from qgis.core import (
    QgsProject,
    QgsVectorLayer,
    QgsField,
    QgsFeature,
    QgsGeometry,
    QgsRectangle,
)
from PyQt5.QtCore import QVariant

# --- PARAMETERS ---
layer_name = "Kartenblaetter"
crs_epsg = "EPSG:2056"  # Swiss coordinate system
scale = 10000           # 1:10,000
paper_width_m = 0.42    # A3 width in meters
paper_height_m = 0.297  # A3 height in meters
origin_x = 2694638      # Lower-left X coordinate
origin_y = 1237844      # Lower-left Y coordinate
margin_mm = 5              # A3 margin width in mm

# --- 1. Calculate real-world dimensions ---
margin_m = margin_mm / 1000  # 0.005 m

usable_width_m = paper_width_m - 2 * margin_m
usable_height_m = paper_height_m - 2 * margin_m

real_width = usable_width_m * scale
real_height = usable_height_m * scale

# Rectangle coordinates
x_min = origin_x
y_min = origin_y
x_max = x_min + real_width
y_max = y_min + real_height

# --- 2. Create a new polygon layer ---
vl = QgsVectorLayer(f"Polygon?crs={crs_epsg}", layer_name, "memory")
pr = vl.dataProvider()

# Optional: add an ID field
pr.addAttributes([QgsField("Name", QVariant.String)])
vl.updateFields()

# --- 3. Create rectangle geometry ---
x_min = origin_x
y_min = origin_y
x_max = x_min + real_width
y_max = y_min + real_height

rect_geom = QgsGeometry.fromRect(QgsRectangle(x_min, y_min, x_max, y_max))

# --- 4. Create feature and add to layer ---
feat = QgsFeature()
feat.setGeometry(rect_geom)
feat.setAttributes([1])  # ID = 1
pr.addFeature(feat)
vl.updateExtents()

# --- 5. Add the new layer to the project ---
QgsProject.instance().addMapLayer(vl)

print(f"Layer '{layer_name}' created with a {real_width} x {real_height} m rectangle at 1:{scale}")
