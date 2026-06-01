"""
gen_sondierungen.py
===================
Generates filled Sondierungsprotokoll Word documents from:
  - GPS Excel file  (GPS_Datei_ergänzt.xlsx)
  - Vorlage docx    (Vorlage_Sondierungen.docx)

For each sounding with Typ == 'BS' (Bagger-Sondierung / Sondierschacht),
it clones the "Sondierschacht" template block from the Vorlage and fills in:
  - Title label (S1, S2, …)
  - Koordinaten  (rounded X / Y)
  - Kote OK Terrain  (Z, rounded to 1 decimal)
  - Ausführungsdatum (from DATE field in GPS file)
  - Depth table rows: one row per layer (UK Schicht boundaries)
    col0 = Geologische Identifikation  → left empty (filled manually)
    col1 = depth from  (0.0, then previous UK value)
    col2 = "–"
    col3 = depth to    (next UK value)
    col4 = Materialbeschreibung        → left empty
    col5 = Probe string for that layer (matched by depth range)

Usage
-----
    python gen_sondierungen.py \
        --gps   250732_GPS_Datei_ergänzt.xlsx \
        --vorlage Vorlage_Sondierungen.docx \
        --output  Sondierungen_filled.docx

The output is a new docx containing one protocol page per sounding.
"""

from __future__ import annotations

import argparse
import copy
import datetime
import re
import shutil
import sys
from pathlib import Path

from openpyxl import load_workbook

# ---------------------------------------------------------------------------
# 0. Constants – GPS column indices (0-based)
# ---------------------------------------------------------------------------
_COL_LABEL   = 0
_COL_X       = 1
_COL_Y       = 2
_COL_Z       = 3
# GPS metadata columns (HSDV, VSDV, … DATE, TIME, RODHGT2) are in cols 4-19
_COL_UK1     = 20   # UK Schicht 1
_COL_UK2     = 21
_COL_UK3     = 22
_COL_UK4     = 23
_COL_UK5     = 24
_COL_PROBE1  = 25
_COL_PROBE2  = 26
_COL_PROBE3  = 27
_COL_TYP     = 28

_DATE_COL_PREFIX = "DATE:"   # value looks like "DATE:27-02-2026"

# ---------------------------------------------------------------------------
# 1. Read GPS Excel
# ---------------------------------------------------------------------------

def _parse_date(raw_cols: tuple) -> str | None:
    """
    Extract date from the GPS metadata columns (cols 4–19).
    GPS stores it as 'DATE:27-02-2026' in one of those cells.
    Returns formatted 'DD.MM.YYYY' or None.
    """
    for val in raw_cols[4:20]:
        if isinstance(val, str) and val.startswith("DATE:"):
            date_str = val[5:]               # "27-02-2026"
            try:
                d = datetime.datetime.strptime(date_str, "%d-%m-%Y")
                return d.strftime("%d.%m.%Y")
            except ValueError:
                return date_str
    return None


def _safe_float(val) -> float | None:
    if isinstance(val, (int, float)):
        return float(val)
    return None


def read_gps(filepath: str) -> list[dict]:
    """
    Parse the GPS Excel and return a list of sounding dicts (only Typ == 'BS').

    Each dict has:
        label       str            e.g. 'S1'
        x, y, z     float
        date        str | None     'DD.MM.YYYY'
        uk_depths   list[float]    e.g. [0.2, 0.4, 0.7, 2.0, 2.5]
        probes      list[str]      non-None probe strings e.g. ['0.4-0.7', '0.7-2.0']
    """
    wb = load_workbook(filepath, data_only=True, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))

    soundings = []
    for row in rows[1:]:   # skip header
        if not row or row[_COL_LABEL] is None:
            continue
        typ = row[_COL_TYP] if _COL_TYP < len(row) else None
        if typ != "BS":
            continue

        uk_depths = [
            _safe_float(row[c])
            for c in [_COL_UK1, _COL_UK2, _COL_UK3, _COL_UK4, _COL_UK5]
            if c < len(row) and _safe_float(row[c]) is not None
        ]

        probes = [
            str(row[c]).strip()
            for c in [_COL_PROBE1, _COL_PROBE2, _COL_PROBE3]
            if c < len(row) and row[c] is not None and str(row[c]).strip()
        ]

        soundings.append({
            "label":     str(row[_COL_LABEL]),
            "x":         _safe_float(row[_COL_X]),
            "y":         _safe_float(row[_COL_Y]),
            "z":         _safe_float(row[_COL_Z]),
            "date":      _parse_date(row),
            "uk_depths": uk_depths,
            "probes":    probes,
        })

    return soundings


