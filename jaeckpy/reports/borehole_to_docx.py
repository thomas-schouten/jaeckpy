#!/usr/bin/env python3
"""
Bohrprofile (PDF) -> Word-Bericht: liest Rammsondierungen/Rammkernbohrungen aus den PDFs,
prüft die Daten auf Plausibilität und füllt eine Word-Vorlage (Ausgeführte Arbeiten,
Tabelle 1, Untergrundverhältnisse, Tabelle 2 Baugrundwerte).

Aus Python::

    from jaeckpy.reports.borehole_to_docx import create_report
    create_report("Vorlage.docx", ["RS_1.pdf", "RS_2.pdf"], "Bericht.docx")

Als Kommandozeile::

    python -m jaeckpy.reports.borehole_to_docx --template Vorlage.docx --pdfs RS_1.pdf RS_2.pdf --output Bericht.docx
"""
# Standard libraries
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Third-party libraries
import pdfplumber

# Local libraries
from .docx_io import pack_docx, unpack_docx

# ─── PDF PARSING ──────────────────────────────────────────────────────────────

def find_nearby_date(
        lines: Sequence[str],
        idx: int,
        window: int = 4,
    ) -> str:
    """
    Sucht ein Datum (TT.MM.JJJJ) in den Zeilen um `idx`.

    :param lines:   Textzeilen
    :type lines:    list of str
    :param idx:     Zeile, um die gesucht wird
    :type idx:      int
    :param window:  Anzahl Zeilen davor und danach (Standard: 4)
    :type window:   int

    :return:        Datum oder ""
    :rtype:         str
    """
    for j in range(max(0, idx-window), min(len(lines), idx+window+1)):
        m = re.match(r'^(\d{2}\.\d{2}\.\d{4})$', lines[j].strip())
        if m: return m.group(1)
        m = re.match(r'^(\d{2}\.\d{2}\.\d{4})\s', lines[j])
        if m: return m.group(1)
    return ''

def parse_pdf(path: str) -> Dict[str, Any]:
    """
    Liest eine Sondierung aus einem Bohrprofil-PDF: Nummer, Datum, Koordinaten, Terrainkote,
    Sondierart (R/RKB/Piezometer), Tiefen, Wasserspiegel, Schichtgrenzen und N10-Profil.

    :param path:    PDF
    :type path:     str

    :return:        Daten der Sondierung
    :rtype:         dict
    """
    with pdfplumber.open(path) as pdf:
        text = pdf.pages[0].extract_text()
    lines = text.splitlines()
    bh = {}

    for l in lines:
        m = re.search(r'Rammsondierung Nr\.\s*(\S+)', l)
        if m: bh['nr'] = m.group(1)
        m = re.search(r'Ausführungsdatum:\s*(\S+)', l)
        if m: bh['execution_date'] = m.group(1)
        m = re.search(r'Kote OK Terrain:\s*([\d.]+)', l)
        if m: bh['terrain_kote'] = float(m.group(1))
        m = re.search(r'Koordinaten:\s*([\d ]+/[\d ]+)', l)
        if m: bh['koordinaten'] = m.group(1).strip()
        m = re.search(r'Kote OK Rohr:\s*([\d.]+)', l)
        if m: bh['piezometer_ok_kote'] = float(m.group(1))
        m = re.search(r'ø\s*(\d[^\s"]*")', l)
        if m: bh['piezometer_durchmesser'] = m.group(1)

    terrain = bh.get('terrain_kote', 0)
    has_rkb  = ('vorgebohrt' in text or
                bool(re.search(r'Tiefen\s+Bohrung\s+Rammdiagramm', text)))
    pok = re.search(r'Kote OK Rohr:\s*([\d.]+)', text)
    has_piez = bool(pok)
    arten = ['R']
    if has_rkb:  arten.append('RKB')
    if has_piez: arten.append('P**)')
    bh['sondierart'] = arten

    diagram_start = next((i for i,l in enumerate(lines)
                          if re.match(r'^10\s+20\s+30', l)), None)
    desc_start = next((i for i,l in enumerate(lines)
                       if re.match(r'^\d+\.\d+\s*-\s*\d+\.\d+\s*m\s', l)), None)
    if desc_start is None:
        desc_start = next((i for i,l in enumerate(lines)
                           if 'Angaben zur Rammsondierung' in l), None)
    diagram_lines = lines[(diagram_start or 0)+1:(desc_start or len(lines))]

    desc_depths = set()
    for l in lines:
        m = re.match(r'^([\d.]+)\s*-\s*[\d.]+\s*m\s', l)
        if m: desc_depths.add(float(m.group(1)))

    small_floats = []
    for l in diagram_lines:
        s = l.strip()
        if re.match(r'^[\d]+\.[\d]+$', s):
            v = float(s)
            if 0.1 < v < 20 and v not in desc_depths:
                small_floats.append(v)

    unique_d = sorted(set(small_floats))
    assigned = []
    for a in arten:
        if a == 'R':
            assigned.append(max(unique_d) if unique_d else 0)
        elif a == 'RKB':
            assigned.append(unique_d[-2] if len(unique_d) >= 2 else (unique_d[-1] if unique_d else 0))
        elif a.startswith('P'):
            assigned.append(unique_d[-2] if len(unique_d) >= 2 else (unique_d[-1] if unique_d else 0))
    bh['sondiertiefen'] = assigned

    wsps = []
    for i, l in enumerate(lines):
        m = re.match(r'^([\d]+\.[\d]+)\s+m u\.T\.$', l.strip())
        if m:
            tiefe = float(m.group(1))
            kote  = round(terrain - tiefe, 2) if terrain else None
            datum = find_nearby_date(lines, i)
            wsps.append({'tiefe': f'{tiefe:.2f}',
                         'kote':  f'{kote:.2f}' if kote else '',
                         'datum': datum})
    m = re.search(r'trocken bis ([\d.]+)\s*m u\.T\.\s*am\s*([\d.]+)', text)
    if m:
        t = float(m.group(1))
        wsps.append({'tiefe': f'> {t}',
                     'kote':  f'> {round(terrain-t,2)}' if terrain else '',
                     'datum': m.group(2), 'dry': True})
    bh['wasserspiegel'] = wsps
    bh['piezometer'] = 'P' if has_piez else None

    # ── Layer labels + boundaries (for Baugrundwerte / Tabelle 2) ────────────
    bh['layers'] = parse_layer_boundaries(lines, terrain)

    # ── N10 (Schlagzahl) profile, for Lagerungsdichte estimation ─────────────
    try:
        from .pdf_n10_extraction import extract_n10_profile
        with pdfplumber.open(path) as pdf:
            bh['n10_profile'] = extract_n10_profile(pdf.pages[0])
    except Exception:
        bh['n10_profile'] = None

    return bh


# Known layer-name labels as they appear in Rammdiagramme (standalone lines,
# no numbers, often followed/preceded by a kote number on its own line)
_LAYER_LABEL_PATTERNS = [
    r'künstliche Auffüllungen(?:\s*/\s*\S[\w\säöüÄÖÜ.-]*)?',
    r'Oberflächenschichten',
    r'Gehängeablagerungen',
    r'Schwemmsedimente',
    r'verschwemmte Moräne',
    r'Moräne(?:\s*/\s*\S[\w\säöüÄÖÜ.-]*)?',
    r'verwitterte Molasse',
    r'unverwitterte Molasse',
    r'mutmassliche unverwitterte Molasse',
    r'Bachschutt',
    r'Nacheiszeitliche Seeablagerungen',
]
_LAYER_LABEL_RE = re.compile('|'.join(f'(?:{p})' for p in _LAYER_LABEL_PATTERNS))


