from qgis.core import (
    QgsProject,
    QgsField,
    QgsSpatialIndex,
    edit
)
from PyQt5.QtCore import QVariant


def assign_container_to_features(
    child_layer_name,
    container_layer_name,
    container_label_field=None,
    output_field_name='Container',
    child_label_field=None
):
    """
    For each polygon in the child layer, finds which polygon in the container layer
    it belongs to. If it overlaps multiple, picks the one with the largest intersection area.
    Adds/updates a field (output_field_name) in the child layer with the matching
    container feature's identifier.

    Parameters:
        child_layer_name (str):      Name of the layer whose features are being assigned.
        container_layer_name (str):  Name of the layer containing the reference polygons.
        container_label_field (str): Field name in container layer to use as label.
                                     If None, uses the first available field.
        output_field_name (str):     Name of the output field added to the child layer.
        child_label_field (str):     Field name in child layer to use in unassigned summary.
                                     If None, uses the first available field.
    """

    project = QgsProject.instance()

    # --- Load layers by name ---
    child_layers = project.mapLayersByName(child_layer_name)
    container_layers = project.mapLayersByName(container_layer_name)

    if not child_layers:
        print(f"ERROR: Layer '{child_layer_name}' not found.")
        return
    if not container_layers:
        print(f"ERROR: Layer '{container_layer_name}' not found.")
        return

    child_layer = child_layers[0]
    container_layer = container_layers[0]

    # --- Check CRS match ---
    if child_layer.crs().authid() != container_layer.crs().authid():
        print(f"WARNING: CRS mismatch! '{child_layer_name}' is {child_layer.crs().authid()}, "
              f"'{container_layer_name}' is {container_layer.crs().authid()}.")

    # --- Determine identifier field for container layer ---
    container_fields = [f.name() for f in container_layer.fields()]
    if container_label_field and container_label_field in container_fields:
        label_field = container_label_field
    else:
        label_field = container_fields[0] if container_fields else None
    print(f"Using container field '{label_field}' as identifier.")

    # --- Determine label field for child layer (for unassigned summary) ---
    child_fields = [f.name() for f in child_layer.fields()]
    if child_label_field and child_label_field in child_fields:
        child_name_field = child_label_field
    else:
        child_name_field = child_fields[0] if child_fields else None
    print(f"Using child field '{child_name_field}' for unassigned summary.")

    # --- Check if layer is editable ---
    if not child_layer.dataProvider().capabilities() & child_layer.dataProvider().AddAttributes:
        print(f"ERROR: Layer '{child_layer_name}' is not editable. Check file permissions.")
        return

    if child_layer.isEditable():
        print(f"WARNING: Layer '{child_layer_name}' already has an open edit session. Committing first.")
        child_layer.commitChanges()

    # --- Ensure output field exists in child layer ---
    child_field_names = [f.name() for f in child_layer.fields()]

    # --- Track unassigned features ---
    unassigned = []

    with edit(child_layer):
        if output_field_name not in child_field_names:
            child_layer.addAttribute(QgsField(output_field_name, QVariant.String))
            print(f"Added field '{output_field_name}' to '{child_layer_name}' layer.")

        # --- Build spatial index for container layer ---
        container_index = QgsSpatialIndex(container_layer.getFeatures())

        # --- Pre-cache container geometries ---
        container_feats = {f.id(): f for f in container_layer.getFeatures()}

        # --- Process each child feature ---
        for child_feat in child_layer.getFeatures():
            child_geom = child_feat.geometry()

            if child_geom is None or child_geom.isEmpty():
                child_label = str(child_feat[child_name_field]) if child_name_field else str(child_feat.id())
                print(f"  Feature '{child_label}': empty geometry, skipping.")
                unassigned.append((child_feat.id(), child_label, 'empty geometry'))
                continue

            child_geom = child_geom.makeValid()

            # Candidate container features via bounding box
            candidate_ids = container_index.intersects(child_geom.boundingBox())

            best_id = None
            best_area = 0.0

            for container_id in candidate_ids:
                container_feat = container_feats[container_id]
                container_geom = container_feat.geometry().makeValid()

                if not child_geom.intersects(container_geom):
                    continue

                intersection = child_geom.intersection(container_geom)
                area = intersection.area()

                if area > best_area:
                    best_area = area
                    best_id = container_id

            # Write result
            child_label = str(child_feat[child_name_field]) if child_name_field else str(child_feat.id())
            if best_id is not None:
                best_feat = container_feats[best_id]
                label = str(best_feat[label_field]) if label_field else str(best_id)
                child_layer.changeAttributeValue(
                    child_feat.id(),
                    child_layer.fields().indexOf(output_field_name),
                    label
                )
                print(f"  Feature '{child_label}' → '{label}' (intersection area: {best_area:.2f})")
            else:
                print(f"  Feature '{child_label}' (id={child_feat.id()}): no intersecting container found.")
                unassigned.append((child_feat.id(), child_label, 'no intersection found'))

    # --- Summary ---
    print("\n" + "="*60)
    if unassigned:
        print(f"WARNING: {len(unassigned)} feature(s) could not be assigned:")
        for fid, name, reason in unassigned:
            print(f"  - '{name}' (id={fid}): {reason}")
    else:
        print("SUCCESS: All features were assigned.")
    print("="*60)


# --- Configure and run ---
assign_container_to_features(
    child_layer_name='Tobel',
    container_layer_name='Kartenblaetter',
    container_label_field='Name',
    output_field_name='Karte',
    child_label_field='Name'        # ← set to the name field of your Tobel layer
)