# ---------------------------------------------------------------------------
# 2. Assign probe strings to layer rows
# ---------------------------------------------------------------------------

def _parse_probe_depth(probe_str: str) -> tuple[float, float] | None:
    """
    Parse a probe string like '0.4-0.7' or '0.4 – 0.7' into (from, to).
    Returns None if unparseable.
    """
    # normalise en-dash / minus
    s = probe_str.replace("–", "-").replace(" ", "")
    m = re.match(r"^([\d.]+)-([\d.]+)$", s)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None


def assign_probes_to_layers(
    uk_depths: list[float],
    probes: list[str],
) -> list[str]:
    """
    Return a list of probe strings (or '') one per layer.

    Layer boundaries are built from uk_depths:
        layer 0: 0.0  → uk[0]
        layer 1: uk[0] → uk[1]
        …
        layer n: uk[n-1] → uk[n]

    A probe is placed in the layer whose depth_to matches the probe's
    upper bound (to within 0.01 m). If no exact match, fall back to
    placing probes in order into layers where depth_from ≈ probe_from.

    Leaves '' for layers with no probe.
    """
    if not uk_depths:
        return [""] * max(len(probes), 1)

    # Build (from, to) pairs for each layer
    boundaries = [(0.0, uk_depths[0])]
    for i in range(1, len(uk_depths)):
        boundaries.append((uk_depths[i - 1], uk_depths[i]))

    result = [""] * len(boundaries)

    # Try to match each probe to a layer by depth range
    used = set()
    for probe in probes:
        parsed = _parse_probe_depth(probe)
        if parsed is None:
            continue
        p_from, p_to = parsed

        # First try: exact match on layer (from ≈ p_from AND to ≈ p_to)
        best = None
        for idx, (lf, lt) in enumerate(boundaries):
            if idx in used:
                continue
            if abs(lf - p_from) < 0.015 and abs(lt - p_to) < 0.015:
                best = idx
                break

        # Second try: layer whose depth_to ≈ p_to
        if best is None:
            for idx, (lf, lt) in enumerate(boundaries):
                if idx in used:
                    continue
                if abs(lt - p_to) < 0.015:
                    best = idx
                    break

        # Third try: layer whose depth_from ≈ p_from
        if best is None:
            for idx, (lf, lt) in enumerate(boundaries):
                if idx in used:
                    continue
                if abs(lf - p_from) < 0.015:
                    best = idx
                    break

        if best is not None:
            result[best] = probe
            used.add(best)

    # Any unmatched probes: append in order to first empty slot
    unmatched = [p for p in probes if not any(p == r for r in result)]
    for probe in unmatched:
        for idx in range(len(result)):
            if idx not in used and result[idx] == "":
                result[idx] = probe
                used.add(idx)
                break

    return result


# ---------------------------------------------------------------------------
# 3. XML helpers
# ---------------------------------------------------------------------------

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _get_text_runs(element) -> list:
    """Return all w:r elements inside element."""
    return element.findall(f".//{_w('r')}")