def parse_layer_boundaries(
        lines: Sequence[str],
        terrain_kote: Optional[float],
    ) -> List[Dict[str, Any]]:
    """
    Liest die Schichten aus dem Text eines Rammdiagramms. Schichtnamen (z.B. "Moräne") stehen
    auf eigenen Zeilen; Schichtgrenzen als Kote und/oder Tiefe, allein oder am Ende einer Zeile
    mit anderen Angaben (z.B. "Wsp. 435.3").

    :param lines:           Textzeilen der Seite
    :type lines:            list of str
    :param terrain_kote:    Terrainkote in m ü.M.
    :type terrain_kote:     float

    :return:                pro Schicht: label, top_depth, bottom_depth, material_desc
    :rtype:                 list of dict
    """
    # Layer label lines, in order, deduplicated consecutive repeats
    label_lines = []
    for i, l in enumerate(lines):
        s = l.strip()
        m = _LAYER_LABEL_RE.search(s)
        if m and len(s) < 80:
            label = m.group(0).strip()
            if not label_lines or label_lines[-1][1] != label:
                label_lines.append((i, label))

    if not label_lines:
        return []

    # Scan EVERY line for a kote (3-digit-dot-1-digit, e.g. 435.3) and/or a
    # bare depth value (1-2 digit-dot-1-digit, e.g. 4.7), even if mixed
    # with other text on the same line. Build a flat ordered list of
    # boundary markers with their line index.
    kote_markers = []   # (line_idx, kote_value)
    depth_markers = []  # (line_idx, depth_value)
    for i, l in enumerate(lines):
        s = l.strip()
        # kote: 3-digit integer part + 1 decimal (e.g. 435.3, 433.1) —
        # may be preceded by other tokens on the same line
        for m in re.finditer(r'(?<!\d)(\d{3}\.\d)(?!\d)', s):
            kote_markers.append((i, float(m.group(1))))
        # bare depth: 1-2 digit integer part + 1 decimal (e.g. 2.9, 4.7,
        # 9.0) standing alone as the ENTIRE remaining content after
        # stripping a leading date/word — depths are always < 100
        for m in re.finditer(r'(?<!\d)(\d{1,2}\.\d)(?!\d)', s):
            v = float(m.group(1))
            if v < 100:
                depth_markers.append((i, v))

    # Material descriptions: 'X.X - Y.Y m ...' lines
    descs = []
    i = 0
    while i < len(lines):
        m = re.match(r'^([\d.]+)\s*-\s*([\d.]+)\s*m\s+(.+)', lines[i])
        if m:
            desc = m.group(3)
            j = i + 1
            while (j < len(lines) and lines[j].strip()
                   and not re.match(r'^[\d.]+\s*-\s*[\d.]+\s*m', lines[j])
                   and not re.match(r'^(Angaben|Wsp\.|Wasserstand|Gestängereibung)', lines[j])):
                desc += ' ' + lines[j].strip()
                j += 1
            descs.append((float(m.group(1)), float(m.group(2)), desc))
            i = j
        else:
            i += 1

    # For each label, find the boundary depth right after it (the next
    # depth_marker with a line index >= the label's, within a small
    # window) — this is the DEPTH AT WHICH THAT LAYER ENDS (transitions
    # to the next layer below it).
    def depth_after(idx, window=6):
        candidates = [(j, v) for j, v in depth_markers if idx <= j <= idx + window]
        if candidates:
            return min(candidates, key=lambda c: c[0])[1]
        return None

    layers = []
    for k, (idx, label) in enumerate(label_lines):
        layers.append({'label': label, 'idx': idx})

    # top_depth: first layer always starts at 0; each subsequent layer's
    # top = the previous layer's bottom (the boundary depth found near
    # the END of the previous layer's label region, i.e. just before the
    # next label starts)
    layers[0]['top_depth'] = 0.0
    for k in range(len(layers) - 1):
        # boundary depth = a depth_marker between this label and the next
        lo_idx, hi_idx = layers[k]['idx'], layers[k+1]['idx']
        candidates = [v for j, v in depth_markers if lo_idx <= j <= hi_idx]
        boundary = candidates[-1] if candidates else None
        layers[k]['bottom_depth'] = boundary
        layers[k+1]['top_depth'] = boundary

    # Last layer's bottom: caller fills with the borehole's max sondiertiefe
    layers[-1]['bottom_depth'] = None

    # Attach the best-overlapping material description to each layer
    result = []
    for lyr in layers:
        d0 = lyr.get('top_depth')
        d1 = lyr.get('bottom_depth')
        best_desc = None
        if d0 is not None:
            for md0, md1, desc in descs:
                lo = max(d0, md0)
                hi = min(d1, md1) if d1 is not None else md1
                if hi > lo:
                    best_desc = desc
                    break
        result.append({
            'label': lyr['label'],
            'top_depth': d0,
            'bottom_depth': d1,
            'material_desc': best_desc,
        })
    return result


def parse_all_pdfs(pdf_paths: Sequence[str]) -> Dict[str, Any]:
    """
    Liest alle Bohrprofil-PDFs und fasst sie zusammen (Anzahl, Tiefenbereiche, Rammgerät, Daten, ...).

    :param pdf_paths:   PDFs
    :type pdf_paths:    list of str

    :return:            {"per_borehole": [...], "global": {...}}
    :rtype:             dict
    """
    boreholes = [parse_pdf(p) for p in sorted(pdf_paths)]
    n_r   = sum(1 for bh in boreholes if 'R'   in bh['sondierart'])
    n_rkb = sum(1 for bh in boreholes if 'RKB' in bh['sondierart'])

    r_depths   = [d for bh in boreholes
                  for a, d in zip(bh['sondierart'], bh['sondiertiefen']) if a == 'R']
    rkb_depths = [d for bh in boreholes
                  for a, d in zip(bh['sondierart'], bh['sondiertiefen']) if a == 'RKB']

    def rng(vals):
        if not vals: return '…'
        mn, mx = min(vals), max(vals)
        return f'{mn}–{mx}' if mn != mx else str(mn)

    with pdfplumber.open(sorted(pdf_paths)[0]) as pdf:
        sample = pdf.pages[0].extract_text()
    ramm  = int(re.search(r'Rammgewicht\s+(\d+)\s*kg',       sample).group(1)) if re.search(r'Rammgewicht\s+(\d+)',       sample) else 45
    fall  = int(re.search(r'Fallhöhe\s+(\d+)\s*cm',          sample).group(1)) if re.search(r'Fallhöhe\s+(\d+)',          sample) else 20
    spitz = int(re.search(r'Spitzenquerschnitt\s+(\d+)\s*cm', sample).group(1)) if re.search(r'Spitzenquerschnitt\s+(\d+)',sample) else 10

    dates = sorted(set(bh['execution_date'] for bh in boreholes if bh.get('execution_date')))
    piez_bh = next((bh for bh in boreholes if bh.get('piezometer')), None)

    g = {
        'n_rammsondierungen':      n_r,
        'n_rammkernbohrungen':     n_rkb,
        'ramm_gewicht_kg':         ramm,
        'fallhoehe_cm':            fall,
        'spitzenquerschnitt_cm2':  spitz,
        'sondiertiefen_range':     rng(r_depths),
        'rammkernbohrungen_range': rng(rkb_depths) if rkb_depths else None,
        'piezometer_nr':           piez_bh['nr']                    if piez_bh else None,
        'piezometer_durchmesser':  piez_bh.get('piezometer_durchmesser') if piez_bh else None,
        'kontrolle_datum':         dates[-1] if dates else '…',
        'nachkontrolle_datum':     None,
        'referenzpunkt':           '…',
        'referenzpunkt_kote':      '…',
        'referenzpunkt_strasse':   '…',
    }
    return {'per_borehole': boreholes, 'global': g}


# ─── PLAUSIBILITY CHECKS ──────────────────────────────────────────────────────

