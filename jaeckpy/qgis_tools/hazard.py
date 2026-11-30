"""
Gefahrenkartierung in QGIS: Karte der Phänomene (KdP), Intensitätskarten (IK) und Gefahrenkarte (GK).

Diese Funktionen laufen in QGIS (Python-Konsole oder ein aus QGIS gestartetes Skript).
"""

from __future__ import annotations

# Standard libraries
from datetime import date

# Standard libraries (typing)
from typing import List, Optional, Sequence, Tuple

# QGIS libraries (only available inside QGIS / its Python environment)
from qgis.core import (
    QgsProject,
    QgsGeometry,
    QgsVectorLayer,
    QgsWkbTypes,
    QgsFeature,
    QgsField,
    QgsProcessing,
    edit,
)
from qgis.PyQt.QtCore import QVariant
import processing

# Local libraries
from .layers import get_target_layer, read_int, build_clean_feature


def compute_diagonalfeld(
        ik30: Optional[int],
        ik100: Optional[int],
        ik300: Optional[int],
        kategorie: str,
    ) -> Optional[str]:
    """
    Prüft, ob ein Objekt ins obere Diagonalfeld der Gefahrenmatrix fällt: bei Hm/St/Rs,
    wenn IK30 = 2, IK100 = 1 oder IK300 = 2.

    :param ik30:        Intensität 30-jährliches Ereignis (1-3)
    :type ik30:         int
    :param ik100:       Intensität 100-jährliches Ereignis (1-3)
    :type ik100:        int
    :param ik300:       Intensität 300-jährliches Ereignis (1-3)
    :type ik300:        int
    :param kategorie:   Prozess: "Hm", "St", "Rs", ...
    :type kategorie:    str

    :return:            "oberes Diagonalfeld" oder None
    :rtype:             str
    """
    DIAGONALFELD_KATEGORIES = ["Hm", "St", "Rs"]

    if kategorie in DIAGONALFELD_KATEGORIES:
        if ik30 == 2 or ik100 == 1 or ik300 == 2:
            return "oberes Diagonalfeld"
    return None


def compute_matrix_number(
        kategorie: str,
        ik30: Optional[int] = None,
        ik100: Optional[int] = None,
        ik300: Optional[int] = None,
        base_rp: Optional[int] = None,
        kriterien: Optional[str] = None,
    ) -> Optional[int]:
    """
    Berechnet die Matrixnummer (Gefahrenstufe) eines Objekts.

    - Wiederkehrende Prozesse (Hm/St/Rs): ungünstigster Fall aus IK30/IK100/IK300 (IK1000 zählt nicht).
    - Rp: Grundintensität (1/2/3), verschoben um den Reaktivierungs-Zuschlag (Kriterien-Code).

    :param kategorie:   Prozess: "Hm", "St", "Rs" oder "Rp"
    :type kategorie:    str
    :param ik30:        Intensität 30-jährlich (Standard: None)
    :type ik30:         int
    :param ik100:       Intensität 100-jährlich (Standard: None)
    :type ik100:        int
    :param ik300:       Intensität 300-jährlich (Standard: None)
    :type ik300:        int
    :param base_rp:     Grundintensität bei Rp (Standard: None)
    :type base_rp:      int
    :param kriterien:   Reaktivierungs-Kriterium bei Rp (Standard: None)
    :type kriterien:    str

    :return:            Matrixnummer (1-9 bei Hm/St/Rs, 1-3 bei Rp) oder None
    :rtype:             int
    """
    if kategorie == "Rp":
        if base_rp is None:
            return None
        # Kriterien: 0=keine, 1=D, 2=R, 3=DD, 4=RR, 5=T
        shift = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: -1}.get(kriterien, 0)
        return max(1, min(3, base_rp + shift))

    MATRIX = {
        (3, 30): 9, (3, 100): 8, (3, 300): 7,
        (2, 30): 6, (2, 100): 5, (2, 300): 4,
        (1, 30): 3, (1, 100): 2, (1, 300): 1,
    }
    candidates = []
    for ik_val, rec in [(ik30, 30), (ik100, 100), (ik300, 300)]:
        if ik_val is not None:
            candidates.append(MATRIX[(ik_val, rec)])
    return max(candidates) if candidates else None


