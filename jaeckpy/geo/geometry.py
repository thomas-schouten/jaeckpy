"""
Polygon-Grundfunktionen: bereinigen, vereinigen, Lücken schliessen, vereinfachen (nur shapely, kein GDAL).

Abhängigkeiten innerhalb von ``jaeckpy.geo`` laufen nur in eine Richtung::

    geometry  <-  raster  <-  terrain
    pipeline                            (unabhängig)
    scripts/hangmuren/*.py              (verwendet alle vier)
"""

# Standard libraries
import logging
from typing import Any, List, Optional, Sequence, Tuple, TypeAlias

# Third-party libraries
from shapely.geometry import Polygon, MultiPolygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

try:
    from shapely.validation import make_valid as _shapely_make_valid
except ImportError:  # shapely < 2.0
    def _shapely_make_valid(geom):
        return geom.buffer(0)

log = logging.getLogger("downslope_strip.geom")

# Type aliases
Geom: TypeAlias = BaseGeometry


# ----------------------------------------------------------------------
# Primitives.
# ----------------------------------------------------------------------
def make_valid(geom: Geom) -> Geom:
    """
    Repariert eine ungültige Geometrie.

    :param geom:        Geometrie
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            die Geometrie selbst, falls gültig, sonst eine reparierte Kopie
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    return geom if geom.is_valid else _shapely_make_valid(geom)


def dissolve_geoms(geoms: Sequence[Geom]) -> Geom:
    """
    Vereinigt Polygone und Multipolygone zu einer Geometrie.

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry

    :return:            Vereinigung
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    return unary_union(geoms)


def split_into_parts(geom: Geom) -> List[Geom]:
    """
    Zerlegt ein (Multi-)Polygon in einzelne Polygone.

    :param geom:        Geometrie
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            Einzelteile (leer bei leerer Geometrie)
    :rtype:             list of shapely.geometry.Polygon
    """
    if geom.is_empty:
        return []
    if geom.geom_type == "MultiPolygon":
        return list(geom.geoms)
    if geom.geom_type == "Polygon":
        return [geom]
    return [geom]


def remove_holes(geom: Geom) -> Geom:
    """
    Entfernt alle Löcher aus einem (Multi-)Polygon.

    :param geom:        Geometrie
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            Geometrie ohne Löcher (andere Geometrietypen unverändert)
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    if geom.geom_type == "Polygon":
        return Polygon(geom.exterior)
    elif geom.geom_type == "MultiPolygon":
        return MultiPolygon([Polygon(p.exterior) for p in geom.geoms])
    return geom


def collect_vertices(geom: Geom) -> List[Tuple[float, ...]]:
    """
    Sammelt alle Stützpunkte eines (Multi-)Polygons (Aussen- und Innenringe).

    :param geom:        Geometrie
    :type geom:         shapely.geometry.base.BaseGeometry

    :return:            Koordinaten der Stützpunkte
    :rtype:             list of tuple
    """
    coords = []
    if geom.geom_type == "Polygon":
        coords.extend(geom.exterior.coords)
        for interior in geom.interiors:
            coords.extend(interior.coords)
    elif geom.geom_type == "MultiPolygon":
        for part in geom.geoms:
            coords.extend(collect_vertices(part))
    return coords


def count_vertices(geoms: Sequence[Geom]) -> int:
    """
    Zählt die Stützpunkte einer Liste von Geometrien (zeigt den Effekt der Vereinfachung).

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry

    :return:            Anzahl Stützpunkte
    :rtype:             int
    """
    return sum(len(collect_vertices(g)) for g in geoms)


def morphological_open(
        geom: Geom,
        min_width: float,
    ) -> Geom:
    """
    Morphologisches Öffnen: um min_width/2 verkleinern und wieder vergrössern. Entfernt Spitzen
    und Streifen schmaler als `min_width`; konvexe Ecken werden um ~min_width/2 gerundet.

    :param geom:        Geometrie
    :type geom:         shapely.geometry.base.BaseGeometry
    :param min_width:   Breite in m, unter der Teile entfernt werden; 0 = nichts tun
    :type min_width:    float

    :return:            Geometrie
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    if not min_width:
        return geom
    r = min_width / 2.0
    return make_valid(geom.buffer(-r).buffer(r))


def morphological_close(
        geom: Geom,
        distance: float,
    ) -> Geom:
    """
    Morphologisches Schliessen: um distance/2 vergrössern und wieder verkleinern.
    Überbrückt Lücken bis `distance` Breite.

    :param geom:        Geometrie
    :type geom:         shapely.geometry.base.BaseGeometry
    :param distance:    maximale Lückenbreite in m; 0 = nichts tun
    :type distance:     float

    :return:            Geometrie
    :rtype:             shapely.geometry.base.BaseGeometry
    """
    if not distance:
        return geom
    d = distance / 2.0
    return make_valid(geom.buffer(d).buffer(-d))