def check_plausibility(data: Dict[str, Any]) -> Tuple[bool, List[str], List[str]]:
    """
    Prüft die gelesenen Daten auf Vollständigkeit und Plausibilität (Terrainkote, Sondierart,
    Tiefen, Wasserspiegel, ...).

:param data:        geparste Daten (aus :func:`parse_all_pdfs`)
:type data:         dict

    :return:            (alles in Ordnung, Fehler, Warnungen)
    :rtype:             tuple of (bool, list of str, list of str)
    """
    errors, warnings = [], []
    boreholes = data['per_borehole']
    g = data['global']

    for bh in boreholes:
        nr      = bh.get('nr', '?')
        terrain = bh.get('terrain_kote')
        arten   = bh.get('sondierart', [])
        tiefen  = bh.get('sondiertiefen', [])
        wsps    = bh.get('wasserspiegel', [])

        if terrain is None:
            errors.append(f'[{nr}] Terrainhöhe not found')
        if not arten:
            errors.append(f'[{nr}] No Sondierart detected')
        if not tiefen:
            errors.append(f'[{nr}] No Sondiertiefen found')
        elif len(tiefen) != len(arten):
            errors.append(f'[{nr}] {len(arten)} Sondierarten but {len(tiefen)} depths')
        if not wsps:
            warnings.append(f'[{nr}] No water level entry found')
        if terrain is not None and not (200 < terrain < 2500):
            errors.append(f'[{nr}] Terrainhöhe {terrain} outside 200–2500 m ü.M.')
        for t in tiefen:
            if not (0 < t < 100):
                errors.append(f'[{nr}] Sondiertiefe {t} m outside 0–100 m')

        for wsp in wsps:
            if wsp.get('dry'): continue
            try:
                tiefe_val = float(str(wsp['tiefe']).lstrip('>').strip())
                kote_val  = float(str(wsp['kote']).lstrip('>').strip())
                if terrain is not None:
                    expected = round(terrain - tiefe_val, 2)
                    if abs(kote_val - expected) > 0.05:
                        errors.append(f'[{nr}] Water level kote mismatch: '
                                      f'{terrain}−{tiefe_val}={expected}, got {kote_val}')
                    if tiefen and kote_val < terrain - max(tiefen) - 0.05:
                        errors.append(f'[{nr}] Water level below borehole bottom')
            except (ValueError, TypeError):
                pass

        if bh.get('piezometer'):
            ok_kote = bh.get('piezometer_ok_kote')
            if ok_kote is None:
                errors.append(f'[{nr}] P in Sondierart but no Piezometer OK Kote found')
            elif terrain is not None:
                diff = ok_kote - terrain
                if diff > 2.0:
                    errors.append(f'[{nr}] Piezometer OK Kote {ok_kote} is {diff:.2f} m '
                                  f'above terrain {terrain} — likely parsing error (>2 m)')
                elif diff > 0.05:
                    warnings.append(f'[{nr}] Piezometer OK Kote {ok_kote} is {diff:.2f} m '
                                    f'above terrain {terrain} — pipe protrudes above ground (normal if <1 m)')
                if tiefen and ok_kote < terrain - max(tiefen) - 0.05:
                    errors.append(f'[{nr}] Piezometer OK Kote below borehole bottom')
            if not bh.get('piezometer_durchmesser'):
                warnings.append(f'[{nr}] Piezometer detected but diameter not parsed')

    terrains = [bh['terrain_kote'] for bh in boreholes if bh.get('terrain_kote')]
    if len(terrains) > 1:
        spread = max(terrains) - min(terrains)
        if spread > 10:
            warnings.append(f'Terrainhöhen spread {spread:.1f} m ({min(terrains)}–{max(terrains)})')

    wsp_kotes = []
    for bh in boreholes:
        for wsp in bh.get('wasserspiegel', []):
            if not wsp.get('dry'):
                try: wsp_kotes.append(float(str(wsp['kote']).lstrip('>')))
                except: pass
    if len(wsp_kotes) > 1:
        spread = max(wsp_kotes) - min(wsp_kotes)
        if spread > 2.0:
            warnings.append(f'Water level kotes spread {spread:.2f} m '
                            f'({min(wsp_kotes):.2f}–{max(wsp_kotes):.2f} m ü.M.)')

    from datetime import datetime
    dates = []
    for bh in boreholes:
        try: dates.append(datetime.strptime(bh.get('execution_date',''), '%d.%m.%Y'))
        except: pass
    if len(dates) > 1 and (max(dates)-min(dates)).days > 14:
        warnings.append(f'Execution dates span {(max(dates)-min(dates)).days} days')

    actual_r   = sum(1 for bh in boreholes if 'R'   in bh['sondierart'])
    actual_rkb = sum(1 for bh in boreholes if 'RKB' in bh['sondierart'])
    if g.get('n_rammsondierungen') != actual_r:
        errors.append(f'n_rammsondierungen={g["n_rammsondierungen"]} but counted {actual_r}')
    if g.get('n_rammkernbohrungen') != actual_rkb:
        errors.append(f'n_rammkernbohrungen={g["n_rammkernbohrungen"]} but counted {actual_rkb}')

    return len(errors) == 0, errors, warnings


def print_check_report(
        ok: bool,
        errors: Sequence[str],
        warnings: Sequence[str],
    ) -> None:
    """
    Gibt das Resultat von :func:`check_plausibility` aus.

    :param ok:          alles in Ordnung
    :type ok:           bool
    :param errors:      Fehler
    :type errors:       list of str
    :param warnings:    Warnungen
    :type warnings:     list of str
    """
    print('\n' + '─'*60)
    print('PLAUSIBILITY CHECK')
    print('─'*60)
    if not errors and not warnings:
        print('  ✓ All checks passed')
    for w in warnings: print(f'  ⚠  {w}')
    for e in errors:   print(f'  ✗  {e}')
    print('─'*60)
    print(f'  Result: {"OK" if ok else "FAILED"} '
          f'({len(errors)} error(s), {len(warnings)} warning(s))')
    print('─'*60 + '\n')


# ─── XML HELPERS ──────────────────────────────────────────────────────────────

def esc(s: Any) -> str:
    """Maskiert Text für XML (&, <, >, ")."""
    return str(s).replace('&','&amp;').replace('<','&lt;').replace('>','&gt;').replace('"','&quot;')

def xrun(
        text: str,
        italic: bool = False,
        bold: bool = False,
        small: bool = False,
    ) -> str:
    """
    Erstellt einen Word-Textabschnitt (w:r) als XML.

    :param text:    Text
    :type text:     str
    :param italic:  kursiv (Standard: False)
    :type italic:   bool
    :param bold:    fett (Standard: False)
    :type bold:     bool
    :param small:   kleine Schrift, 9.5 pt (Standard: False)
    :type small:    bool

    :return:        XML
    :rtype:         str
    """
    rpr = ['<w:color w:val="000000"/>']
    if italic: rpr.append('<w:i/>')
    if bold:   rpr.append('<w:b/>')
    if small:  rpr += ['<w:sz w:val="19"/>', '<w:szCs w:val="19"/>']
    sp = ' xml:space="preserve"' if text != text.strip() or '\t' in text else ''
    return f'<w:r><w:rPr>{"".join(rpr)}</w:rPr><w:t{sp}>{esc(text)}</w:t></w:r>'

def bullet_14(runs: str) -> str:
    """Aufzählungspunkt für Abschnitt 1.4 "Ausgeführte Arbeiten" (XML)."""
    return (f'    <w:p>\n'
            f'      <w:pPr><w:pStyle w:val="Aufzhlung"/>'
            f'<w:tabs><w:tab w:val="num" w:pos="425"/></w:tabs>'
            f'<w:jc w:val="left"/>'
            f'<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
            f'      {"".join(runs)}\n    </w:p>\n')


# ─── SECTION 1.4 BULLETS ──────────────────────────────────────────────────────