def resolve_overlaps(features: Sequence[Tuple[QgsGeometry, int]]) -> List[Tuple[QgsGeometry, int]]:
    """
    Entfernt Überlappungen zwischen den Polygonen eines Prozesses: im Überlappungsbereich gilt
    die höhere Matrixnummer.

    :param features:    Paare (Geometrie, Matrixnummer) eines Prozesses
    :type features:     list of tuple

    :return:            Paare (Geometrie, Matrixnummer) ohne Überlappungen
    :rtype:             list of tuple
    """
    sorted_feats = sorted(features, key=lambda x: x[1], reverse=True)

    result = []
    covered = None  # union of all higher-priority geometries processed so far

    for geom, num in sorted_feats:
        remaining = geom.difference(covered) if covered is not None and not covered.isEmpty() else QgsGeometry(geom)
        if not remaining.isEmpty() and remaining.area() > 0:
            result.append((remaining, num))
        covered = geom if covered is None else covered.combine(geom)

    return result


def generate_kdp_points_polylines(
        SOURCE_LAYER_NAME: str,
        TARGET_LAYER_NAME: str,
        TARGET_LAYER_GROUP: Optional[str] = None,
        DEBUG: bool = False,
    ) -> None:
    """
    Kopiert die Punkte oder Linien der KdP-Quellebene in die Zielebene, ohne Objekte ausserhalb
    der Ebene "Syn_Perimeter". Die Zielebene wird überschrieben.

    :param SOURCE_LAYER_NAME:   Quellebene (Feldaufnahmen)
    :type SOURCE_LAYER_NAME:    str
    :param TARGET_LAYER_NAME:   Zielebene, z.B. "KdP_Point" oder "KdP_Line"
    :type TARGET_LAYER_NAME:    str
    :param TARGET_LAYER_GROUP:  Gruppe mit der Zielebene (Standard: ganzes Projekt durchsuchen)
    :type TARGET_LAYER_GROUP:   str
    :param DEBUG:               Kontrollausgaben (Standard: False)
    :type DEBUG:                bool

    :raises Exception:          wenn eine Ebene oder Gruppe fehlt
    """

    # --- Get source layer ---
    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    # --- Get target layer ---
    if TARGET_LAYER_GROUP:
        root = QgsProject.instance().layerTreeRoot()
        group = root.findGroup(TARGET_LAYER_GROUP)
        if not group:
            raise Exception(f"Group '{TARGET_LAYER_GROUP}' not found.")

        target_layer = None
        for node in group.findLayers():
            if node.layer().name() == TARGET_LAYER_NAME:
                target_layer = node.layer()
                break

        if target_layer is None:
            raise Exception(f"Layer '{TARGET_LAYER_NAME}' not found in group '{TARGET_LAYER_GROUP}'.")
    else:
        layers = QgsProject.instance().mapLayersByName(TARGET_LAYER_NAME)
        if not layers:
            raise Exception(f"Target layer '{TARGET_LAYER_NAME}' not found.")
        target_layer = layers[0]

    # --- Get Syn_Perimeter layer ---
    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    perimeter_layer = perimeter_layers[0]

    # --- Build perimeter geometry (union of all perimeter features) ---
    perimeter_geom = QgsGeometry()
    for feature in perimeter_layer.getFeatures():
        if perimeter_geom.isEmpty():
            perimeter_geom = feature.geometry()
        else:
            perimeter_geom = perimeter_geom.combine(feature.geometry())

    # --- Filter and copy features ---
    final_features = []
    for feature in source_layer.getFeatures():
        if not feature.geometry().intersects(perimeter_geom):
            continue

        clean = build_clean_feature(
            feature,
            target_layer.fields(),
        )
        final_features.append(clean)

    if DEBUG:
        print(f"Source features:            {source_layer.featureCount()}")
        print(f"Features inside perimeter:  {len(final_features)}")

    # --- Clear and repopulate target layer ---
    target_layer.startEditing()
    target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
    target_layer.addFeatures(final_features)
    target_layer.updateExtents()
    target_layer.commitChanges()

    print(f"Done — '{TARGET_LAYER_NAME}' updated with {len(final_features)} feature(s).")