def _set_run_text(run, text: str) -> None:
    """Replace the w:t content of a run."""
    t_el = run.find(_w("t"))
    if t_el is None:
        import xml.etree.ElementTree as ET
        t_el = ET.SubElement(run, _w("t"))
    t_el.text = text
    if text and (text[0] == " " or text[-1] == " "):
        t_el.set(
            "{http://www.w3.org/XML/1998/namespace}space", "preserve"
        )
    else:
        t_el.attrib.pop(
            "{http://www.w3.org/XML/1998/namespace}space", None
        )


def _clear_cell_text(cell) -> None:
    """Remove all runs from the cell's paragraph(s), leaving empty paragraphs."""
    for p in cell.findall(_w("p")):
        for r in p.findall(_w("r")):
            p.remove(r)
        for ins in p.findall(_w("ins")):
            p.remove(ins)


def _set_cell_text(cell, text: str, color: str | None = None) -> None:
    """Replace all text in the first paragraph of a cell with a single run."""
    import xml.etree.ElementTree as ET
    _clear_cell_text(cell)
    p = cell.find(_w("p"))
    if p is None:
        p = ET.SubElement(cell, _w("p"))

    r = ET.SubElement(p, _w("r"))
    if color:
        rpr = ET.SubElement(r, _w("rPr"))
        col_el = ET.SubElement(rpr, _w("color"))
        col_el.set(_w("val"), color)
        sz_el = ET.SubElement(rpr, _w("sz"))
        sz_el.set(_w("val"), "17")

    t_el = ET.SubElement(r, _w("t"))
    t_el.text = text
    if text and (text[0] == " " or text[-1] == " "):
        t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _format_coord(val: float | None) -> str:
    if val is None:
        return "–"
    return f"{round(val):,}".replace(",", " ")


def _format_kote(val: float | None) -> str:
    if val is None:
        return "–"
    return f"{round(val, 1):.1f}"


def _format_depth(val: float) -> str:
    """Format depth: drop trailing zero if integer, keep 1 decimal otherwise."""
    if val == int(val):
        return str(int(val)) + ".0"
    return f"{val:.2g}"


# ---------------------------------------------------------------------------
# 4. Find the Sondierschacht template in the Vorlage
# ---------------------------------------------------------------------------

def _find_schacht_template(body) -> tuple[int, int]:
    """
    Locate the 'Sondierschacht 26-10' title paragraph and the following table
    in the document body.

    Returns (title_para_idx, table_element_idx) as indices into list(body).
    We use table 2 = the plain Sondierschacht (no Altlasten columns).
    """
    children = list(body)
    for i, child in enumerate(children):
        tag = child.tag.split("}")[1] if "}" in child.tag else child.tag
        if tag != "p":
            continue
        texts = [t.text or "" for t in child.findall(f".//{_w('t')}")]
        flat = "".join(texts)
        if "Sondierschacht" in flat and "26-10" in flat:
            # Find the next table sibling
            for j in range(i + 1, len(children)):
                jtag = children[j].tag.split("}")[1] if "}" in children[j].tag else children[j].tag
                if jtag == "tbl":
                    return i, j
    raise ValueError("Could not find 'Sondierschacht 26-10' template in Vorlage.")


# ---------------------------------------------------------------------------
# 5. Build one sounding block (title para + filled table)
# ---------------------------------------------------------------------------