# ----------------------------------------------------------------------
# Cleanup families.
# ----------------------------------------------------------------------
def buffer_geoms(
        geoms: Sequence[Geom],
        distance: float,
    ) -> List[Geom]:
    """
    Puffert jede Geometrie nach aussen (oder innen bei negativer Distanz) und zerlegt sie in
    einzelne Polygone. distance = 0 gibt die Eingabe unverändert zurück.

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param distance:    Pufferdistanz in m
    :type distance:     float

    :return:            Liste einzelner Polygone
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms or not distance:
        return list(geoms)
    out = []
    for g in geoms:
        buffered = make_valid(g.buffer(distance))
        out.extend(split_into_parts(buffered))
    return out


def remove_spikes(
        geoms: Sequence[Geom],
        min_width: float,
    ) -> List[Geom]:
    """
    Entfernt Spitzen und schmale Streifen (schmaler als `min_width`) aus der vereinigten
    Fläche, der Rest bleibt erhalten. `min_width` etwa so breit wählen wie die Spitzen,
    da auch Ecken um ~min_width/2 gerundet werden.

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param min_width:   Breite in m
    :type min_width:    float

    :return:            Liste einzelner Polygone
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms:
        return []
    return split_into_parts(morphological_open(dissolve_geoms(geoms), min_width))


def simplify_polygons(
        geoms: Sequence[Geom],
        tolerance: float,
        spike_min_width: float = 0.0,
    ) -> List[Geom]:
    """
    Vereinfacht jede Geometrie (Douglas-Peucker, topologieerhaltend), entfernt optional
    Spitzen schmaler als `spike_min_width` und zerlegt in einzelne Polygone.

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param tolerance:       Toleranz in m
    :type tolerance:        float
    :param spike_min_width: Breite in m für das Entfernen von Spitzen; 0 = nicht (Standard: 0.0)
    :type spike_min_width:  float

    :return:            Liste einzelner Polygone
    :rtype:             list of shapely.geometry.Polygon
    """
    out = []
    for g in geoms:
        simplified = make_valid(g.simplify(tolerance, preserve_topology=True))
        if spike_min_width > 0:
            simplified = morphological_open(simplified, spike_min_width)
        out.extend(split_into_parts(simplified))
    return out


def close_gaps(
        geoms: Sequence[Geom],
        distance: float,
    ) -> List[Geom]:
    """
    Schliesst schmale Lücken zwischen Polygonen (bis `distance` Breite, in alle Richtungen)
    und zerlegt das Resultat in einzelne Polygone.

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param distance:    maximale Lückenbreite in m
    :type distance:     float

    :return:            Liste einzelner Polygone
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms:
        return []
    return split_into_parts(morphological_close(dissolve_geoms(geoms), distance))


def dissolve_polygons(geoms: Sequence[Geom]) -> List[Geom]:
    """
    Vereinigt sich berührende oder überlappende Polygone und zerlegt das Resultat in einzelne
    Polygone. Damit werden neue Teile (z.B. gefüllte Löcher) mit dem Bestand verschmolzen
    statt als eigene Objekte darüber zu liegen.

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :return:            Liste einzelner Polygone
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms:
        return []
    return split_into_parts(make_valid(dissolve_geoms(geoms)))


# dtm_utils used to export an identical function under this name, so the
# pipeline imported the same operation twice from two modules. Kept as an
# alias so any other script in the repo that imports it keeps working;
# prefer dissolve_polygons in new code.
dissolve_and_split = dissolve_polygons


def simplify_flush_to_source(
        geoms: Sequence[Geom],
        source_geoms: Sequence[Geom],
        simplify_tolerance: float,
        gap_close_distance: float,
        spike_min_width: float = 0,
    ) -> List[Geom]:
    """
    Vereinfacht Polygone, ohne dass zwischen ihnen und den Ausgangspolygonen (`source_geoms`)
    eine Lücke entsteht.

    Vorgehen: vereinfachen, mit den Ausgangsflächen vereinigen, verbleibende Lücken bis
    `gap_close_distance` schliessen, Ausgangsflächen wieder abziehen. Die gemeinsame Grenze
    liegt so exakt auf der (unvereinfachten) Ausgangsgrenze, die äusseren Ränder sind vereinfacht.

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param source_geoms:        Ausgangspolygone, an die angeschlossen wird
    :type source_geoms:         list of shapely.geometry.base.BaseGeometry
    :param simplify_tolerance:  Toleranz der Vereinfachung in m
    :type simplify_tolerance:   float
    :param gap_close_distance:  maximale zu schliessende Lücke in m; 0 = nicht
    :type gap_close_distance:   float
    :param spike_min_width:     Spitzen entfernen, falls keine Ausgangspolygone (Standard: 0)
    :type spike_min_width:      float

    :return:            Liste einzelner Polygone
    :rtype:             list of shapely.geometry.Polygon
    """
    if not geoms:
        return []
    simplified = simplify_polygons(geoms, simplify_tolerance)
    if not source_geoms:
        return remove_spikes(simplified, spike_min_width) if spike_min_width > 0 else simplified

    source_union = dissolve_geoms(source_geoms)
    combined = make_valid(dissolve_geoms(simplified + list(source_geoms)))

    if gap_close_distance and gap_close_distance > 0:
        combined = morphological_close(combined, gap_close_distance)

    flush = make_valid(combined.difference(source_union))
    return split_into_parts(flush)