def build_14_bullets(data: Dict[str, Any]) -> str:
    """
    Erstellt die Aufzählung für Abschnitt 1.4 "Ausgeführte Arbeiten" (XML).

:param data:        geparste Daten (aus :func:`parse_all_pdfs`)
:type data:         dict

    :return:            XML
    :rtype:             str
    """
    g = data['global']
    out = []

    out.append(f'    <w:p><w:pPr><w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
               f'      {xrun("Zur Abklärung der Baugrundverhältnisse wurden folgende Feldarbeiten durchgeführt:")}\n'
               f'    </w:p>\n')

    n_r   = g['n_rammsondierungen']
    n_rkb = g.get('n_rammkernbohrungen', 0)
    out.append(bullet_14([xrun(
        f'{n_r} Rammsondierung{"en" if n_r != 1 else ""} mit Bestimmung des dynamischen '
        f'Rammwiderstandes, Ramm-gewicht {g["ramm_gewicht_kg"]} kg, '
        f'Fallhöhe {g["fallhoehe_cm"]} cm, '
        f'Spitzenquerschnitt {g["spitzenquerschnitt_cm2"]} cm\u00b2, '
        f'Sondiertiefen {g["sondiertiefen_range"]} m,')]))

    if n_rkb:
        out.append(bullet_14([xrun(
            f'{n_rkb} Rammkernbohrung{"en" if n_rkb != 1 else ""} mit fortlaufender Entnahme '
            f'und Bestimmung des Bohrgutes, Sondiertiefen {g["rammkernbohrungen_range"]} m,')]))

    if g.get('piezometer_nr'):
        out.append(bullet_14([xrun(
            f'Versetzen eines Piezometerrohres \u00f8 {g["piezometer_durchmesser"]} '
            f'in der Bohrung Nr. {g["piezometer_nr"]} '
            f'zur l\u00e4ngerfristigen Beobachtung der Wasserspiegellage,')]))

    out.append(bullet_14([xrun(
        f'Kontrolle der Sondierl\u00f6cher bez\u00fcglich Wasserspiegellage '
        f'w\u00e4hrend und nach Abschluss der Sondierarbeiten am {g["kontrolle_datum"]},')]))

    if g.get('piezometer_nr'):
        out.append(bullet_14([xrun(
            f'Nachkontrolle des Wasserspiegels im Piezometerrohr '
            f'Nr. {g["piezometer_nr"]} am \u2026,')]))

    rp    = g.get('referenzpunkt',         '\u2026')
    kote  = g.get('referenzpunkt_kote',    '\u2026')
    strasse = g.get('referenzpunkt_strasse', '\u2026')
    out.append(bullet_14([
        xrun(f'Einmessen und Nivellieren der Sondierstellen. '
             f'Als Ausgangspunkt f\u00fcr das Nivellement diente der '
             f'Polygonpunkt {rp} ({kote} m \u00fc.M.) an der {strasse} '),
        xrun('(Beilage\u00a01)', italic=True),
        xrun('.')
    ]))
    return ''.join(out)


# ─── TABELLE 1 ────────────────────────────────────────────────────────────────

