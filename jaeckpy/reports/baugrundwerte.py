"""
baugrundwerte.py
=================
Three-step workflow:

  1. Extract labels + depth ranges of geological units (done in
     borehole_to_docx.py's parse_layer_boundaries, per borehole)
  2. Extract N10 profile + material description per unit, across all
     boreholes (done in borehole_to_docx.py's aggregate_layers_by_category)
  3. For each geologic unit, synthesise ONE row of Baugrundwerte from the
     pooled material + N10 evidence. Only split into multiple rows when
     genuinely different materials with different N10 levels are observed
     within the same unit (e.g. Leimbachstrasse Schotter: 'vorw. sandig'
     vs 'vorw. kiesig' sub-zones, each with their own depth range and
     Rammwiderstand).

künstliche Auffüllungen / Oberflächenschichten is matched against
historical project data (HISTORICAL_AUFFUELLUNGEN) instead of the static
template — this category is too materially diverse for one generic row.
Every other unit is matched against TEMPLATE_TABLE.
"""

import re
import difflib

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
    label_norm = layer_label.lower().strip()
    if label_norm in AUFFUELLUNGEN_LABELS:
        return True
    parts = [p.strip() for p in re.split(r'[/,]', label_norm)]
    return any(p in AUFFUELLUNGEN_LABELS for p in parts)


def match_historical_auffuellungen(material_desc: str):
    desc_norm = material_desc.lower().strip()
    best = (None, 0.0)
    for row in HISTORICAL_AUFFUELLUNGEN:
        s = difflib.SequenceMatcher(None, desc_norm, row['desc'].lower()).ratio()
        if s > best[1]:
            best = (row, s)
    return best


# ─── TEMPLATE CATEGORY / ROW MATCHING ────────────────────────────────────────

def match_category(layer_label: str):
    """Map a Rammdiagramm layer label to a template category (for value
    lookup only — the layer_label itself remains the displayed category)."""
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


def match_row(material_desc: str, category: str, lagerungsdichte: str = None):
    """
    Best-matching row for material_desc WITHIN `category` (if known).
    If category is None, search the entire template.
    Never crosses into other categories once one is identified from the
    layer label — the label is the authoritative signal for which
    category applies; description text only picks the row within it.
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

def format_value(extr_mean):
    """Format a (extreme, mean) tuple as '(Xextr) Xm', matching the template."""
    if extr_mean is None:
        return None
    if isinstance(extr_mean, str):
        return extr_mean
    extr, mean = extr_mean
    if extr == mean:
        return mean
    return f'({extr}) {mean}'


# ─── MAIN ENTRY POINT (Step 3: synthesise one row) ──────────────────────────

def estimate_baugrundwerte(layer_label: str, material_desc: str,
                            n10_mean: float = None):
    """
    Synthesise ONE Tabelle 2 row for a geologic unit (or material
    sub-group within it), given:
      - layer_label : the unit's name as it appears in the Rammdiagramm
                       (always shown verbatim as the category heading)
      - material_desc : the representative observed material description
                         for this unit/sub-group (shown verbatim in the
                         Bodenbeschreibung column)
      - n10_mean : the pooled mean N10 across all boreholes' coverage of
                   this unit/sub-group (used only to pick the right
                   density-split row when a category has one, e.g.
                   Moräne aufgelockert vs dicht gelagert)

    künstliche Auffüllungen / Oberflächenschichten matches against
    historical project data; every other unit matches against the
    static template. Returns None if material_desc is empty.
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