def enclosed_gap_fills(
        all_geoms: Sequence[Geom],
        subtract_geoms: Optional[Sequence[Geom]] = None,
    ) -> List[Geom]:
    """
    Gibt für jede vollständig umschlossene Lücke der vereinigten Polygone eine Füllfläche zurück
    (die Löcher, die beim Vereinigen aller Polygone entstehen würden).

    :param all_geoms:       Polygone
    :type all_geoms:        list of shapely.geometry.base.BaseGeometry
    :param subtract_geoms:  Flächen, mit denen die Füllungen nicht überlappen dürfen, z.B. die
                            andere Kategorie (Standard: None)
    :type subtract_geoms:   list of shapely.geometry.base.BaseGeometry

    :return:            Liste einzelner Polygone
    :rtype:             list of shapely.geometry.Polygon
    """
    if not all_geoms:
        return []
    union = dissolve_geoms(all_geoms)
    parts = union.geoms if union.geom_type == "MultiPolygon" else [union]
    fills = [make_valid(Polygon(ring)) for part in parts for ring in part.interiors]
    fills = [f for f in fills if not f.is_empty]
    if subtract_geoms and fills:
        sub = dissolve_geoms(subtract_geoms)
        fills = [gg for f in fills for gg in split_into_parts(make_valid(f.difference(sub)))]
    return fills


def _sliver_index(geoms: Sequence[Geom]) -> Optional[Any]:
    """
    Räumlicher Index (STRtree) mit Positionsindizes; None bei shapely < 2 (dann linear suchen).
    """
    try:
        from shapely.strtree import STRtree
    except ImportError:
        return None
    try:
        tree = STRtree(geoms)
        probe = tree.query(geoms[0])
        if len(probe) and not isinstance(probe[0], int):
            return None                      # shapely 1.x: geometries, not indices
        return tree
    except Exception:
        return None


def close_gaps_to_perimeter(
        geoms: Sequence[Geom],
        perimeter: Optional[Geom],
        distance: float,
        only_at_perimeter: bool = True,
    ) -> List[Geom]:
    """
    Schliesst schmale Lücken zwischen den Polygonen und dem Rand des Perimeters.

    Jede leere Fläche innerhalb des Perimeters, die schmaler als `distance` ist, wird dem
    Polygon zugeschlagen, mit dem sie die längste gemeinsame Kante hat. Breite offene Flächen
    bleiben leer. Anzahl und Reihenfolge der Polygone bleiben gleich (Attribute passen weiterhin).

    :param geoms:       Geometrien
    :type geoms:        list of shapely.geometry.base.BaseGeometry
    :param perimeter:           Perimeter; None = Eingabe unverändert
    :type perimeter:            shapely.geometry.Polygon
    :param distance:            maximale Lückenbreite in m
    :type distance:             float
    :param only_at_perimeter:   nur Lücken, die den Perimeterrand berühren; Lücken zwischen
                                Polygonen schliesst :func:`close_gaps` (Standard: True)
    :type only_at_perimeter:    bool

    :return:                    Polygone in der ursprünglichen Reihenfolge
    :rtype:                     list of shapely.geometry.Polygon
    """
    if not geoms or perimeter is None or not distance:
        return list(geoms)

    covered = make_valid(dissolve_geoms(geoms))
    void = make_valid(perimeter.difference(covered))
    if void.is_empty:
        return list(geoms)

    slivers = [s for s in split_into_parts(make_valid(void.difference(morphological_open(void, distance))))
               if not s.is_empty and s.area > 0]

    if only_at_perimeter:
        edge = perimeter.boundary
        slivers = [s for s in slivers if s.intersection(edge).length > 0]
    if not slivers:
        return list(geoms)

    out = list(geoms)
    tree = _sliver_index(list(geoms))

    for sliver in slivers:
        candidates: Sequence[int]
        if tree is not None:
            candidates = [int(i) for i in tree.query(sliver)]
        else:
            candidates = range(len(geoms))

        best_i, best_len = None, 0.0
        for i in candidates:
            shared = sliver.intersection(geoms[i])
            if not shared.is_empty and shared.length > best_len:
                best_i, best_len = i, shared.length
        if best_i is not None:
            out[best_i] = make_valid(unary_union([out[best_i], sliver]))

    return out
