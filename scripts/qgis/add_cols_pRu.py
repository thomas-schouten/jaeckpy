from qgis.core import (
    QgsProject,
    QgsField,
    edit
)
from PyQt5.QtCore import QVariant

# ── Config ────────────────────────────────────────────────
LAYER_NAME = "Grundlage KpP_IK_Feldaufzeichungen"

SOURCE_COL = "IK"
CATEGORY_COL = "Kategorie"

INTENSITY_COL = "IK pRu"
KRITERIEN_COL = "Kriterien"

TARGET_CATEGORY = "Perm. Rutschung"

INTENSITY = {
    "schwach": 1,
    "mittel":  2,
    "stark":   3,
}

KRITERIEN_VALUES = ["D", "R", "DD", "RR", "T"]
KRITERIEN_MAP = {v: i + 1 for i, v in enumerate(KRITERIEN_VALUES)}

PREFIXES = ["IK pru:", "IK pRu:"]

# ── Get layer ─────────────────────────────────────────────
layers = QgsProject.instance().mapLayersByName(LAYER_NAME)

if not layers:
    raise Exception(f"Layer '{LAYER_NAME}' not found.")

layer = layers[0]

# ── Add missing fields ────────────────────────────────────
provider = layer.dataProvider()
existing_fields = [f.name() for f in layer.fields()]

new_fields = []

if INTENSITY_COL not in existing_fields:
    new_fields.append(QgsField(INTENSITY_COL, QVariant.Int))

if KRITERIEN_COL not in existing_fields:
    new_fields.append(QgsField(KRITERIEN_COL, QVariant.Int))

if new_fields:
    provider.addAttributes(new_fields)
    layer.updateFields()

# refresh field names
field_names = [f.name() for f in layer.fields()]

ik_idx = field_names.index(INTENSITY_COL)
krit_idx = field_names.index(KRITERIEN_COL)

# ── Process features ──────────────────────────────────────
with edit(layer):

    for feature in layer.getFeatures():
        
        # only process permanent landslides
        if feature["Kategorie"] != "pRu":
            # print(feature["IK"])
            continue

        text = str(feature[SOURCE_COL])
        print(text)

        # -----------------------------
        # intensity
        # -----------------------------
        intensity = None

        if "IK pru:" in text or "IK pRu:" in text:
            if "schwach" in text.lower():
                intensity = 1

            elif "mittel" in text.lower():
                intensity = 2

            elif "stark" in text.lower():
                intensity = 3

        # -----------------------------
        # kriterium
        # -----------------------------
        kriterium = None

        if text.strip().endswith("D"):
            kriterium = 1

        elif text.strip().endswith("R"):
            kriterium = 2

        elif text.strip().endswith("DD"):
            kriterium = 3

        elif text.strip().endswith("RR"):
            kriterium = 4

        elif text.strip().endswith("T"):
            kriterium = 5

        # write values
        layer.changeAttributeValue(feature.id(), ik_idx, intensity)
        layer.changeAttributeValue(feature.id(), krit_idx, kriterium)

print("Done")