def generate_kdp_polygons(
        SOURCE_LAYER_NAME: str,
        TARGET_LAYER_NAME: str,
        KATEGORIE_COL: str,
        COLOUR_COL: str,
        TARGET_LAYER_GROUP: Optional[str] = None,
        SMOOTH: bool = True,
        SMOOTH_ITERATIONS: int = 1,
        SMOOTH_OFFSET: float = 0.2,
        SMOOTH_MAX_ANGLE: float = 180,
        DEBUG: bool = False,
    ) -> None:
    """
    Erstellt die KdP-Flächen: Objekte mit Kategorie "pRu" oder "sRu" und Farbe "yellow" oder
    "brown" werden pro Farbe vereinigt, optional geglättet, auf den Perimeter zugeschnitten und
    in die Zielebene geschrieben (nur das Farbfeld bleibt).

    :param SOURCE_LAYER_NAME:   Quellebene (Feldaufnahmen)
    :type SOURCE_LAYER_NAME:    str
    :param TARGET_LAYER_NAME:   Zielebene, z.B. "KdP_Polygon"
    :type TARGET_LAYER_NAME:    str
    :param KATEGORIE_COL:       Attribut mit der Kategorie
    :type KATEGORIE_COL:        str
    :param COLOUR_COL:          Attribut mit der KdP-Farbe
    :type COLOUR_COL:           str
    :param TARGET_LAYER_GROUP:  Gruppe mit der Zielebene (Standard: None)
    :type TARGET_LAYER_GROUP:   str

    :param SMOOTH:              Polygone glätten (native:smoothgeometry) (Standard: True)
    :type SMOOTH:               bool
    :param SMOOTH_ITERATIONS:   Anzahl Glättungsschritte (Standard: 1)
    :type SMOOTH_ITERATIONS:    int
    :param SMOOTH_OFFSET:       Stärke der Glättung 0-0.5 (Standard: 0.2)
    :type SMOOTH_OFFSET:        float
    :param SMOOTH_MAX_ANGLE:    nur Ecken schärfer als dieser Winkel glätten (Standard: 180)
    :type SMOOTH_MAX_ANGLE:     float
    :param DEBUG:               Kontrollausgaben (Standard: False)
    :type DEBUG:                bool

    :raises Exception:          wenn eine Ebene oder Gruppe fehlt
    """
    # --- Get source layer ---
    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    # ── DEBUG ──────────────────────────────────────────────────────────────
    if DEBUG is True:
        field_names = [f.name() for f in source_layer.fields()]
        print("Fields in source layer:", field_names)
        print(f"KATEGORIE_COL {repr(KATEGORIE_COL)} present: {KATEGORIE_COL in field_names}")
        print(f"COLOUR_COL    {repr(COLOUR_COL)}     present: {COLOUR_COL in field_names}")

        # Sample the first 5 features to see what values come back
        for i, feat in enumerate(source_layer.getFeatures()):
            kat = feat[KATEGORIE_COL]
            col = feat[COLOUR_COL]
            print(f"  feature {i}: Kategorie={repr(kat)}  KdP colour={repr(col)}")
            if i >= 4:
                break

        # Count how many would pass each filter
        n_kat   = sum(1 for f in source_layer.getFeatures() if f[KATEGORIE_COL] in ["pRu", "sRu"])
        n_col   = sum(1 for f in source_layer.getFeatures() if f[COLOUR_COL]    in ["yellow", "brown"])
        n_both  = sum(1 for f in source_layer.getFeatures()
                    if f[KATEGORIE_COL] in ["pRu", "sRu"] and f[COLOUR_COL] in ["yellow", "brown"])
        print(f"Pass Kategorie filter: {n_kat}")
        print(f"Pass colour filter:    {n_col}")
        print(f"Pass both filters:     {n_both}")
        raise Exception("DEBUG STOP")
    
    # ── END DEBUG ──────────────────────────────────────────────────────────

    # --- Get target layer ---
    if TARGET_LAYER_GROUP:
        root = QgsProject.instance().layerTreeRoot()
        group = root.findGroup(TARGET_LAYER_GROUP)
        if not group:
            raise Exception(f"Group '{TARGET_LAYER_GROUP}' not found.")

        target_layer = None
        for node in group.findLayers():
            if node.layer().name() == TARGET_LAYER_NAME:
                target_layer = node.layer()
                break

        if target_layer is None:
            raise Exception(f"Layer '{TARGET_LAYER_NAME}' not found in group '{TARGET_LAYER_GROUP}'.")
        
    else:
        layers = QgsProject.instance().mapLayersByName(TARGET_LAYER_NAME)
        if not layers:
            raise Exception(f"Target layer '{TARGET_LAYER_NAME}' not found.")
        target_layer = layers[0]

   # --- Build temporary layer from filtered source features ---
    crs_wkt = source_layer.crs().toWkt()
    temp_layer = QgsVectorLayer(f"Polygon?crs={crs_wkt}", "temp_filtered", "memory")
    temp_provider = temp_layer.dataProvider()
    temp_provider.addAttributes(source_layer.fields())
    temp_layer.updateFields()
    temp_fields = temp_layer.fields()

    features_to_add = []
    for feature in source_layer.getFeatures():
        if feature[KATEGORIE_COL] not in ["Rp", "Rs"]:
            continue
        if feature[COLOUR_COL] not in ["yellow", "brown"]:
            continue

        new_feature = build_clean_feature(
            feature,
            temp_fields,
            extra_attrs={COLOUR_COL: feature[COLOUR_COL]}
        )
        features_to_add.append(new_feature)

    if not features_to_add:
        print("No matching features found.")
        return

    temp_provider.addFeatures(features_to_add)
    temp_layer.updateExtents()
    print(f"Features added to temp_layer: {temp_layer.featureCount()}")

    # --- Dissolve per colour, then split multiparts back into single polygons ---
    merged_layers = []
    for colour in ["yellow", "brown"]:
        extract_result = processing.run("native:extractbyexpression", {
            "INPUT": temp_layer,
            "EXPRESSION": f'"{COLOUR_COL}" = \'{colour}\'',
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        extracted = extract_result["OUTPUT"]

        if extracted.featureCount() == 0:
            continue

        # Merge adjacent/overlapping polygons of the same colour
        dissolve_result = processing.run("native:dissolve", {
            "INPUT": extracted,
            "FIELD": [COLOUR_COL],
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })

        # Split multipart polygons back into individual features,
        # so spatially separate clusters remain as separate polygons
        singlepart_result = processing.run("native:multiparttosingleparts", {
            "INPUT": dissolve_result["OUTPUT"],
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        merged_layers.append(singlepart_result["OUTPUT"])

    if not merged_layers:
        print("No matching features found after dissolve.")
        return

    # --- Merge both colour results into one layer ---
    if len(merged_layers) == 1:
        dissolved_layer = merged_layers[0]
    else:
        merge_result = processing.run("native:mergevectorlayers", {
            "LAYERS": merged_layers,
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        dissolved_layer = merge_result["OUTPUT"]

    # --- Smooth polygons (Optional) ---
    if SMOOTH:
        smooth_result = processing.run("native:smoothgeometry", {
            "INPUT": dissolved_layer,
            "ITERATIONS": SMOOTH_ITERATIONS,
            "OFFSET": SMOOTH_OFFSET,
            "MAX_ANGLE": SMOOTH_MAX_ANGLE,
            "OUTPUT": "memory:",
        })
        smoothed_layer = smooth_result["OUTPUT"]
    else:
        smoothed_layer = dissolved_layer

    # --- Clip dissolved polygons to Syn_Perimeter ---
    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    
    clip_result = processing.run("native:clip", {
        "INPUT": smoothed_layer,
        "OVERLAY": perimeter_layers[0],
        "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
    })
    dissolved_layer = clip_result["OUTPUT"]

    # --- Map features to target layer fields ---
    final_features = []
    for feature in dissolved_layer.getFeatures():
        clean = build_clean_feature(
            feature,
            target_layer.fields(),
            extra_attrs={COLOUR_COL: feature[COLOUR_COL]}
        )
        final_features.append(clean)

    # --- Clear and repopulate target layer ---
    target_layer.startEditing()
    target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
    target_layer.addFeatures(final_features)
    target_layer.updateExtents()
    target_layer.commitChanges()

    print(f"Done — '{TARGET_LAYER_NAME}' updated with {len(final_features)} polygon(s).")


def generate_ik_polygons(
        SOURCE_LAYER_NAME: str,
        KATEGORIE_COL: str,
        PROCESSES: Optional[Sequence[str]] = None,
        TARGET_LAYER_GROUP: Optional[str] = None,
        RECURRENCES: Sequence[int] = (30, 100, 300, 1000),
        PQ_ID_COL: str = "pq_id",
        SMOOTH: bool = True,
        SMOOTH_ITERATIONS: int = 1,
        SMOOTH_OFFSET: float = 0.2,
        SMOOTH_MAX_ANGLE: float = 180,
        DEBUG: bool = False,
    ) -> None:
    """
    Erstellt die Intensitätskarten aus den Feldaufnahmen. Für Hm, St und Rs eine Ebene pro
    Wiederkehrperiode ("<Prozess>_ik<Jahre>", Attribut int_<Jahre>), für Rp und nnG eine Ebene
    pro Prozess. Objekte mit gleichen Attributen werden vereinigt, optional geglättet und auf
    den Perimeter zugeschnitten.

    :param SOURCE_LAYER_NAME:   Quellebene mit den Spalten IK30, IK100, IK300, IK1000
    :type SOURCE_LAYER_NAME:    str
    :param KATEGORIE_COL:       Attribut mit dem Prozess ("Hm", "St", "Rs", "Rp", "nnG")
    :type KATEGORIE_COL:        str
    :param PROCESSES:           nur diese Prozesse (Standard: alle)
    :type PROCESSES:            list of str
    :param TARGET_LAYER_GROUP:  Gruppe für die Zielebenen (Standard: None)
    :type TARGET_LAYER_GROUP:   str
    :param RECURRENCES:         Wiederkehrperioden (Standard: (30, 100, 300, 1000))
    :type RECURRENCES:          list of int
    :param PQ_ID_COL:           Attribut mit der Prozessquellen-ID (Standard: "pq_id")
    :type PQ_ID_COL:            str

    :param SMOOTH:              Polygone glätten (native:smoothgeometry) (Standard: True)
    :type SMOOTH:               bool
    :param SMOOTH_ITERATIONS:   Anzahl Glättungsschritte (Standard: 1)
    :type SMOOTH_ITERATIONS:    int
    :param SMOOTH_OFFSET:       Stärke der Glättung 0-0.5 (Standard: 0.2)
    :type SMOOTH_OFFSET:        float
    :param SMOOTH_MAX_ANGLE:    nur Ecken schärfer als dieser Winkel glätten (Standard: 180)
    :type SMOOTH_MAX_ANGLE:     float
    :param DEBUG:               Kontrollausgaben (Standard: False)
    :type DEBUG:                bool

    :raises Exception:          wenn die Quellebene oder Gruppe fehlt
    """
    today = date.today().isoformat()

    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    if TARGET_LAYER_GROUP:
        root  = QgsProject.instance().layerTreeRoot()
        group = root.findGroup(TARGET_LAYER_GROUP)
        if not group:
            raise Exception(f"Group '{TARGET_LAYER_GROUP}' not found in layer tree.")

    PROCESS_MAP = {
        "Hm":  {"p_typ": 13,   "recurrence": True},
        "St":  {"p_typ": 11,   "recurrence": True},
        "Rs":  {"p_typ": 12,   "recurrence": True},
        "Rp":  {"p_typ": None, "recurrence": False},
        "nnG": {"p_typ": None, "recurrence": False},
    }

    from collections import defaultdict
    # buckets[target_name][attr_key] = {"features": [...], "attrs": {...}}
    # attr_key is a tuple of the "variable" attrs (the ones that differ per feature,
    # e.g. int_30, pq_id) so geometries only ever get grouped with attrs that match exactly.
    buckets = defaultdict(lambda: defaultdict(lambda: {"features": [], "attrs": None}))

    skipped = 0

    for feature in source_layer.getFeatures():
        kategorie = feature[KATEGORIE_COL]
        if not kategorie or str(kategorie).strip() == 'NULL' or kategorie not in PROCESS_MAP:
            skipped += 1
            continue
        if PROCESSES is not None and kategorie not in PROCESSES:
            skipped += 1
            continue

        proc     = PROCESS_MAP[kategorie]
        p_typ    = proc["p_typ"]
        pq_id    = feature[PQ_ID_COL]
        geometry = feature.geometry()

        if proc["recurrence"]:
            ik30   = read_int(feature, "IK30")
            ik100  = read_int(feature, "IK100")
            ik300  = read_int(feature, "IK300")
            ik1000 = read_int(feature, "IK1000")
            ik_vals = {30: ik30, 100: ik100, 300: ik300, 1000: ik1000}

            for recurrence in RECURRENCES:
                ik_val = ik_vals[recurrence]
                if ik_val is None:
                    continue

                target_name = f"{kategorie}_ik{recurrence}"
                attrs = {
                    "pq_id":             pq_id,
                    "p_typ":             p_typ,
                    f"int_{recurrence}": ik_val,
                    "change_date":       today,
                }
                # Key on the actual intensity value (and pq_id, in case you want to
                # keep provenance separate too) — geometries only dissolve together
                # when every attribute matches exactly.
                attr_key = (ik_val,)

                b = buckets[target_name][attr_key]
                b["features"].append(geometry)
                b["attrs"] = attrs  # identical for every feature sharing this attr_key

        elif kategorie == "Rp":
            ik_val = read_int(feature, "IK pRu")
            if ik_val is None:
                skipped += 1
                continue
            target_name = f"{kategorie}_ik"
            attrs = {
                "pq_id":       pq_id,
                "int":         ik_val,
                "change_date": today,
            }
            attr_key = (ik_val,)
            b = buckets[target_name][attr_key]
            b["features"].append(geometry)
            b["attrs"] = attrs

        elif kategorie == "nnG":
            target_name = f"{kategorie}"
            attrs = {
                "pq_id":       pq_id,
                "change_date": today,
            }
            attr_key = ("nnG",)  # no varying attribute, everything dissolves together
            b = buckets[target_name][attr_key]
            b["features"].append(geometry)
            b["attrs"] = attrs

    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    perimeter_layer = perimeter_layers[0]

    copied = 0
    crs_wkt = source_layer.crs().toWkt()

    for target_name, attr_groups in buckets.items():
        target_layer = get_target_layer(group, target_name)
        if not target_layer:
            print(f"  Target layer '{target_name}' not found, skipping.")
            continue

        target_fields = [f.name() for f in target_layer.fields()]
        all_new_features = []

        # Process each attribute group separately: dissolve only geometries
        # that share the exact same attrs, so attrs never get misassigned.
        for attr_key, group_data in attr_groups.items():
            temp_layer = QgsVectorLayer(f"Polygon?crs={crs_wkt}", "tmp", "memory")
            temp_provider = temp_layer.dataProvider()
            temp_provider.addAttributes([QgsField("dissolve_dummy", QVariant.Int)])
            temp_layer.updateFields()

            temp_features = []
            for geom in group_data["features"]:
                f = QgsFeature(temp_layer.fields())
                f.setGeometry(geom.convertToType(QgsWkbTypes.PolygonGeometry, False))
                f["dissolve_dummy"] = 1
                temp_features.append(f)
            temp_provider.addFeatures(temp_features)
            temp_layer.updateExtents()

            fix_result = processing.run("native:fixgeometries", {
                "INPUT": temp_layer,
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })
            dissolve_result = processing.run("native:dissolve", {
                "INPUT": fix_result["OUTPUT"],
                "FIELD": [],
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })
            singlepart_result = processing.run("native:multiparttosingleparts", {
                "INPUT": dissolve_result["OUTPUT"],
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })

            if SMOOTH:
                smooth_result = processing.run("native:smoothgeometry", {
                    "INPUT": singlepart_result["OUTPUT"],
                    "ITERATIONS": SMOOTH_ITERATIONS,
                    "OFFSET": SMOOTH_OFFSET,
                    "MAX_ANGLE": SMOOTH_MAX_ANGLE,
                    "OUTPUT": "memory:",
                })
                smoothed_layer = smooth_result["OUTPUT"]
            else:
                smoothed_layer = singlepart_result["OUTPUT"]

            clip_result = processing.run("native:clip", {
                "INPUT": smoothed_layer,
                "OVERLAY": perimeter_layer,
                "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
            })
            clipped_layer = clip_result["OUTPUT"]

            # Attrs here are safe: every part in this attr_key group truly shares them.
            attrs = group_data["attrs"]
            for feat in clipped_layer.getFeatures():
                geom = feat.geometry()
                parts = geom.asGeometryCollection() if geom.isMultipart() else [geom]
                for part in parts:
                    new_feat = QgsFeature(target_layer.fields())
                    new_feat.setGeometry(part)
                    for col, val in attrs.items():
                        if col in target_fields:
                            new_feat[col] = val
                    all_new_features.append(new_feat)

        with edit(target_layer):
            target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
            target_layer.addFeatures(all_new_features)

        copied += len(all_new_features)
        print(f"  {target_name}: {len(all_new_features)} polygon(s) written")

    print(f"\nDone! {copied} features written, {skipped} skipped.")


def generate_gefahrenkarte(
        SOURCE_LAYER_NAME: str,
        KATEGORIE_COL: str,
        PROCESSES: Optional[Sequence[str]] = None,
        TARGET_LAYER_GROUP: str = "GK",
        PQ_ID_COL: str = "pq_id",
        MATRIX_FIELD: str = "matrix_nr",
        SMOOTH: bool = True,
        SMOOTH_ITERATIONS: int = 1,
        SMOOTH_OFFSET: float = 0.2,
        SMOOTH_MAX_ANGLE: float = 180,
        DEBUG: bool = False,
    ) -> None:
    """
    Erstellt die Gefahrenkarte: Matrixnummer pro Objekt (:func:`compute_matrix_number`),
    Überlappungen auflösen (höhere Nummer gewinnt, :func:`resolve_overlaps`), vereinigen,
    optional glätten, auf den Perimeter zuschneiden und eine Ebene pro Prozess
    ("<Prozess>_gk") in die Zielgruppe schreiben (wird bei Bedarf erstellt).

    :param SOURCE_LAYER_NAME:   Quellebene (Feldaufnahmen)
    :type SOURCE_LAYER_NAME:    str
    :param KATEGORIE_COL:       Attribut mit dem Prozess
    :type KATEGORIE_COL:        str
    :param PROCESSES:           nur diese Prozesse (Standard: alle)
    :type PROCESSES:            list of str
    :param TARGET_LAYER_GROUP:  Gruppe für die Zielebenen (Standard: "GK")
    :type TARGET_LAYER_GROUP:   str
    :param PQ_ID_COL:           Attribut mit der Prozessquellen-ID (Standard: "pq_id")
    :type PQ_ID_COL:            str
    :param MATRIX_FIELD:        Attribut für die Matrixnummer (Standard: "matrix_nr")
    :type MATRIX_FIELD:         str

    :param SMOOTH:              Polygone glätten (native:smoothgeometry) (Standard: True)
    :type SMOOTH:               bool
    :param SMOOTH_ITERATIONS:   Anzahl Glättungsschritte (Standard: 1)
    :type SMOOTH_ITERATIONS:    int
    :param SMOOTH_OFFSET:       Stärke der Glättung 0-0.5 (Standard: 0.2)
    :type SMOOTH_OFFSET:        float
    :param SMOOTH_MAX_ANGLE:    nur Ecken schärfer als dieser Winkel glätten (Standard: 180)
    :type SMOOTH_MAX_ANGLE:     float
    :param DEBUG:               Kontrollausgaben (Standard: False)
    :type DEBUG:                bool

    :raises Exception:          wenn die Quellebene fehlt
    """
    today = date.today().isoformat()

    source_layers = QgsProject.instance().mapLayersByName(SOURCE_LAYER_NAME)
    if not source_layers:
        raise Exception(f"Source layer '{SOURCE_LAYER_NAME}' not found.")
    source_layer = source_layers[0]

    if DEBUG:
        print(f"=== DEBUG: Source layer '{SOURCE_LAYER_NAME}' ===")
        print(f"  Feature count: {source_layer.featureCount()}")
        print(f"  PROCESSES filter: {PROCESSES}")

    root = QgsProject.instance().layerTreeRoot()
    group = root.findGroup(TARGET_LAYER_GROUP)
    if not group:
        group = root.insertGroup(0, TARGET_LAYER_GROUP)
        print(f"  Group '{TARGET_LAYER_GROUP}' not found — created new group.")

    RECURRENCE_KATS = {"Hm", "St", "Rs"}

    from collections import defaultdict
    buckets = defaultdict(list)  # kategorie -> list of (geometry, matrix_number)

    skipped_null_kat = 0
    skipped_not_in_processes = 0
    skipped_nng = 0
    skipped_no_matrix_num = 0
    read_count = 0

    for feature in source_layer.getFeatures():
        kategorie = feature[KATEGORIE_COL]
        if not kategorie or str(kategorie).strip() == "NULL":
            skipped_null_kat += 1
            continue
        if PROCESSES is not None and kategorie not in PROCESSES:
            skipped_not_in_processes += 1
            continue
        if kategorie == "nnG":
            skipped_nng += 1
            continue

        geometry = feature.geometry()
        if not geometry.isGeosValid():
            geometry = geometry.makeValid()

        if kategorie in RECURRENCE_KATS:
            ik30  = read_int(feature, "IK30")
            ik100 = read_int(feature, "IK100")
            ik300 = read_int(feature, "IK300")
            num = compute_matrix_number(kategorie, ik30=ik30, ik100=ik100, ik300=ik300)
            if DEBUG and read_count < 10:
                print(f"  [{kategorie}] fid={feature.id()} ik30={ik30} ik100={ik100} ik300={ik300} -> num={num}")
        elif kategorie == "Rp":
            base_rp = read_int(feature, "IK pRu")
            try:
                kriterien = int(feature["Kriterien"])
            except (TypeError, ValueError):
                kriterien = 0
            num = compute_matrix_number(kategorie, base_rp=base_rp, kriterien=kriterien)
            if DEBUG and read_count < 10:
                print(f"  [{kategorie}] fid={feature.id()} base_rp={base_rp} kriterien={kriterien} -> num={num}")
        else:
            continue

        read_count += 1

        if num is None:
            skipped_no_matrix_num += 1
            continue

        buckets[kategorie].append((geometry, num))

    if DEBUG:
        print("=== DEBUG: Skip counts ===")
        print(f"  Null/empty Kategorie:     {skipped_null_kat}")
        print(f"  Not in PROCESSES filter:  {skipped_not_in_processes}")
        print(f"  nnG (excluded always):    {skipped_nng}")
        print(f"  num=None (matrix lookup): {skipped_no_matrix_num}")
        print("=== DEBUG: Buckets before overlap resolution ===")
        for kategorie, feats in buckets.items():
            nums = [n for _, n in feats]
            print(f"  {kategorie}: {len(feats)} features, matrix numbers present: {sorted(set(nums))}")
        if not buckets:
            print("  !!! buckets is EMPTY — nothing will be written. Check filters above. !!!")

    perimeter_layers = QgsProject.instance().mapLayersByName("Syn_Perimeter")
    if not perimeter_layers:
        raise Exception("Layer 'Syn_Perimeter' not found.")
    perimeter_layer = perimeter_layers[0]

    crs_wkt = source_layer.crs().toWkt()
    written = 0

    for kategorie, feats in buckets.items():
        resolved = resolve_overlaps(feats)

        if DEBUG:
            print(f"=== DEBUG: '{kategorie}' after resolve_overlaps ===")
            print(f"  Input features: {len(feats)} -> Resolved pieces: {len(resolved)}")
            empty_count = sum(1 for g, n in resolved if g.isEmpty())
            print(f"  Empty geometries among resolved: {empty_count}")

        target_name = f"{kategorie}_gk"
        fields = [
            QgsField("pq_id", QVariant.String),
            QgsField(MATRIX_FIELD, QVariant.Int),
            QgsField("change_date", QVariant.String),
        ]
        target_layer = get_target_layer(group, target_name, fields=fields)
        if not target_layer:
            print(f"  Target layer '{target_name}' could not be created, skipping.")
            continue

        if DEBUG:
            print(f"  Target layer '{target_name}' fields: {[f.name() for f in target_layer.fields()]}")

        target_fields = [f.name() for f in target_layer.fields()]
        new_features = []

        temp_layer = QgsVectorLayer(f"Polygon?crs={crs_wkt}", "tmp", "memory")
        temp_provider = temp_layer.dataProvider()
        temp_provider.addAttributes([QgsField(MATRIX_FIELD, QVariant.Int)])
        temp_layer.updateFields()

        temp_features = []
        for geom, num in resolved:
            f = QgsFeature(temp_layer.fields())
            f.setGeometry(geom.convertToType(QgsWkbTypes.PolygonGeometry, False))
            f[MATRIX_FIELD] = num
            temp_features.append(f)
        temp_provider.addFeatures(temp_features)
        temp_layer.updateExtents()

        if DEBUG:
            print(f"  temp_layer feature count after add: {temp_layer.featureCount()}")

        fix_result = processing.run("native:fixgeometries", {
            "INPUT": temp_layer, "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        dissolve_result = processing.run("native:dissolve", {
            "INPUT": fix_result["OUTPUT"], "FIELD": [MATRIX_FIELD],
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        singlepart_result = processing.run("native:multiparttosingleparts", {
            "INPUT": dissolve_result["OUTPUT"], "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })

        if DEBUG:
            print(f"  after fixgeometries: {fix_result['OUTPUT'].featureCount()} features")
            print(f"  after dissolve:      {dissolve_result['OUTPUT'].featureCount()} features")
            print(f"  after singleparts:   {singlepart_result['OUTPUT'].featureCount()} features")

        if SMOOTH:
            smooth_result = processing.run("native:smoothgeometry", {
                "INPUT": singlepart_result["OUTPUT"],
                "ITERATIONS": SMOOTH_ITERATIONS,
                "OFFSET": SMOOTH_OFFSET,
                "MAX_ANGLE": SMOOTH_MAX_ANGLE,
                "OUTPUT": "memory:",
            })
            smoothed_layer = smooth_result["OUTPUT"]
        else:
            smoothed_layer = singlepart_result["OUTPUT"]

        if DEBUG:
            print(f"  after smooth (SMOOTH={SMOOTH}): {smoothed_layer.featureCount()} features")

        clip_result = processing.run("native:clip", {
            "INPUT": smoothed_layer, "OVERLAY": perimeter_layer,
            "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT
        })
        clipped_layer = clip_result["OUTPUT"]

        if DEBUG:
            print(f"  after clip to perimeter: {clipped_layer.featureCount()} features")
            if clipped_layer.featureCount() == 0:
                print(f"  !!! Clip produced 0 features — geometry may not overlap 'Syn_Perimeter'. !!!")

        for feat in clipped_layer.getFeatures():
            geom = feat.geometry()
            parts = geom.asGeometryCollection() if geom.isMultipart() else [geom]
            for part in parts:
                new_feat = QgsFeature(target_layer.fields())
                new_feat.setGeometry(part)
                if MATRIX_FIELD in target_fields:
                    new_feat[MATRIX_FIELD] = feat[MATRIX_FIELD]
                if "change_date" in target_fields:
                    new_feat["change_date"] = today
                new_features.append(new_feat)

        if DEBUG:
            print(f"  new_features built: {len(new_features)}")
            if new_features:
                sample = new_features[0]
                print(f"  sample feature attrs: {dict(zip(target_fields, sample.attributes()))}")

        with edit(target_layer):
            target_layer.deleteFeatures([f.id() for f in target_layer.getFeatures()])
            target_layer.addFeatures(new_features)

        written += len(new_features)
        print(f"  {target_name}: {len(new_features)} polygon(s) written")

    print(f"\nDone! {written} features written.")
