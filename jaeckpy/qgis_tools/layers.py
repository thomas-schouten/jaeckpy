"""
Layer and feature helpers for QGIS: find/create layers, copy features, map-sheet rectangles, visibility.

These functions run inside QGIS (Python console or a script run from QGIS).
"""

# Standard libraries
import re

# QGIS libraries (only available inside QGIS / its Python environment)
from qgis.core import (
    QgsProject,
    QgsLayoutItemPage,
    QgsVectorLayer,
    QgsFeature,
    QgsField,
)
from qgis.PyQt.QtCore import QVariant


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


def get_rectangles(layer_name):
    # Get the layer
    layers = QgsProject.instance().mapLayersByName(layer_name)
    if not layers:
        raise ValueError(f"Layer {layer_name} not found")
    layer = layers[0]

    # Get all values of the 'Name' field
    rectangle_names = [f["Name"] for f in layer.getFeatures()]

    return rectangle_names


def set_visible_layers(visible_layers):
    project = QgsProject.instance()
    root = project.layerTreeRoot()

    for lyr in project.mapLayers().values():
        node = root.findLayer(lyr.id())
        if not node:
            continue

        node.setItemVisibilityChecked(lyr.name() in visible_layers)


def make_safe_filename(name):
    # Replace anything that's not a letter, number, dash or underscore
    return re.sub(r'[<>:"/\\|?*]', '_', name)