def _build_depth_rows(template_table, sounding: dict) -> list:
    """
    Clone and fill the depth data rows.

    The template table has 4 template depth rows (rows 9-12, 0-indexed).
    We clone row 9 as a base for subsequent rows, then fill all.
    Row 9 is the canonical template row (has '0.0' in cell 1).
    """
    import xml.etree.ElementTree as ET

    rows = template_table.findall(_w("tr"))
    depth_row_base = rows[9]    # row with '0.0'
    depth_row_cont = rows[10]   # continuation row (empty depth_from)

    uk = sounding["uk_depths"]
    probes = sounding["probes"]

    if not uk:
        # No layer data – return the template rows unchanged
        return [copy.deepcopy(depth_row_base)]

    probe_per_layer = assign_probes_to_layers(uk, probes)

    # Layer boundaries
    boundaries = [(0.0, uk[0])]
    for i in range(1, len(uk)):
        boundaries.append((uk[i - 1], uk[i]))

    new_depth_rows = []
    for layer_idx, (d_from, d_to) in enumerate(boundaries):
        # First layer uses the base row style; others use the continuation style
        template_row = depth_row_base if layer_idx == 0 else depth_row_cont
        row = copy.deepcopy(template_row)
        cells = row.findall(_w("tc"))

        # col0 – Geologische Identifikation: leave empty
        _clear_cell_text(cells[0])

        # col1 – depth from
        _set_cell_text(cells[1], _format_depth(d_from))

        # col2 – dash (already "–" in template, but ensure it)
        _set_cell_text(cells[2], "–")

        # col3 – depth to  (magenta = to-be-filled colour, but we fill it)
        _set_cell_text(cells[3], _format_depth(d_to), color="FF00FF")

        # col4 – Materialbeschreibung: leave empty
        _clear_cell_text(cells[4])

        # col5 – Probe
        probe_str = probe_per_layer[layer_idx] if layer_idx < len(probe_per_layer) else ""
        _set_cell_text(cells[5], probe_str if probe_str else "–")

        new_depth_rows.append(row)

    return new_depth_rows


def build_sounding_block(
    title_para_template,
    table_template,
    sounding: dict,
) -> tuple:
    """
    Return (title_paragraph, filled_table) for one sounding.
    Both are deep copies of the templates with values substituted.
    """
    import xml.etree.ElementTree as ET

    # -- Title paragraph --
    title_para = copy.deepcopy(title_para_template)
    runs = title_para.findall(_w("r"))
    # Run 0: "Sondierschacht" (keep as-is)
    # Run 1: label (currently "26-10")
    if len(runs) >= 2:
        _set_run_text(runs[1], sounding["label"])

    # -- Table --
    tbl = copy.deepcopy(table_template)
    rows = tbl.findall(_w("tr"))

    # Row 3: Ausführungsdatum
    if sounding["date"]:
        cells = rows[3].findall(_w("tc"))
        _set_cell_text(cells[1], sounding["date"], color="FF00FF")

    # Row 4: Koordinaten
    coord_str = (
        f"{_format_coord(sounding['x'])} / {_format_coord(sounding['y'])}"
    )
    cells = rows[4].findall(_w("tc"))
    _set_cell_text(cells[1], coord_str, color="FF00FF")

    # Row 5: Kote OK Terrain  (value + " m ü.M.")
    kote_str = _format_kote(sounding["z"])
    cells = rows[5].findall(_w("tc"))
    _clear_cell_text(cells[1])
    p = cells[1].find(_w("p"))
    # Build two runs: value (magenta) + " m ü.M." (green)
    r1 = ET.SubElement(p, _w("r"))
    rpr1 = ET.SubElement(r1, _w("rPr"))
    ET.SubElement(rpr1, _w("color")).set(_w("val"), "FF00FF")
    t1 = ET.SubElement(r1, _w("t"))
    t1.text = kote_str + " "
    t1.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    r2 = ET.SubElement(p, _w("r"))
    rpr2 = ET.SubElement(r2, _w("rPr"))
    ET.SubElement(rpr2, _w("color")).set(_w("val"), "008000")
    t2 = ET.SubElement(r2, _w("t"))
    t2.text = "m ü.M."

    # Rows 9-12: replace depth rows with generated ones
    # Identify depth rows by position (rows 9-12 are the 4 template depth rows)
    depth_rows_new = _build_depth_rows(tbl, sounding)

    # Remove old depth rows (indices 9, 10, 11, 12)
    for row in list(rows[9:13]):
        tbl.remove(row)

    # Insert new depth rows at the same position (before row 13, now row 9)
    row_13_ref = list(tbl.findall(_w("tr")))[9]  # separator row after depths
    for new_row in reversed(depth_rows_new):
        row_13_ref.addprevious(new_row) if hasattr(row_13_ref, "addprevious") else None

    # lxml vs stdlib fallback: use list insertion
    all_rows_now = list(tbl.findall(_w("tr")))
    # The table children include trPr and tr; work with tbl children directly
    tbl_children = list(tbl)
    # Find position of what was row 13 (now row 9 after removal)
    # It's the separator (single-cell empty row before Wasserzutritte)
    # Re-acquire after removal
    rows_after = tbl.findall(_w("tr"))
    # rows_after[9] is now the separator row
    sep_row = rows_after[9]
    sep_idx = list(tbl).index(sep_row)
    for new_row in reversed(depth_rows_new):
        tbl.insert(sep_idx, new_row)

    return title_para, tbl


