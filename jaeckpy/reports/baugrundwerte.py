"""
Baugrundwerte (Tabelle 2) schätzen: pro Schicht und Materialgruppe eine Zeile aus der
Vorlage (Untergrund_vorlage.docx) bzw. aus früheren Projekten.

Ablauf:

1.  Schichten und Tiefen pro Sondierung lesen (``borehole_to_docx.parse_layer_boundaries``).
2.  N10-Profile und Materialbeschreibungen pro Schicht über alle Sondierungen sammeln
    (``borehole_to_docx.aggregate_layers_by_category``).
3.  Pro Schicht eine Zeile Baugrundwerte bestimmen. Mehrere Zeilen nur, wenn innerhalb der
    Schicht deutlich verschiedene Materialien mit verschiedenem N10 vorkommen.

Künstliche Auffüllungen / Oberflächenschichten werden mit Daten früherer Projekte
verglichen (``HISTORICAL_AUFFUELLUNGEN``), alle anderen Schichten mit der Vorlage
(``TEMPLATE_TABLE``).
"""

# Standard libraries
import difflib
import re
from typing import Any, Dict, Optional, Tuple

# Local libraries
from .template_table import TEMPLATE_TABLE, CATEGORY_SYNONYMS
from .historical_auffuellungen import HISTORICAL_AUFFUELLUNGEN


# ─── LAGERUNGSDICHTE FROM N10 (Jäckli reference chart, 12.09.2024) ──────────

LAGERUNGSDICHTE_THRESHOLDS = [
    (0,   3,  "sehr locker"),
    (3,   7,  "locker"),
    (7,  31,  "mitteldicht"),
    (31, 49,  "dicht"),
    (49, 999, "sehr dicht"),
]


def n10_to_lagerungsdichte(n10_mean: float) -> str:
    """
    Leitet die Lagerungsdichte aus dem mittleren N10 ab.

    :param n10_mean:    mittleres N10
    :type n10_mean:     float

    :return:            Lagerungsdichte, z.B. "locker" oder "dicht"
    :rtype:             str
    """
    for lo, hi, label in LAGERUNGSDICHTE_THRESHOLDS:
        if lo <= n10_mean < hi:
            return label
    return "sehr dicht"


# ─── AUFFÜLLUNGEN EXCEPTION ──────────────────────────────────────────────────

AUFFUELLUNGEN_LABELS = {
    "künstliche auffüllungen", "künstliche auffüllungen / oberflächenschichten",
    "oberflächenschichten", "künstliche auffüllungen / gehängeablagerungen",
    "gehängeablagerungen",
}


def is_auffuellungen_label(layer_label: str) -> bool:
    """
    Prüft, ob eine Schicht zu den künstlichen Auffüllungen / Oberflächenschichten gehört.

    :param layer_label: Schichtname
    :type layer_label:  str

    :return:            True für Auffüllungen
    :rtype:             bool
    """
    label_norm = layer_label.lower().strip()
    if label_norm in AUFFUELLUNGEN_LABELS:
        return True
    parts = [p.strip() for p in re.split(r'[/,]', label_norm)]
    return any(p in AUFFUELLUNGEN_LABELS for p in parts)


def match_historical_auffuellungen(material_desc: str) -> Tuple[Optional[Dict[str, Any]], float]:
    """
    Sucht die ähnlichste Auffüllung in früheren Projekten.

    :param material_desc:   Materialbeschreibung
    :type material_desc:    str

    :return:                bester Eintrag und Ähnlichkeit (0-1)
    :rtype:                 tuple of (dict, float)
    """
    desc_norm = material_desc.lower().strip()
    best = (None, 0.0)
    for row in HISTORICAL_AUFFUELLUNGEN:
        s = difflib.SequenceMatcher(None, desc_norm, row['desc'].lower()).ratio()
        if s > best[1]:
            best = (row, s)
    return best


# ─── TEMPLATE CATEGORY / ROW MATCHING ────────────────────────────────────────

def match_category(layer_label: str) -> Optional[str]:
    """
    Ordnet einen Schichtnamen aus dem Rammdiagramm einer Kategorie der Vorlage zu (nur für
    das Nachschlagen der Werte; angezeigt wird weiterhin der Schichtname).

    :param layer_label: Schichtname
    :type layer_label:  str

    :return:            Kategorie der Vorlage, oder None
    :rtype:             str
    """
    label_norm = layer_label.lower().strip()
    if label_norm in CATEGORY_SYNONYMS:
        return CATEGORY_SYNONYMS[label_norm]
    for part in re.split(r'[/,]', label_norm):
        part = part.strip()
        if part in CATEGORY_SYNONYMS:
            return CATEGORY_SYNONYMS[part]
    close = difflib.get_close_matches(label_norm, CATEGORY_SYNONYMS.keys(), n=1, cutoff=0.6)
    if close:
        return CATEGORY_SYNONYMS[close[0]]
    return None


