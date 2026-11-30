"""
Ebenen und Objekte in QGIS: Ebenen suchen/erstellen, Objekte kopieren, Kartenblatt-Rechtecke, Sichtbarkeit.

Diese Funktionen laufen in QGIS (Python-Konsole oder ein aus QGIS gestartetes Skript).
"""

from __future__ import annotations

# Standard libraries
import re

# Standard libraries (typing)
from typing import Any, Dict, List, Optional, Sequence

# QGIS libraries (only available inside QGIS / its Python environment)
from qgis.core import (
    QgsProject,
    QgsLayoutItemPage,
    QgsVectorLayer,
    QgsFeature,
    QgsField,
    QgsLayerTreeGroup,
    QgsCoordinateReferenceSystem,
    QgsFields,
    QgsGeometry,
)
from qgis.PyQt.QtCore import QVariant


def get_target_layer(
        group: "QgsLayerTreeGroup",
        layer_name: str,
        fields: Optional[Sequence[QgsField]] = None,
        geometry_type: str = "Polygon",
        crs: Optional["QgsCoordinateReferenceSystem"] = None,
    ) -> QgsVectorLayer:
    """
    Sucht eine Ebene in einer Gruppe (auch in Untergruppen) oder erstellt sie als temporäre
    Ebene zuoberst in der Gruppe.

    :param group:           Gruppe im Ebenenbaum
    :type group:            qgis.core.QgsLayerTreeGroup
    :param layer_name:      Name der Ebene
    :type layer_name:       str
    :param fields:          Felder einer neuen Ebene (Standard: "pq_id" und "change_date")
    :type fields:           list of qgis.core.QgsField
    :param geometry_type:   Geometrietyp einer neuen Ebene: "Point", "LineString", "Polygon"
                            (Standard: "Polygon")
    :type geometry_type:    str
    :param crs:             Koordinatensystem einer neuen Ebene (Standard: das des Projekts)
    :type crs:              qgis.core.QgsCoordinateReferenceSystem

    :return:                bestehende oder neue Ebene
    :rtype:                 qgis.core.QgsVectorLayer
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


def read_int(
        feature: QgsFeature,
        col: str,
    ) -> Optional[int]:
    """
    Liest eine Intensität (1, 2 oder 3) aus einem Attribut.

    :param feature:     Objekt
    :type feature:      qgis.core.QgsFeature
    :param col:         Attribut, z.B. "IK30"
    :type col:          str

    :return:            1, 2 oder 3; None für alles andere (NULL, Text, andere Zahlen)
    :rtype:             int
    """
    val = feature[col]
    try:
        v = int(val)
        return v if v in [1, 2, 3] else None
    except (TypeError, ValueError):
        return None


def build_clean_feature(
        source_feature: QgsFeature,
        target_fields: QgsFields,
        extra_attrs: Optional[Dict[str, Any]] = None,
    ) -> QgsFeature:
    """
    Erstellt ein Objekt für eine Zielebene: Geometrie aus dem Quellobjekt, nur die Attribute
    der Zielebene (aus `extra_attrs`, sonst aus der Quelle, sonst NULL).

    :param source_feature:  Quellobjekt
    :type source_feature:   qgis.core.QgsFeature
    :param target_fields:   Felder der Zielebene
    :type target_fields:    qgis.core.QgsFields
    :param extra_attrs:     Attributwerte mit Vorrang (Standard: None)
    :type extra_attrs:      dict

    :return:                neues Objekt
    :rtype:                 qgis.core.QgsFeature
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


def get_rectangle_geometry(
        layer_name: str,
        field_name: str,
        value: Any,
    ) -> QgsGeometry:
    """
    Gibt die Geometrie des Objekts zurück, dessen Attribut `field_name` gleich `value` ist
    (z.B. ein Kartenblatt nach Name).

    :param layer_name:  Ebene
    :type layer_name:   str
    :param field_name:  Attribut
    :type field_name:   str
    :param value:       gesuchter Wert
    :type value:        Any

    :return:            Geometrie
    :rtype:             qgis.core.QgsGeometry

    :raises ValueError: wenn Ebene oder Objekt fehlt
    """
    project = QgsProject.instance()
    layers = project.mapLayersByName(layer_name)
    if not layers:
        raise ValueError(f"Layer '{layer_name}' not found")
    layer = layers[0]
    for f in layer.getFeatures():
        if f[field_name] == value:
            return f.geometry()
    raise ValueError(f"Feature '{value}' not found in layer '{layer_name}'")


def rectangle_orientation(
        layer_name: str,
        field_name: str,
        value: Any,
    ) -> "QgsLayoutItemPage.Orientation":
    """
    Wählt die Seitenausrichtung für ein Kartenblatt: Hochformat, wenn es nord-süd länger ist,
    sonst Querformat.

    :param layer_name:  Ebene mit den Kartenblättern
    :type layer_name:   str
    :param field_name:  Attribut mit dem Namen
    :type field_name:   str
    :param value:       Name des Kartenblatts
    :type value:        Any

    :return:            Ausrichtung
    :rtype:             qgis.core.QgsLayoutItemPage.Orientation

    :raises ValueError: wenn Ebene oder Objekt fehlt
    """
    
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


def get_rectangles(layer_name: str) -> List[Any]:
    """
    Gibt die Namen (Feld "Name") aller Kartenblätter einer Ebene zurück.

    :param layer_name:  Ebene mit den Kartenblättern
    :type layer_name:   str

    :return:            Namen
    :rtype:             list

    :raises ValueError: wenn die Ebene fehlt
    """
    layers = QgsProject.instance().mapLayersByName(layer_name)
    if not layers:
        raise ValueError(f"Layer {layer_name} not found")
    layer = layers[0]

    # Get all values of the 'Name' field
    rectangle_names = [f["Name"] for f in layer.getFeatures()]

    return rectangle_names


def set_visible_layers(visible_layers: Sequence[str]) -> None:
    """
    Schaltet genau die angegebenen Ebenen sichtbar, alle anderen unsichtbar.

    :param visible_layers:  Namen der sichtbaren Ebenen
    :type visible_layers:   list of str
    """
    project = QgsProject.instance()
    root = project.layerTreeRoot()

    for lyr in project.mapLayers().values():
        node = root.findLayer(lyr.id())
        if not node:
            continue

        node.setItemVisibilityChecked(lyr.name() in visible_layers)


def make_safe_filename(name: str) -> str:
    r"""
    Ersetzt in Dateinamen unzulässige Zeichen (<>:"/\|?*) durch "_".

    :param name:    Name
    :type name:     str

    :return:        zulässiger Dateiname
    :rtype:         str
    """
    return re.sub(r'[<>:"/\\|?*]', '_', name)