def build_tabelle1(data: Dict[str, Any]) -> str:
    """
    Erstellt Tabelle 1 (Übersicht der Sondierungen) mit Titel und Fussnoten (XML).

:param data:        geparste Daten (aus :func:`parse_all_pdfs`)
:type data:         dict

    :return:            XML
    :rtype:             str
    """
    boreholes = data['per_borehole']

    caption = (f'    <w:p><w:pPr><w:pStyle w:val="Beschriftung"/>'
               f'<w:spacing w:line="220" w:lineRule="auto"/>'
               f'<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
               f'      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
               f'<w:t xml:space="preserve">Tabelle 1: </w:t>'
               f'<w:tab/><w:t>Sondierungen</w:t></w:r>\n    </w:p>\n')

    def hcell(runs_xml, w, vm='', gs='', top=True, bot=''):
        vm_xml = ('<w:vMerge w:val="restart"/>' if vm=='start' else
                  '<w:vMerge/>'                  if vm=='cont' else '')
        gs_xml = f'<w:gridSpan w:val="{gs}"/>' if gs else ''
        top_b  = '<w:top w:val="single" w:sz="6" w:space="0" w:color="auto"/>' if top else ''
        bot_b  = f'<w:bottom w:val="single" w:sz="{bot}" w:space="0" w:color="auto"/>' if bot else ''
        return (f'        <w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                f'{vm_xml}{gs_xml}'
                f'<w:tcBorders>{top_b}'
                f'<w:left w:val="single" w:sz="6" w:space="0" w:color="auto"/>'
                f'{bot_b}'
                f'<w:right w:val="single" w:sz="6" w:space="0" w:color="auto"/>'
                f'</w:tcBorders>'
                f'<w:shd w:val="clear" w:color="auto" w:fill="E6E6E6"/></w:tcPr>\n'
                f'          <w:p><w:pPr><w:pStyle w:val="TabellentextTitel"/>'
                f'<w:spacing w:line="220" w:lineRule="auto"/><w:jc w:val="center"/>'
                f'<w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
                f'</w:pPr>{runs_xml}</w:p>\n        </w:tc>\n')

    def ht(t):
        return (f'<w:r><w:rPr><w:color w:val="000000"/>'
                f'<w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
                f'<w:t>{esc(t)}</w:t></w:r>')
    def htbr(a, b):
        return (ht(a) +
                f'<w:r><w:rPr><w:color w:val="000000"/>'
                f'<w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
                f'<w:br/><w:t>{esc(b)}</w:t></w:r>')

    row1 = ('      <w:tr>\n'
            + hcell(ht('Sondierung'),           1174, vm='start')
            + hcell(ht('Terrain\u00adhöhe'),    1174, vm='start')
            + hcell(htbr('Sondierart,','Piezometerrohr'), 1175, vm='start')
            + hcell(ht('Sondiertiefe'),         1174, vm='start')
            + hcell(ht('Wasserspiegel'),        3525, gs='3')
            + '      </w:tr>\n')
    row2 = ('      <w:tr>\n'
            + hcell('', 1174, vm='cont')
            + hcell('', 1174, vm='cont')
            + hcell('', 1175, vm='cont')
            + hcell('', 1174, vm='cont')
            + hcell(ht('Tiefe'), 1175, top=False, bot='4')
            + hcell(ht('Kote'),  1175, top=False, bot='4')
            + hcell(ht('Datum'), 1175, top=False, bot='4')
            + '      </w:tr>\n')
    row3 = ('      <w:tr>\n'
            + hcell(ht('Nr.'),    1174, top=False, bot='6')
            + hcell(ht('m ü.M.'),1174, top=False, bot='6')
            + hcell(ht('*)'),     1175, top=False, bot='6')
            + hcell(ht('m'),      1174, top=False, bot='6')
            + hcell(ht('m u.T.'),1175, top=False, bot='6')
            + hcell(ht('m ü.M.'),1175, top=False, bot='6')
            + hcell(ht('\u2013'), 1175, top=False, bot='6')
            + '      </w:tr>\n')

    def dcell(paras, w, center=False, dec=None, ind=None):
        jc  = '<w:jc w:val="center"/>' if center else ''
        tab = f'<w:tabs><w:tab w:val="decimal" w:pos="{dec}"/></w:tabs>' if dec else ''
        ind_xml = f'<w:ind w:left="{ind}"/>' if ind else ''
        rows = ''
        for p in paras:
            val = (f'<w:r><w:rPr><w:color w:val="000000"/>'
                   f'<w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
                   f'<w:t>{esc(p)}</w:t></w:r>') if p else ''
            rows += (f'          <w:p><w:pPr><w:pStyle w:val="Tabellentext"/>'
                     f'{tab}<w:spacing w:line="220" w:lineRule="auto"/>'
                     f'{ind_xml}{jc}'
                     f'<w:rPr><w:color w:val="000000"/>'
                     f'<w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr></w:pPr>'
                     f'{val}</w:p>\n')
        return (f'        <w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                f'<w:tcBorders>'
                f'<w:top w:val="single" w:sz="6" w:space="0" w:color="auto"/>'
                f'<w:left w:val="single" w:sz="6" w:space="0" w:color="auto"/>'
                f'<w:bottom w:val="single" w:sz="6" w:space="0" w:color="auto"/>'
                f'<w:right w:val="single" w:sz="6" w:space="0" w:color="auto"/>'
                f'</w:tcBorders></w:tcPr>\n{rows}        </w:tc>\n')

    data_rows = ''
    for bh in boreholes:
        arten  = bh['sondierart']
        tiefen = [str(t) for t in bh['sondiertiefen']]
        wsps   = bh.get('wasserspiegel', [])
        n = max(len(arten), len(tiefen), len(wsps), 1)
        def pad(lst, n): return lst + [''] * (n - len(lst))
        arten_col  = pad(arten,  n)
        tiefen_col = pad(tiefen, n)
        tiefe_col  = pad([w.get('tiefe','') for w in wsps], n)
        kote_col   = pad([w.get('kote', '') for w in wsps], n)
        datum_col  = pad([w.get('datum','') for w in wsps], n)
        data_rows += ('      <w:tr>\n'
                      + dcell([bh['nr']],    1174, center=True, ind=71)
                      + dcell([str(bh['terrain_kote'])], 1174, dec=539, ind=72)
                      + dcell(arten_col,     1175, center=True, ind=72)
                      + dcell(tiefen_col,    1174, dec=497,     ind=72)
                      + dcell(tiefe_col,     1175, dec=426)
                      + dcell(kote_col,      1175, dec=497,     ind=72)
                      + dcell(datum_col,     1175, center=True, ind=72)
                      + '      </w:tr>\n')

    table = (f'    <w:tbl>\n'
             f'      <w:tblPr><w:tblW w:w="0" w:type="auto"/>'
             f'<w:tblInd w:w="992" w:type="dxa"/><w:tblLayout w:type="fixed"/>'
             f'<w:tblCellMar>'
             f'<w:left w:w="70" w:type="dxa"/><w:right w:w="70" w:type="dxa"/>'
             f'</w:tblCellMar>'
             f'<w:tblCaption w:val="Sondierungen"/></w:tblPr>\n'
             f'      <w:tblGrid>'
             f'<w:gridCol w:w="1174"/><w:gridCol w:w="1174"/>'
             f'<w:gridCol w:w="1175"/><w:gridCol w:w="1174"/>'
             f'<w:gridCol w:w="1175"/><w:gridCol w:w="1175"/>'
             f'<w:gridCol w:w="1175"/></w:tblGrid>\n'
             f'{row1}{row2}{row3}{data_rows}    </w:tbl>\n')

    def fnp(content):
        return (f'    <w:p><w:pPr><w:pStyle w:val="Tabellenfusstext"/>'
                f'<w:tabs>'
                f'<w:tab w:val="left" w:pos="1276"/>'
                f'<w:tab w:val="left" w:pos="1843"/>'
                f'<w:tab w:val="left" w:pos="2268"/>'
                f'</w:tabs>'
                f'<w:spacing w:line="220" w:lineRule="auto"/>'
                f'<w:ind w:left="993"/>'
                f'<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>'
                f'{content}</w:p>\n')
    def fr(t):
        sp = ' xml:space="preserve"' if t == '\t' else ''
        return (f'<w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
                f'<w:t{sp}>{esc(t)}</w:t></w:r>')

    footnotes  = fnp(fr('*)')+fr('\t')+fr('RKB')+fr('\t')+fr('=')+fr('\t')+fr('Rammkernbohrung'))
    footnotes += fnp(fr('\t')+fr('R')  +fr('\t')+fr('=')+fr('\t')+fr('Rammsondierung'))
    footnotes += fnp(fr('\t')+fr('P')  +fr('\t')+fr('=')+fr('\t')+fr('Piezometerrohr'))
    footnotes += ('    <w:p><w:pPr><w:pStyle w:val="Tabellenfusstext"/>'
                  '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr></w:p>\n')

    piez_bhs = [bh for bh in boreholes if bh.get('piezometer')]
    if piez_bhs:
        footnotes += fnp(fr('**)')+fr('\t')+fr('OK Piezometerrohr'))
        piez_rows = ''
        for bh in piez_bhs:
            def sc(txt, w, before=0):
                sp = f'<w:spacing w:before="{before}" w:after="0"/>' if before else '<w:spacing w:before="0" w:after="0"/>'
                return (f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                        f'<w:shd w:val="clear" w:color="auto" w:fill="auto"/></w:tcPr>'
                        f'<w:p><w:pPr><w:pStyle w:val="Tabellentext"/>{sp}'
                        f'<w:rPr><w:color w:val="000000"/>'
                        f'<w:sz w:val="18"/><w:szCs w:val="18"/></w:rPr></w:pPr>'
                        f'<w:r><w:rPr><w:color w:val="000000"/>'
                        f'<w:sz w:val="18"/><w:szCs w:val="18"/></w:rPr>'
                        f'<w:t>{esc(txt)}</w:t></w:r></w:p></w:tc>')
            piez_rows += (f'      <w:tr>'
                          + sc(f'Nr. {bh["nr"]}', 992)
                          + sc(str(bh.get('piezometer_ok_kote','')), 1276)
                          + sc(f'\u00f8 {bh.get("piezometer_durchmesser","")}', 1276, 20)
                          + f'</w:tr>\n')
        footnotes += (f'    <w:tbl>\n'
                      f'      <w:tblPr><w:tblW w:w="0" w:type="auto"/>'
                      f'<w:tblInd w:w="1191" w:type="dxa"/>'
                      f'<w:tblBorders>'
                      + ''.join(f'<w:{s} w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
                                for s in ['top','left','bottom','right','insideH','insideV'])
                      + f'</w:tblBorders>'
                      f'<w:tblCaption w:val="Piezometer"/></w:tblPr>\n'
                      f'      <w:tblGrid>'
                      f'<w:gridCol w:w="992"/>'
                      f'<w:gridCol w:w="1276"/>'
                      f'<w:gridCol w:w="1276"/></w:tblGrid>\n'
                      f'{piez_rows}    </w:tbl>\n')

    return caption + table + footnotes


# ─── ANGETROFFENE UNTERGRUNDVERHÄLTNISSE (Vorlage-style) ─────────────────────

# numId values used in the Vorlage — we inject these into the output numbering.xml
# abstractNum 13 → heading levels (numId 35)
# abstractNum 16 → Abbildungsverzeichnis bullet used for field paragraphs (numId 36)

_ABSTRACT_NUM_13 = '''  <w:abstractNum w:abstractNumId="13" w15:restartNumberingAfterBreak="0">
    <w:nsid w:val="298F7DA7"/>
    <w:multiLevelType w:val="multilevel"/>
    <w:tmpl w:val="C96CD5CA"/>
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>
      <w:pStyle w:val="berschrift1"/><w:lvlText w:val="%1"/>
      <w:lvlJc w:val="left"/>
      <w:pPr><w:tabs><w:tab w:val="num" w:pos="998"/></w:tabs>
        <w:ind w:left="998" w:hanging="998"/></w:pPr></w:lvl>
    <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/>
      <w:pStyle w:val="berschrift2"/><w:lvlText w:val="%1.%2"/>
      <w:lvlJc w:val="left"/>
      <w:pPr><w:tabs><w:tab w:val="num" w:pos="998"/></w:tabs>
        <w:ind w:left="998" w:hanging="998"/></w:pPr></w:lvl>
  </w:abstractNum>'''

_ABSTRACT_NUM_16 = '''  <w:abstractNum w:abstractNumId="16" w15:restartNumberingAfterBreak="0">
    <w:nsid w:val="4CFD595C"/>
    <w:multiLevelType w:val="singleLevel"/>
    <w:tmpl w:val="E6F4E0AE"/>
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>
      <w:pStyle w:val="Abbildungsverzeichnis"/><w:lvlText w:val=""/>
      <w:lvlJc w:val="left"/>
      <w:pPr><w:tabs><w:tab w:val="num" w:pos="425"/></w:tabs>
        <w:ind w:left="425" w:hanging="425"/></w:pPr>
      <w:rPr><w:rFonts w:ascii="Symbol" w:hAnsi="Symbol" w:hint="default"/></w:rPr>
    </w:lvl>
  </w:abstractNum>'''