# ---------------------------------------------------------------------------
# 6. Assemble the output document
# ---------------------------------------------------------------------------

def generate(
    gps_path: str,
    vorlage_path: str,
    output_path: str,
) -> None:
    """
    Main entry point: read inputs, clone+fill one block per sounding,
    write output docx.
    """
    import xml.etree.ElementTree as ET
    from zipfile import ZipFile
    import tempfile
    import os

    # Read soundings
    soundings = read_gps(gps_path)
    if not soundings:
        print("No BS soundings found in GPS file.", file=sys.stderr)
        return

    print(f"Found {len(soundings)} BS sounding(s): {[s['label'] for s in soundings]}")

    # Unpack the Vorlage to a temp dir
    tmp_dir = Path(tempfile.mkdtemp())
    vorlage_src = Path(vorlage_path)
    # Use the skills unpack script if available, otherwise manual unzip
    skills_unpack = Path("/mnt/skills/public/docx/scripts/office/unpack.py")
    skills_pack   = Path("/mnt/skills/public/docx/scripts/office/pack.py")

    import subprocess
    unpack_dir = tmp_dir / "unpacked"
    subprocess.run(
        [sys.executable, str(skills_unpack), str(vorlage_src), str(unpack_dir)],
        check=True,
        capture_output=True,
    )

    doc_xml_path = unpack_dir / "word" / "document.xml"
    tree = ET.parse(str(doc_xml_path))
    root = tree.getroot()

    # Register all namespaces to avoid ns0: mangling
    namespaces = {
        "wpc": "http://schemas.microsoft.com/office/word/2010/wordprocessingCanvas",
        "cx":  "http://schemas.microsoft.com/office/drawing/2014/chartex",
        "mc":  "http://schemas.openxmlformats.org/markup-compatibility/2006",
        "aink":"http://schemas.microsoft.com/office/drawing/2016/ink",
        "am3d":"http://schemas.microsoft.com/office/drawing/2017/model3d",
        "o":   "urn:schemas-microsoft-com:office:office",
        "oel": "http://schemas.microsoft.com/office/2019/extlst",
        "r":   "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "m":   "http://schemas.openxmlformats.org/officeDocument/2006/math",
        "v":   "urn:schemas-microsoft-com:vml",
        "wp14":"http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing",
        "wp":  "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
        "w10": "urn:schemas-microsoft-com:office:word",
        "w":   "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "w14": "http://schemas.microsoft.com/office/word/2010/wordml",
        "w15": "http://schemas.microsoft.com/office/word/2012/wordml",
        "w16cex":"http://schemas.microsoft.com/office/word/2018/wordml/cex",
        "w16cid":"http://schemas.microsoft.com/office/word/2016/wordml/cid",
        "w16": "http://schemas.microsoft.com/office/word/2018/wordml",
        "w16sdtdh":"http://schemas.microsoft.com/office/word/2020/wordml/sdtdatahash",
        "w16se":"http://schemas.microsoft.com/office/word/2015/wordml/symex",
        "wpg": "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup",
        "wpi": "http://schemas.microsoft.com/office/word/2010/wordprocessingInk",
        "wne": "http://schemas.microsoft.com/office/word/2006/wordml",
        "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
        "xml": "http://www.w3.org/XML/1998/namespace",
    }
    for prefix, uri in namespaces.items():
        ET.register_namespace(prefix, uri)
    ET.register_namespace("", "http://schemas.openxmlformats.org/wordprocessingml/2006/main")

    body = root.find(f"{{{W}}}body")

    # Find the Sondierschacht template (title + table)
    title_idx, table_idx = _find_schacht_template(body)
    body_children = list(body)
    title_para_template = body_children[title_idx]
    table_template      = body_children[table_idx]

    # Collect all body children BEFORE the template block
    # We'll build a new body with: header stuff + one block per sounding + rest

    # Find where the Kernbohrung template starts (first template = index 0 area)
    # We want to keep everything up to and including the page-break before our
    # Sondierschacht section — but for simplicity, we'll REPLACE the entire body
    # content with: doc header block + generated sounding blocks.

    # Strategy: keep children[0] (header table) and children[1] (Kernbohrung title)
    # only if they exist before our Sondierschacht; otherwise just insert at top.
    # Actually cleanest: build a fresh sequence =
    #   [0..title_idx-1]  (cover page/header)
    #   + N × (title_para + table + page_break_para)
    #   + sectPr  (last element, required)

    # Collect elements before the Sondierschacht title
    pre_elements  = body_children[:title_idx]
    # sectPr is always last child of body
    sect_pr = body.find(f"{{{W}}}sectPr")

    # Remove everything from body
    for child in list(body):
        body.remove(child)

    # Re-add pre-elements
    for el in pre_elements:
        body.append(el)

    # Build page-break paragraph (to separate sounding blocks)
    def _page_break_para():
        import xml.etree.ElementTree as ET
        p = ET.Element(_w("p"))
        r = ET.SubElement(p, _w("r"))
        br = ET.SubElement(r, _w("br"))
        br.set(_w("type"), "page")
        return p

    # Add one block per sounding
    for i, sounding in enumerate(soundings):
        title_para, filled_table = build_sounding_block(
            title_para_template,
            table_template,
            sounding,
        )
        body.append(title_para)
        body.append(filled_table)
        if i < len(soundings) - 1:
            body.append(_page_break_para())

    # Re-add sectPr
    if sect_pr is not None:
        body.append(sect_pr)

    # Write modified XML back
    tree.write(
        str(doc_xml_path),
        encoding="UTF-8",
        xml_declaration=True,
    )

    # Pack back to docx
    out_path = Path(output_path)
    subprocess.run(
        [sys.executable, str(skills_pack),
         str(unpack_dir), str(out_path),
         "--original", str(vorlage_src),
         "--validate", "false"],
        check=True,
        capture_output=True,
    )

    # Cleanup
    shutil.rmtree(tmp_dir, ignore_errors=True)
    print(f"Written: {out_path}")


# ---------------------------------------------------------------------------
# 7. CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Fill Sondierungsprotokoll template from GPS Excel data."
    )
    parser.add_argument(
        "--gps",
        default="/mnt/user-data/uploads/250732_GPS_Datei_ergänzt.xlsx",
        help="Path to GPS Excel file",
    )
    parser.add_argument(
        "--vorlage",
        default="/mnt/user-data/uploads/Vorlage_Sondierungen.docx",
        help="Path to Vorlage_Sondierungen.docx",
    )
    parser.add_argument(
        "--output",
        default="/mnt/user-data/outputs/Sondierungen_filled.docx",
        help="Output path for filled docx",
    )
    args = parser.parse_args()
    generate(args.gps, args.vorlage, args.output)


if __name__ == "__main__":
    main()