def match_row(
        material_desc: str,
        category: Optional[str],
        lagerungsdichte: Optional[str] = None,
    ) -> Tuple[Optional[Dict[str, Any]], float]:
    """
    Sucht die passendste Zeile der Vorlage für eine Materialbeschreibung, nur innerhalb der
    Kategorie (der Schichtname bestimmt die Kategorie, die Beschreibung nur die Zeile).

    :param material_desc:   Materialbeschreibung
    :type material_desc:    str
    :param category:        Kategorie; None = ganze Vorlage durchsuchen
    :type category:         str
    :param lagerungsdichte: Lagerungsdichte, wählt bei Kategorien mit Unterteilung die Zeile
                            (Standard: None)
    :type lagerungsdichte:  str

    :return:                beste Zeile und Ähnlichkeit (0-1)
    :rtype:                 tuple of (dict, float)
    """
    desc_norm = material_desc.lower().strip()

    def score(row_desc):
        return difflib.SequenceMatcher(None, desc_norm, row_desc.lower()).ratio()

    def rows_for(cat):
        rows = TEMPLATE_TABLE.get(cat, [])
        tagged = [r for r in rows if r.get('lagerungsdichte')]
        if tagged and lagerungsdichte:
            matches = [r for r in tagged if lagerungsdichte in r['lagerungsdichte']]
            if matches:
                return matches
        return rows

    search_space = [category] if category else list(TEMPLATE_TABLE.keys())
    best = (None, None, 0.0)
    for cat in search_space:
        for row in rows_for(cat):
            s = score(row['desc'])
            if s > best[2]:
                best = (cat, row, s)
    return best


# ─── VALUE FORMATTING ─────────────────────────────────────────────────────────

def format_value(extr_mean: Optional[Tuple[Any, Any]]) -> Optional[str]:
    """
    Formatiert ein Paar (Extremwert, Mittelwert) wie in der Vorlage als "(Xextr) Xm".

    :param extr_mean:   (Extremwert, Mittelwert), oder None
    :type extr_mean:    tuple

    :return:            Text, oder None
    :rtype:             str
    """
    if extr_mean is None:
        return None
    if isinstance(extr_mean, str):
        return extr_mean
    extr, mean = extr_mean
    if extr == mean:
        return mean
    return f'({extr}) {mean}'


# ─── MAIN ENTRY POINT (Step 3: synthesise one row) ──────────────────────────

def estimate_baugrundwerte(
        layer_label: str,
        material_desc: str,
        n10_mean: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
    """
    Bestimmt eine Zeile von Tabelle 2 für eine Schicht (oder eine Materialgruppe davon).

    :param layer_label:     Schichtname wie im Rammdiagramm (wird als Kategorie angezeigt)
    :type layer_label:      str
    :param material_desc:   typische Materialbeschreibung (wird als Bodenbeschreibung angezeigt)
    :type material_desc:    str
    :param n10_mean:        mittleres N10 über alle Sondierungen; wählt bei Kategorien mit
                            Unterteilung nach Lagerungsdichte die Zeile (Standard: None)
    :type n10_mean:         float

    :return:                Zeile mit Kategorie, Beschreibung, Raumlast, Kohäsion, Reibungswinkel,
                            ME, ME' und Herkunft der Werte, oder None ohne Treffer
    :rtype:                 dict
    """
    if not material_desc or not material_desc.strip():
        return None

    lagerungsdichte = n10_to_lagerungsdichte(n10_mean) if n10_mean is not None else None

    if is_auffuellungen_label(layer_label):
        row, score = match_historical_auffuellungen(material_desc)
        source = row.get('source', 'historical') if row else None
    else:
        category = match_category(layer_label)
        cat, row, score = match_row(material_desc, category, lagerungsdichte)
        source = f'template:{cat}' if row else None

    if row is None:
        return None

    return {
        'category': layer_label,
        'material_desc': material_desc,
        'matched_row_desc': row['desc'],
        'match_source': source,
        'match_score': round(score, 2),
        'lagerungsdichte': lagerungsdichte,
        'n10_mean': round(n10_mean, 1) if n10_mean is not None else None,
        'raumlast': row.get('raumlast'),
        'kohaesion': format_value(row.get('kohaesion')),
        'phi': format_value(row.get('phi')),
        'me': format_value(row.get('me')),
        'me_prime': format_value(row.get('me_prime')),
        'note': row.get('note'),
    }
