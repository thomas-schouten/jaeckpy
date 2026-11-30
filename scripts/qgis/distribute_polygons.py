from qgis.core import (
    QgsProject, QgsField, QgsFeature, QgsGeometry, QgsVectorLayer, QgsWkbTypes, edit
)
from PyQt5.QtCore import QVariant
from datetime import date

# -- Config ------------------------------------------------
SOURCE_LAYER_NAME   = "Grundlage KpP_IK_Feldaufzeichungen"
TARGET_GROUP_NAME   = "Intensitätskarten_TEST"

KATEGORIE_COL       = "Kategorie"
PQ_ID_COL           = "pq_id"
RECURRENCES         = [30, 100, 300, 1000]

PROCESS_MAP = {
    "Hm":                          {"p_typ": 13,   "abbr": "Hm",                             "recurrence": True},
    "Steinschlag":                       {"p_typ": 11,   "abbr": "St",                             "recurrence": True},
    "Gefahrenquelle Steinschlag":                 {"p_typ": 11,   "abbr": "St",                             "recurrence": True},
    "sRu":              {"p_typ": 12,   "abbr": "Rs",                             "recurrence": True},
    "pRu":            {"p_typ": None, "abbr": "Rp",                             "recurrence": False},
    "nnG":  {"p_typ": None, "abbr": "nicht natürliche Gefahrenquellen", "recurrence": False},
}

DIAGONALFELD_KATEGORIES = ["Hangmure", "spontane Rutschungen", "Steinschlag"]

# -- Helper: compute diagonalfeld --------------------------
def compute_diagonalfeld(ik30, ik100, ik300, kategorie):
    if kategorie in DIAGONALFELD_KATEGORIES:
        if ik30 == 2 or ik100 == 1 or ik300 == 2:
            return "oberes Diagonalfeld"
    return None

# -- Helper: get or warn about target layer ----------------
def get_target_layer(group, layer_name):
    for tree_layer in group.findLayers():
        if tree_layer.name() == layer_name:
            return tree_layer.layer()
    print(f"  WARNING: Target layer '{layer_name}' not found in group '{TARGET_GROUP_NAME}'")
    return None

# -- Helper: safely read int field (None if null/empty) ----
def read_int(feature, col):
    val = feature[col]
    try:
        v = int(val)
        return v if v in [1, 2, 3] else None
    except (TypeError, ValueError):
        return None

# -- Main --------------------------------------------------
today = date.today().isoformat()

# Get source layer
source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
if not source_layers:
    raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
source_layer = source_layers[0]

# Get target group
root  = QgsProject.instance().layerTreeRoot()
group = root.findGroup(TARGET_GROUP_NAME)
if not group:
    raise Exception(f"Group '{TARGET_GROUP_NAME}' not found in layer tree.")

# -- Process each polygon -----------------------------------
copied  = 0
skipped = 0

for feature in source_layer.getFeatures():

    kategorie = feature[KATEGORIE_COL]
    # print(kategorie)
    if not kategorie or kategorie not in PROCESS_MAP:
        skipped += 1
        continue

    proc     = PROCESS_MAP[kategorie]
    abbr     = proc["abbr"]
    p_typ    = proc["p_typ"]
    pq_id    = feature[PQ_ID_COL]
    geometry = feature.geometry()

    # -- Recurrence-based processes -------------------------
    if proc["recurrence"]:

        ik30   = read_int(feature, "IK30")
        ik100  = read_int(feature, "IK100")
        ik300  = read_int(feature, "IK300")
        ik1000 = read_int(feature, "IK1000")
        ik_vals = {30: ik30, 100: ik100, 300: ik300, 1000: ik1000}

        diagonalfeld = compute_diagonalfeld(ik30, ik100, ik300, kategorie)

        for recurrence in RECURRENCES:
            ik_val = ik_vals[recurrence]
            if ik_val is None:
                continue

            target_name  = f"{abbr}_ik{recurrence}"
            target_layer = get_target_layer(group, target_name)
            if not target_layer:
                continue

            new_feature = QgsFeature(target_layer.fields())
            new_feature.setGeometry(geometry.convertToType(QgsWkbTypes.PolygonGeometry, False))

            target_fields = [f.name() for f in target_layer.fields()]
            attrs = {
                "pq_id":                 pq_id,
                "p_typ":                 p_typ,
                "diagonalfeld":          diagonalfeld,
                f"int_{recurrence}":     ik_val,
                "change_date":           today,
            }
            for col, val in attrs.items():
                if col in target_fields:
                    new_feature[col] = val
            
            # print(f"Trying to edit: {target_layer.name()}, editable: {target_layer.isEditable()}, valid: {target_layer.isValid()}")
            with edit(target_layer):
                target_layer.addFeature(new_feature)
            
            copied += 1
            
    # -- Permanente Rutschungen (no recurrence) -------------
    elif kategorie == "permanente Rutschungen":

        ik_val = read_int(feature, "IK")
        if ik_val is None:
            skipped += 1
            continue

        target_name  = f"{abbr}_ik"
        target_layer = get_target_layer(group, target_name)
        if not target_layer:
            continue

        new_feature = QgsFeature(target_layer.fields())
        new_feature.setGeometry(geometry)

        target_fields = [f.name() for f in target_layer.fields()]
        attrs = {
            "pq_id":       pq_id,
            "int":         ik_val,
            "change_date": today,
        }
        for col, val in attrs.items():
            if col in target_fields:
                new_feature[col] = val

        with edit(target_layer):
            target_layer.addFeature(new_feature)

        copied += 1

    # -- Nicht natürliche Gefahrenquellen -------------------
    elif kategorie == "nicht natürliche Gefahrenquellen":

        target_name  = "nicht natürliche Gefahrenquellen"
        target_layer = get_target_layer(group, target_name)
        if not target_layer:
            continue

        new_feature = QgsFeature(target_layer.fields())
        new_feature.setGeometry(geometry)

        target_fields = [f.name() for f in target_layer.fields()]
        attrs = {
            "pq_id":       pq_id,
            "change_date": today,
        }
        for col, val in attrs.items():
            if col in target_fields:
                new_feature[col] = val

        with edit(target_layer):
            target_layer.addFeature(new_feature)

        copied += 1

print(f"\nDone! {copied} features copied, {skipped} skipped.")

# -- Cleanup: release all file handles ---------------------
for layer in touched_layers:
    if layer.isEditable():
        layer.rollBack()
    layer.dataProvider().reloadData()

del source_layer
del source_layers
del touched_layers
del group
del root