_NUM_35 = '  <w:num w:numId="35"><w:abstractNumId w:val="13"/></w:num>'
_NUM_36 = '  <w:num w:numId="36"><w:abstractNumId w:val="16"/></w:num>'


def _inject_numbering(unpack_dir: str) -> None:
    """Ergänzt die Nummerierungen (numId 35 und 36) in numbering.xml, falls sie fehlen."""
    num_path = os.path.join(unpack_dir, 'word', 'numbering.xml')
    if not os.path.exists(num_path):
        # Create minimal numbering.xml from scratch
        with open(num_path, 'w') as f:
            f.write('<?xml version="1.0" encoding="utf-8"?>\n'
                    '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
                    ' xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml">\n'
                    '</w:numbering>\n')
        # Also add relationship
        rels_path = os.path.join(unpack_dir, 'word', '_rels', 'document.xml.rels')
        if os.path.exists(rels_path):
            with open(rels_path) as f: rels = f.read()
            if 'numbering' not in rels:
                rels = rels.replace('</Relationships>',
                    '  <Relationship Id="rIdNum" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" '
                    'Target="numbering.xml"/>\n</Relationships>')
                with open(rels_path, 'w') as f: f.write(rels)

    with open(num_path) as f:
        num_xml = f.read()

    # Already has our numIds? Skip.
    if 'w:numId="35"' in num_xml and 'w:numId="36"' in num_xml:
        return

    # Find highest existing abstractNumId and numId to avoid collisions
    existing_abs = [int(m) for m in re.findall(r'w:abstractNumId="(\d+)"', num_xml)]
    existing_num = [int(m) for m in re.findall(r'<w:num w:numId="(\d+)"', num_xml)]
    next_abs = max(existing_abs, default=-1) + 1
    next_num = max(existing_num, default=0) + 1

    # Build our abstractNums with safe IDs
    abs_id_13 = next_abs
    abs_id_16 = next_abs + 1

    def make_abstract(abs_id, nsid, tmpl, pstyle1, pstyle2=None):
        lvl2 = ''
        if pstyle2:
            lvl2 = (f'    <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
                    f'<w:pStyle w:val="{pstyle2}"/><w:lvlText w:val="%1.%2"/>'
                    f'<w:lvlJc w:val="left"/>'
                    f'<w:pPr><w:tabs><w:tab w:val="num" w:pos="998"/></w:tabs>'
                    f'<w:ind w:left="998" w:hanging="998"/></w:pPr></w:lvl>\n')
            lvl1 = (f'    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
                    f'<w:pStyle w:val="{pstyle1}"/><w:lvlText w:val="%1"/>'
                    f'<w:lvlJc w:val="left"/>'
                    f'<w:pPr><w:tabs><w:tab w:val="num" w:pos="998"/></w:tabs>'
                    f'<w:ind w:left="998" w:hanging="998"/></w:pPr></w:lvl>\n')
        else:
            lvl1 = (f'    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
                    f'<w:pStyle w:val="{pstyle1}"/><w:lvlText w:val=""/>'
                    f'<w:lvlJc w:val="left"/>'
                    f'<w:pPr><w:tabs><w:tab w:val="num" w:pos="425"/></w:tabs>'
                    f'<w:ind w:left="425" w:hanging="425"/></w:pPr>'
                    f'<w:rPr><w:rFonts w:ascii="Symbol" w:hAnsi="Symbol" w:hint="default"/></w:rPr>'
                    f'</w:lvl>\n')
        return (f'  <w:abstractNum w:abstractNumId="{abs_id}" w15:restartNumberingAfterBreak="0">\n'
                f'    <w:nsid w:val="{nsid}"/>\n'
                f'    <w:multiLevelType w:val="{"multilevel" if pstyle2 else "singleLevel"}"/>\n'
                f'    <w:tmpl w:val="{tmpl}"/>\n'
                f'{lvl1}{lvl2}  </w:abstractNum>\n')

    new_abs_13 = make_abstract(abs_id_13, 'AB298F7D', 'C96CD5CA', 'berschrift1', 'berschrift2')
    new_abs_16 = make_abstract(abs_id_16, 'AB4CFD59', 'E6F4E0AE', 'Aufzhlung')

    new_num_35 = f'  <w:num w:numId="35"><w:abstractNumId w:val="{abs_id_13}"/></w:num>\n'
    new_num_36 = f'  <w:num w:numId="36"><w:abstractNumId w:val="{abs_id_16}"/></w:num>\n'

    # Insert abstractNums before </w:numbering> (before the <w:num> block)
    # and nums right before </w:numbering>
    # abstractNums must precede all <w:num> elements in the schema
    if '<w:num ' in num_xml:
        # Insert abstractNums before the first <w:num>
        first_num = num_xml.index('<w:num ')
        num_xml = (num_xml[:first_num] +
                   new_abs_13 + new_abs_16 +
                   num_xml[first_num:].replace('</w:numbering>',
                       new_num_35 + new_num_36 + '</w:numbering>'))
    else:
        num_xml = num_xml.replace('</w:numbering>',
            new_abs_13 + new_abs_16 + new_num_35 + new_num_36 + '</w:numbering>')

    with open(num_path, 'w') as f:
        f.write(num_xml)


def build_untergrund(layers: Sequence[Dict[str, Any]]) -> str:
    """
    Erstellt den Abschnitt "Angetroffene Untergrundverhältnisse" in der Struktur der Vorlage
    (Untergrund_vorlage.docx).

    :param layers:  pro Schicht ein dict mit "name" (Titel), "italic" (kursive Zeile) und
                    "fields" (Liste von (Bezeichnung, Zeilen))
    :type layers:   list of dict

    :return:        XML
    :rtype:         str
    """

    def h1():
        return (
            f'    <w:p>\n'
            f'      <w:pPr>\n'
            f'        <w:pStyle w:val="berschrift1"/>\n'
            f'        <w:numPr><w:ilvl w:val="0"/><w:numId w:val="35"/></w:numPr>\n'
            f'        <w:tabs>'
            f'<w:tab w:val="clear" w:pos="998"/>'
            f'<w:tab w:val="left" w:pos="992"/></w:tabs>\n'
            f'        <w:spacing w:before="600" w:after="240" w:line="340" w:lineRule="atLeast"/>\n'
            f'        <w:ind w:left="992" w:hanging="992"/>\n'
            f'      </w:pPr>\n'
            f'      <w:r><w:t>Angetroffene Untergrundverhältnisse</w:t></w:r>\n'
            f'    </w:p>\n'
        )

    def h2(name):
        return (
            f'    <w:p>\n'
            f'      <w:pPr>\n'
            f'        <w:pStyle w:val="berschrift2"/>\n'
            f'        <w:numPr><w:ilvl w:val="1"/><w:numId w:val="35"/></w:numPr>\n'
            f'        <w:tabs>'
            f'<w:tab w:val="clear" w:pos="998"/>'
            f'<w:tab w:val="left" w:pos="992"/></w:tabs>\n'
            f'        <w:spacing w:before="360" w:after="120" w:line="340" w:lineRule="atLeast"/>\n'
            f'        <w:ind w:left="992" w:hanging="992"/>\n'
            f'      </w:pPr>\n'
            f'      <w:r><w:t>{esc(name)}</w:t></w:r>\n'
            f'    </w:p>\n'
        )

    def italic_caption(text):
        return (
            f'    <w:p>\n'
            f'      <w:pPr>\n'
            f'        <w:ind w:left="993"/>\n'
            f'        <w:rPr><w:i/></w:rPr>\n'
            f'      </w:pPr>\n'
            f'      <w:r><w:rPr><w:i/></w:rPr><w:t>{esc(text)}</w:t></w:r>\n'
            f'    </w:p>\n'
        )

    def field_para(label, value_lines):
        """
        Aufzhlung paragraph with numId 36.
        label + <w:tab/> + value_lines[0] [<w:br/> + value_lines[1] ...]
        all in one <w:r> as in the Vorlage.
        """
        # Build the text content of the single <w:r>
        # label\tvalue[0]\nvalue[1]\n...
        inner = f'<w:t xml:space="preserve">{esc(label)}</w:t><w:tab/>'
        for i, line in enumerate(value_lines):
            if i > 0:
                inner += '<w:br/>'
            inner += f'<w:t xml:space="preserve">{esc(line)}</w:t>'

        return (
            f'    <w:p>\n'
            f'      <w:pPr>\n'
            f'        <w:pStyle w:val="Aufzhlung"/>\n'
            f'        <w:numPr><w:ilvl w:val="0"/><w:numId w:val="36"/></w:numPr>\n'
            f'        <w:tabs>'
            f'<w:tab w:val="clear" w:pos="425"/>'
            f'<w:tab w:val="left" w:pos="1332"/>'
            f'<w:tab w:val="left" w:pos="3850"/>'
            f'</w:tabs>\n'
            f'        <w:spacing w:after="80" w:line="288" w:lineRule="atLeast"/>\n'
            f'        <w:ind w:left="3850" w:hanging="2858"/>\n'
            f'        <w:jc w:val="left"/>\n'
            f'      </w:pPr>\n'
            f'      <w:r>{inner}</w:r>\n'
            f'    </w:p>\n'
        )

    xml = h1()
    for layer in layers:
        xml += h2(layer['name'])
        if layer.get('italic'):
            xml += italic_caption(layer['italic'])
        for label, value_lines in layer.get('fields', []):
            if isinstance(value_lines, str):
                value_lines = [value_lines]
            xml += field_para(label, value_lines)
    return xml


