from qgis.core import QgsProject, edit

# ── Config ────────────────────────────────────────────────
LAYER_NAME = "Grundlage KpP_IK_Feldaufzeichungen"
SOURCE_COL = "IK"
NEW_COLS   = ["IK30", "IK100", "IK300", "IK1000"]
THRESHOLDS = [30, 100, 300, 1000]

INTENSITY = {
    "schwach": 1,
    "mittel":  2,
    "stark":   3,
}

# ── Get layer from project ─────────────────────────────────
layers = QgsProject.instance().mapLayersByName(LAYER_NAME)
if not layers:
    raise Exception(f"Layer '{LAYER_NAME}' not found in project.")
layer = layers[0]

# ── Add new columns if they don't exist yet ────────────────
with edit(layer):
    existing_fields = [f.name() for f in layer.fields()]
    for col in NEW_COLS:
        if col not in existing_fields:
            layer.dataProvider().addAttributes(
                [QgsField(col, QVariant.Int)]
            )
    layer.updateFields()

# ── Fill values ────────────────────────────────────────────
with edit(layer):
    fields = [f.name() for f in layer.fields()]

    for feature in layer.getFeatures():
        ik_value = feature[SOURCE_COL]
        updates  = {}

        if ik_value and str(ik_value).strip():
            ik_str = str(ik_value).strip()

            for threshold in THRESHOLDS:
                prefix = f"IK{threshold}"
                col    = prefix

                if prefix in ik_str:
                    # Dash variants → NaN (leave empty)
                    if f"{prefix} -" in ik_str or f"{prefix}-" in ik_str:
                        updates[fields.index(col)] = None

                    else:
                        matched = False
                        for word, number in INTENSITY.items():
                            if f"{prefix} {word}" in ik_str:
                                updates[fields.index(col)] = number
                                matched = True
                                break
                        if not matched:
                            updates[fields.index(col)] = None

        # ── Fallback: IK1000 inherits IK300 if empty ──────
        ik1000_idx = fields.index("IK1000")
        ik300_idx  = fields.index("IK300")

        ik1000_val = updates.get(ik1000_idx, feature["IK1000"])
        ik300_val  = updates.get(ik300_idx,  feature["IK300"])

        if ik1000_val is None or ik1000_val == QVariant():
            updates[ik1000_idx] = ik300_val

        # Apply all updates for this feature
        if updates:
            layer.dataProvider().changeAttributeValues(
                {feature.id(): updates}
            )

print("Done! Columns IK30, IK100, IK300, IK1000 updated.")