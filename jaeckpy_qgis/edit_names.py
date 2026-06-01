from qgis.core import QgsProject, edit

# --- Configure ---
layer_name = 'Tobel'
name_field = 'Feldkarte'
#strings_to_remove = [
#    'Wetzikon',
#    'Uster',
#    'Egg',
#    'Hinwil',
#    'Baeretswil',
#    'Maur'
#    # add more strings here...
#]
strings_to_remove = None

umlaut_replacements = {
    'ae': 'ä',
    'oe': 'ö',
    'ue': 'ü',
    'Ae': 'Ä',
    'Oe': 'Ö',
    'Ue': 'Ü',
    'AE': 'Ä',
    'OE': 'Ö',
    'UE': 'Ü',
}

# --- Run ---
project = QgsProject.instance()
layers = project.mapLayersByName(layer_name)

if not layers:
    print(f"ERROR: Layer '{layer_name}' not found.")
else:
    layer = layers[0]
    field_idx = layer.fields().indexOf(name_field)

    if field_idx == -1:
        print(f"ERROR: Field '{name_field}' not found in layer '{layer_name}'.")
    else:
        with edit(layer):
            for feat in layer.getFeatures():
                original = feat[name_field]
                if not original:
                    continue

                cleaned = original

                # Step 1: Remove unwanted strings
                if strings_to_remove:
                    for s in strings_to_remove:
                        cleaned = cleaned.replace(s, '').strip()
                        while '  ' in cleaned:
                            cleaned = cleaned.replace('  ', ' ')

                # Step 2: Replace umlauts
                if umlaut_replacements:
                    for src, tgt in umlaut_replacements.items():
                        cleaned = cleaned.replace(src, tgt)

                if cleaned != original:
                    layer.changeAttributeValue(feat.id(), field_idx, cleaned)
                    print(f"  '{original}' → '{cleaned}'")

        print("\nDone.")