# ─── DOCUMENT ASSEMBLY ────────────────────────────────────────────────────────

def find_para_open(
        lines: Sequence[str],
        near: int,
        back: int = 15,
    ) -> int:
    """Sucht rückwärts ab Zeile `near` den Anfang des Absatzes (<w:p>)."""
    for i in range(near, max(0, near-back), -1):
        s = lines[i].strip()
        if s.startswith('<w:p ') or s == '<w:p>':
            return i
    return near


def build_document(
        template_docx: str,
        data: Dict[str, Any],
        output_path: str,
        layers: Sequence[Dict[str, Any]],
        tabelle2_xml: Optional[str] = None,
    ) -> None:
    """
    Füllt die Word-Vorlage und speichert den Bericht.

    :param template_docx:   Word-Vorlage
    :type template_docx:    str
    :param data:            geparste Daten (aus :func:`parse_all_pdfs`)
    :type data:             dict
    :param output_path:     Ziel-Word-Datei
    :type output_path:      str
    :param layers:          Schichten für die Untergrundverhältnisse (siehe :func:`build_untergrund`)
    :type layers:           list of dict
    :param tabelle2_xml:    Tabelle 2 als XML (Standard: keine)
    :type tabelle2_xml:     str
    """
    tmpdir = tempfile.mkdtemp()
    try:
        unpack_dir = os.path.join(tmpdir, 'unpacked')
        unpack_docx(template_docx, unpack_dir)

        doc_xml_path = os.path.join(unpack_dir, 'word', 'document.xml')
        with open(doc_xml_path) as f:
            full_doc = f.read()
        lines = full_doc.splitlines(keepends=True)

        # Patch referenzpunkt if known
        g = data['global']
        if g.get('referenzpunkt') != '…':
            full_doc = full_doc.replace(
                'Polygonpunkt \u2026 (\u2026 m \u00fc.M.) an der \u2026 ',
                f'Polygonpunkt {g["referenzpunkt"]} ({g["referenzpunkt_kote"]} m \u00fc.M.) '
                f'an der {g["referenzpunkt_strasse"]} '
            )

        bullets   = build_14_bullets(data)
        tabelle1  = build_tabelle1(data)
        untergrund = build_untergrund(layers)

        body_content = bullets + tabelle1 + untergrund
        if tabelle2_xml:
            body_content += tabelle2_xml
        body_content += '    <w:p/>\n'

        body_open = full_doc.index('<w:body>') + len('<w:body>')
        sectPr_s  = full_doc.rindex('<w:sectPr')
        sectPr_e  = full_doc.index('</w:sectPr>') + len('</w:sectPr>')
        sectPr    = full_doc[sectPr_s:sectPr_e]

        new_doc = (full_doc[:body_open] + '\n' + body_content
                   + '    ' + sectPr + '\n  </w:body>\n</w:document>')
        with open(doc_xml_path, 'w') as f:
            f.write(new_doc)

        # Inject numbering definitions for numId 35+36
        _inject_numbering(unpack_dir)

        # Remove broken template reference
        settings = os.path.join(unpack_dir, 'word', 'settings.xml')
        if os.path.exists(settings):
            with open(settings) as f: s = f.read()
            s = s.replace('<w:attachedTemplate r:id="rId1"/>', '')
            with open(settings, 'w') as f: f.write(s)

        rels = os.path.join(unpack_dir, 'word', '_rels', 'settings.xml.rels')
        if os.path.exists(rels):
            with open(rels, 'w') as f:
                f.write('<?xml version="1.0" encoding="utf-8"?>\n'
                        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
                        '</Relationships>\n')

        pack_docx(unpack_dir, output_path)
    finally:
        shutil.rmtree(tmpdir)


# ─── LAYER SYNTHESIS ──────────────────────────────────────────────────────────

