r"""
QGis: Werkzeuge für QGIS: Ebenen, Drucklayouts und Kartenblätter, Gefahrenkarten
(KdP, IK, GK) und deren Darstellung.

In der QGIS-Python-Konsole, nachdem jaeckpy importierbar ist (``pip install -e`` in die
QGIS-Python-Umgebung oder ``sys.path.append(r"<Pfad zum Repo>")``)::

    import jaeckpy as jp
    jp.QGis.generate_ik_polygons("Grundlage KpP_IK", "Kategorie", TARGET_LAYER_GROUP="IK")
    jp.QGis.make_map("Blatt 1", type="IK", scale=5000, save_map=True, output_path=r"O:\...")

Ausserhalb von QGIS fehlt das Paket ``qgis``; dieser Teil kann dort nicht geladen werden,
der Rest von jaeckpy ist nicht betroffen.
"""
from .._lazy import lazy_dir, lazy_getattr

_LAZY = {
    # submodules
    "layers": ".layers:", "layout": ".layout:", "hazard": ".hazard:", "style": ".style:",
    # layers
    "get_target_layer": ".layers", "read_int": ".layers", "build_clean_feature": ".layers",
    "get_rectangle_geometry": ".layers", "rectangle_orientation": ".layers",
    "get_rectangles": ".layers", "set_visible_layers": ".layers", "make_safe_filename": ".layers",
    # layout
    "add_coordinate_ticks": ".layout", "create_layout": ".layout", "layout_on_rectangle": ".layout",
    "export_layout_to_pdf": ".layout", "print_map_from_layout": ".layout", "make_map": ".layout",
    "print_screen": ".layout",
    # hazard
    "compute_diagonalfeld": ".hazard", "compute_matrix_number": ".hazard", "resolve_overlaps": ".hazard",
    "generate_kdp_points_polylines": ".hazard", "generate_kdp_polygons": ".hazard",
    "generate_ik_polygons": ".hazard", "generate_gefahrenkarte": ".hazard",
    # style
    "set_kdp_style": ".style", "set_ik_style": ".style", "set_gk_style": ".style",
}

__getattr__ = lazy_getattr(__name__, _LAZY)
__dir__ = lazy_dir(globals(), _LAZY)
__all__ = sorted(_LAZY)