def synthesize_layers(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Leitet die Schichten für die Untergrundverhältnisse aus den Sondierungen ab
    (welche Schichten vorkommen, Bereich von Obergrenze und Mächtigkeit).

:param data:        geparste Daten (aus :func:`parse_all_pdfs`)
:type data:         dict

    :return:            Schichten für :func:`build_untergrund`
    :rtype:             list of dict
    """
    boreholes = data['per_borehole']

    # Collect unique layer names seen across all boreholes (in order of first appearance)
    # We rely on the standard layer sequence detected during PDF parsing
    # For now, derive from the kote values in the PDF diagram
    # The script currently doesn't store layer_boundaries, so we synthesize
    # from terrain kotes and the known kote thresholds in each PDF.

    # Since full layer boundary parsing is complex, we return a minimal
    # structure that the caller (main or post-processing) can fill.
    # This function is intentionally left as a hook — the actual layer data
    # for each project is written by Claude after reading the PDFs.
    return []


def aggregate_layers_by_category(data: Dict[str, Any]) -> Dict[str, List[Tuple[Any, ...]]]:
    """
    Sammelt pro Schicht (Name) aus allen Sondierungen die Tiefenbereiche, das mittlere N10
    und die Materialbeschreibung.

:param data:        geparste Daten (aus :func:`parse_all_pdfs`)
:type data:         dict

    :return:            {Schicht: [(von, bis, N10-Mittel oder None, Beschreibung oder None), ...]}
    :rtype:             dict
    """
    from .pdf_n10_extraction import layer_mean_n10

    pooled = {}
    for bh in data['per_borehole']:
        n10_profile = bh.get('n10_profile')
        max_depth = max(bh.get('sondiertiefen', [0]) or [0])
        for lyr in bh.get('layers', []):
            label = lyr['label']
            d0 = lyr.get('top_depth')
            d1 = lyr.get('bottom_depth')
            if d1 is None:
                d1 = max_depth
            if d0 is None or d1 is None or d1 <= d0:
                continue
            n10_mean = layer_mean_n10(n10_profile, d0, d1) if n10_profile else None
            desc = lyr.get('material_desc')
            pooled.setdefault(label, []).append((d0, d1, n10_mean, desc))
    return pooled


_GRAIN_KEYWORDS = ['ton', 'silt', 'sand', 'kies', 'block', 'stein', 'fels',
                   'mergel', 'torf', 'humus']


def _grain_signature(desc: str) -> set:
    """Welche Korngrössen-/Material-Stichworte in einer Beschreibung vorkommen."""
    d = desc.lower()
    return {kw for kw in _GRAIN_KEYWORDS if kw in d}


def group_by_material(
        entries: Sequence[Tuple[Any, ...]],
        n10_divergence_threshold: float = 20.0,
    ) -> List[List[Tuple[Any, ...]]]:
    """
    Teilt die Einträge einer Schicht in Materialgruppen. Zwei Einträge werden nur getrennt,
    wenn sich die Korngrössen-Stichworte unterscheiden (z.B. "sandig" gegen "kiesig") UND
    das N10 deutlich abweicht (mehr als `n10_divergence_threshold`).

    :param entries:                     Einträge (aus :func:`aggregate_layers_by_category`)
    :type entries:                      list of tuple
    :param n10_divergence_threshold:    Mindestunterschied im N10 für eine Trennung (Standard: 20.0)
    :type n10_divergence_threshold:     float

    :return:                            Gruppen von Einträgen
    :rtype:                             list of list
    """
    described = [e for e in entries if e[3]]
    undescribed = [e for e in entries if not e[3]]

    if not described:
        return [entries] if entries else []

    groups = [[described[0]]]
    for e in described[1:]:
        placed = False
        for g in groups:
            rep = g[0]
            same_grain = bool(_grain_signature(e[3]) & _grain_signature(rep[3])) or \
                         _grain_signature(e[3]) == _grain_signature(rep[3])
            n10_close = True
            if e[2] is not None and rep[2] is not None:
                n10_close = abs(e[2] - rep[2]) <= n10_divergence_threshold
            if same_grain or n10_close:
                g.append(e)
                placed = True
                break
        if not placed:
            groups.append([e])

    if len(groups) == 1:
        groups[0].extend(undescribed)

    return groups


def build_baugrundwerte_table(data: Dict[str, Any]) -> Optional[str]:
    """
    Erstellt Tabelle 2 (Baugrundwerte): pro Schicht und Materialgruppe eine Zeile mit
    geschätzten Kennwerten (siehe ``jaeckpy.reports.baugrundwerte``).

:param data:        geparste Daten (aus :func:`parse_all_pdfs`)
:type data:         dict

    :return:            XML, oder None wenn keine Schichten gefunden wurden
    :rtype:             str
    """
    try:
        from .baugrundwerte import estimate_baugrundwerte
        from .build_tabelle2 import build_tabelle2
    except ImportError:
        print('NOTE: baugrund/ module not found — skipping Tabelle 2 (Baugrundwerte).')
        return None

    pooled = aggregate_layers_by_category(data)
    if not pooled:
        print('NOTE: No layer/material data parsed from PDFs — skipping Tabelle 2.')
        return None

    results = []
    for label, entries in pooled.items():
        groups = group_by_material(entries)
        for group in groups:
            n10_values = [e[2] for e in group if e[2] is not None]
            n10_mean = sum(n10_values) / len(n10_values) if n10_values else None
            descs = [e[3] for e in group if e[3]]
            if descs:
                representative_desc = max(descs, key=len)
            else:
                # No material text anywhere for this unit: fall back to
                # the matched row's own description as the most specific
                # characterization available from label + N10 alone.
                representative_desc = label

            r = estimate_baugrundwerte(label, representative_desc, n10_mean)
            if r and not descs:
                r['material_desc'] = r['matched_row_desc']
                r['fallback_no_description'] = True
            if r and len(descs) > 1:
                r['pooled_from'] = descs
            results.append(r)

            if r:
                tag = ' [no observed material text, used matched row]' if not descs else (
                      f' [{len(descs)} descriptions pooled]' if len(descs) > 1 else '')
                print(f'  Tabelle 2: "{label}" -> {r["match_source"]} '
                      f'(score={r["match_score"]}, N10={r["n10_mean"]}, '
                      f'Lagerungsdichte={r["lagerungsdichte"]}){tag}')
            else:
                print(f'  Tabelle 2: "{label}" -> NO MATCH FOUND')

    if not any(results):
        return None

    return build_tabelle2(results)


# ─── MAIN ─────────────────────────────────────────────────────────────────────

def create_report(
        template_docx: str,
        pdf_paths: Sequence[str],
        output_path: str,
        layers: Optional[List[Dict[str, Any]]] = None,
        baugrundwerte: bool = True,
        save_json: Optional[str] = None,
    ) -> Dict[str, Any]:
    """
    Erstellt den Bericht in einem Aufruf: PDFs lesen, prüfen, Schichten ableiten,
    Baugrundwerte schätzen, Word-Vorlage füllen.

    :param template_docx:   Word-Vorlage
    :type template_docx:    str
    :param pdf_paths:       Bohrprofil-PDFs
    :type pdf_paths:        list of str
    :param output_path:     Ziel-Word-Datei
    :type output_path:      str
    :param layers:          Schichten für die Untergrundverhältnisse (Standard: aus den Daten abgeleitet)
    :type layers:           list of dict
    :param baugrundwerte:   Tabelle 2 (Baugrundwerte) erstellen (Standard: True)
    :type baugrundwerte:    bool
    :param save_json:       gelesene Daten zusätzlich als JSON speichern (Standard: None)
    :type save_json:        str

    :return:                gelesene Daten
    :rtype:                 dict

    :raises ValueError:     wenn die Plausibilitätsprüfung Fehler findet
    """
    print(f'Parsing {len(pdf_paths)} PDF(s)...')
    data = parse_all_pdfs(list(pdf_paths))

    if save_json:
        with open(save_json, 'w') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f'JSON saved → {save_json}')

    ok, errors, warnings = check_plausibility(data)
    print_check_report(ok, errors, warnings)
    if not ok:
        raise ValueError('Plausibility check failed — fix the errors above before generating the document.')

    if layers is None:
        layers = synthesize_layers(data)
        if not layers:
            print('WARNING: No layer definitions provided and auto-synthesis not available.\n'
                  'The Angetroffene Untergrundverhältnisse section will be empty.')

    tabelle2_xml = None
    if baugrundwerte:
        print('Estimating Baugrundwerte (Tabelle 2)...')
        tabelle2_xml = build_baugrundwerte_table(data)

    print('Building Word document...')
    build_document(template_docx, data, output_path, layers, tabelle2_xml)
    print(f'Done → {output_path}')

    return data


def main() -> None:
    """Kommandozeile, siehe Modulbeschreibung."""
    ap = argparse.ArgumentParser(
        description='Fill borehole Word sections from PDF logs')
    ap.add_argument('--template',  required=True, help='Word template .docx')
    ap.add_argument('--pdfs',      nargs='+', required=True, help='Borehole PDF(s)')
    ap.add_argument('--output',    required=True, help='Output .docx')
    ap.add_argument('--layers-json', help='JSON file with layer definitions')
    ap.add_argument('--save-json', help='Save extracted borehole data as JSON')
    ap.add_argument('--no-baugrundwerte', action='store_true',
                     help='Skip automatic Tabelle 2 (Baugrundwerte) generation')
    args = ap.parse_args()

    print(f'Parsing {len(args.pdfs)} PDF(s)...')
    data = parse_all_pdfs(args.pdfs)

    if args.save_json:
        with open(args.save_json, 'w') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f'JSON saved → {args.save_json}')

    ok, errors, warnings = check_plausibility(data)
    print_check_report(ok, errors, warnings)
    if not ok:
        print('Aborting — fix errors above before generating document.')
        sys.exit(1)

    # Load layer definitions
    if args.layers_json:
        with open(args.layers_json) as f:
            layers = json.load(f)
    else:
        layers = synthesize_layers(data)
        if not layers:
            print('WARNING: No layer definitions provided (--layers-json) and '
                  'auto-synthesis not available.\n'
                  'The Angetroffene Untergrundverhältnisse section will be empty.\n'
                  'Provide a layers JSON file or let Claude generate the layers.')

    tabelle2_xml = None
    if not args.no_baugrundwerte:
        print('Estimating Baugrundwerte (Tabelle 2)...')
        tabelle2_xml = build_baugrundwerte_table(data)

    print('Building Word document...')
    build_document(args.template, data, args.output, layers, tabelle2_xml)
    print(f'Done → {args.output}')

if __name__ == '__main__':
    main()
