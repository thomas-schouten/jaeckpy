"""
Erstellt Tabelle 2 (Baugrundwerte für ungestörte Verhältnisse) als Word-XML, mit denselben
Spaltenbreiten, Zellformaten und Kategoriezeilen wie in Untergrund_vorlage.docx.
"""

# Standard libraries
from typing import Any, Dict, Optional, Sequence


def esc(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))


def _hcell(text_runs, w, vmerge=False, gridspan=None, jc='center'):
    vm = '<w:vMerge w:val="restart"/>' if vmerge else ''
    gs = f'<w:gridSpan w:val="{gridspan}"/>' if gridspan else ''
    jc_xml = f'<w:jc w:val="{jc}"/>' if jc else ''
    return (f'        <w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{vm}{gs}'
            f'<w:tcBorders>'
            f'<w:top w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'</w:tcBorders>'
            f'<w:shd w:val="pct15" w:color="000000" w:fill="FFFFFF"/></w:tcPr>\n'
            f'          <w:p><w:pPr><w:pStyle w:val="TabellentextTitel"/>'
            f'<w:spacing w:line="220" w:lineRule="auto"/>{jc_xml}'
            f'<w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
            f'</w:pPr>{text_runs}</w:p>\n        </w:tc>\n')


def _hcell_cont(w, gridspan=None):
    gs = f'<w:gridSpan w:val="{gridspan}"/>' if gridspan else ''
    return (f'        <w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/><w:vMerge/>{gs}'
            f'<w:tcBorders>'
            f'<w:top w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'</w:tcBorders>'
            f'<w:shd w:val="pct15" w:color="000000" w:fill="FFFFFF"/></w:tcPr>\n'
            f'          <w:p><w:pPr><w:pStyle w:val="TabellentextTitel"/>'
            f'<w:spacing w:before="0" w:after="0" w:line="220" w:lineRule="auto"/>'
            f'<w:rPr><w:b w:val="0"/><w:color w:val="000000"/>'
            f'<w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr></w:pPr></w:p>\n'
            f'        </w:tc>\n')


def _ht(t):
    return (f'<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="19"/>'
            f'<w:szCs w:val="19"/></w:rPr><w:t>{esc(t)}</w:t></w:r>')


def _build_header():
    row1 = ('      <w:tr><w:trPr><w:cantSplit/></w:trPr>\n'
            + _hcell(_ht('Bodenbeschreibung'), 2551, vmerge=True, jc=None)
            + _hcell(_ht('Raumlast'), 1106, vmerge=True)
            + _hcell(_ht('Kohäsion'), 1106, vmerge=True)
            + _hcell(_ht('Reibungs-winkel'), 1106, vmerge=True)
            + _hcell(_ht('Zusammendrückungsmodul'), 2664, gridspan=2)
            + '      </w:tr>\n')

    row2 = ('      <w:tr><w:trPr><w:cantSplit/></w:trPr>\n'
            + _hcell_cont(2551)
            + _hcell_cont(1106)
            + _hcell_cont(1106)
            + _hcell_cont(1106)
            + _hcell(_ht('Erstbelastung'), 1332)
            + _hcell(_ht('Wiederbelast.'), 1332)
            + '      </w:tr>\n')

    row3 = ('      <w:tr><w:trPr><w:cantSplit/></w:trPr>\n'
            + _hcell_cont(2551)
            + _hcell_cont(1106)
            + _hcell(_ht("c'"), 1106)
            + _hcell(_ht('\u03c6\''), 1106)
            + _hcell(_ht('ME'), 1332)
            + _hcell(_ht("ME'"), 1332)
            + '      </w:tr>\n')

    row4 = ('      <w:tr><w:trPr><w:cantSplit/></w:trPr>\n'
            + _hcell_cont(2551)
            + _hcell(_ht('[kN/m\u00b3]'), 1106)
            + _hcell(_ht('[kN/m\u00b2]'), 1106)
            + _hcell(_ht('[\u00b0]'), 1106)
            + _hcell(_ht('[MN/m\u00b2]'), 1332)
            + _hcell(_ht('[MN/m\u00b2]'), 1332)
            + '      </w:tr>\n')

    return row1 + row2 + row3 + row4


def _category_row():
    """Empty cells matching the category-heading row pattern, 5 blank cells + label."""
    def blank(w):
        return (f'        <w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                f'<w:tcBorders>'
                f'<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
                f'<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
                f'</w:tcBorders></w:tcPr>\n'
                f'          <w:p><w:pPr><w:pStyle w:val="Tabellentext"/>'
                f'<w:spacing w:after="20" w:line="220" w:lineRule="auto"/>'
                f'<w:jc w:val="center"/>'
                f'<w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
                f'</w:pPr></w:p>\n        </w:tc>\n')
    return blank, blank


def category_row(category_name: str) -> str:
    """
    Kursive Kategoriezeile (Schichtname) von Tabelle 2 als XML.

    :param category_name:   Schichtname
    :type category_name:    str

    :return:                XML
    :rtype:                 str
    """
    label_cell = (
        f'        <w:tc><w:tcPr><w:tcW w:w="2551" w:type="dxa"/>'
        f'<w:tcBorders>'
        f'<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
        f'<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
        f'</w:tcBorders></w:tcPr>\n'
        f'          <w:p><w:pPr><w:pStyle w:val="Tabellentext"/>'
        f'<w:tabs><w:tab w:val="left" w:pos="114"/></w:tabs>'
        f'<w:spacing w:after="20" w:line="220" w:lineRule="auto"/>'
        f'<w:ind w:left="114" w:hanging="1"/>'
        f'<w:rPr><w:i/><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
        f'</w:pPr>'
        f'<w:r><w:rPr><w:i/><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
        f'<w:t>{esc(category_name)}</w:t></w:r></w:p>\n        </w:tc>\n'
    )

    def blank(w):
        return (f'        <w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                f'<w:tcBorders>'
                f'<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
                f'<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
                f'</w:tcBorders></w:tcPr>\n'
                f'          <w:p><w:pPr><w:pStyle w:val="Tabellentext"/>'
                f'<w:spacing w:after="20" w:line="220" w:lineRule="auto"/>'
                f'<w:jc w:val="center"/>'
                f'<w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
                f'</w:pPr></w:p>\n        </w:tc>\n')

    return ('      <w:tr><w:trPr><w:cantSplit/></w:trPr>\n'
            + label_cell
            + blank(1106) + blank(1106) + blank(1106) + blank(1332) + blank(1332)
            + '      </w:tr>\n')


def data_row(
        material_desc: str,
        raumlast: Any,
        kohaesion: Any,
        phi: Any,
        me: Any,
        me_prime: Any,
    ) -> str:
    """
    Datenzeile von Tabelle 2 als XML.

    :param material_desc:   Bodenbeschreibung
    :type material_desc:    str
    :param raumlast:        Raumlast
    :type raumlast:         str
    :param kohaesion:       Kohäsion
    :type kohaesion:        str
    :param phi:             Reibungswinkel
    :type phi:              str
    :param me:              ME-Wert
    :type me:               str
    :param me_prime:        ME'-Wert
    :type me_prime:         str

    :return:                XML
    :rtype:                 str
    """
    def desc_cell():
        return (
            f'        <w:tc><w:tcPr><w:tcW w:w="2551" w:type="dxa"/>'
            f'<w:tcBorders>'
            f'<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'</w:tcBorders></w:tcPr>\n'
            f'          <w:p><w:pPr><w:pStyle w:val="Tabellentext"/>'
            f'<w:tabs><w:tab w:val="left" w:pos="255"/></w:tabs>'
            f'<w:spacing w:before="20" w:line="220" w:lineRule="auto"/>'
            f'<w:ind w:left="255" w:hanging="142"/>'
            f'<w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
            f'</w:pPr>'
            f'<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
            f'<w:t>\u2013</w:t><w:tab/><w:t>{esc(material_desc)}</w:t></w:r></w:p>\n        </w:tc>\n'
        )

    def val_cell(val, w):
        text = '\u2013' if val is None else str(val)
        return (
            f'        <w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
            f'<w:tcBorders>'
            f'<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            f'</w:tcBorders></w:tcPr>\n'
            f'          <w:p><w:pPr><w:pStyle w:val="Tabellentext"/>'
            f'<w:spacing w:before="20" w:line="220" w:lineRule="auto"/>'
            f'<w:jc w:val="center"/>'
            f'<w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
            f'</w:pPr>'
            f'<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
            f'<w:t>{esc(text)}</w:t></w:r></w:p>\n        </w:tc>\n'
        )

    return ('      <w:tr><w:trPr><w:cantSplit/></w:trPr>\n'
            + desc_cell()
            + val_cell(raumlast, 1106)
            + val_cell(kohaesion, 1106)
            + val_cell(phi, 1106)
            + val_cell(me, 1332)
            + val_cell(me_prime, 1332)
            + '      </w:tr>\n')


def build_tabelle2(layer_results: Sequence[Optional[Dict[str, Any]]]) -> str:
    """
    Erstellt Tabelle 2 aus den Zeilen von ``baugrundwerte.estimate_baugrundwerte``. Jede
    Kategorie (Schichtname) erhält eine eigene Kategoriezeile; als Bodenbeschreibung steht
    immer die beobachtete Beschreibung. None-Einträge (kein Treffer) werden übersprungen.

    :param layer_results:   Zeilen
    :type layer_results:    list of dict

    :return:                XML der Tabelle
    :rtype:                 str
    """
    caption = (
        '    <w:p><w:pPr><w:pStyle w:val="Beschriftung"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve">Tabelle 2: </w:t>'
        '<w:tab/><w:t>Baugrundwerte f\u00fcr ungest\u00f6rte Verh\u00e4ltnisse </w:t></w:r>\n'
        '    </w:p>\n'
        '    <w:p><w:pPr><w:pStyle w:val="Ergnzungberschrift"/>'
        '<w:tabs><w:tab w:val="left" w:pos="1134"/></w:tabs>'
        '<w:spacing w:line="220" w:lineRule="auto"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve">(gesch\u00e4tzte Mittelwerte X</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="16"/></w:rPr><w:t>m</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve">, in Klammer Extremwerte X</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="16"/></w:rPr><w:t>extr</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/></w:rPr><w:t>)</w:t></w:r>\n'
        '    </w:p>\n'
    )

    rows = _build_header()

    last_category = None
    for r in layer_results:
        if r is None:
            continue
        cat = r['category']
        if cat != last_category:
            rows += category_row(cat)
            last_category = cat
        rows += data_row(
            r['material_desc'], r['raumlast'],
            r['kohaesion'], r['phi'], r['me'], r['me_prime']
        )

    table = (
        '    <w:tbl>\n'
        '      <w:tblPr><w:tblW w:w="8533" w:type="dxa"/>'
        '<w:tblInd w:w="992" w:type="dxa"/><w:tblLayout w:type="fixed"/>'
        '<w:tblCellMar><w:left w:w="28" w:type="dxa"/>'
        '<w:right w:w="28" w:type="dxa"/></w:tblCellMar>'
        '<w:tblCaption w:val="Baugrundwerte"/></w:tblPr>\n'
        '      <w:tblGrid>'
        '<w:gridCol w:w="2551"/><w:gridCol w:w="1106"/>'
        '<w:gridCol w:w="1106"/><w:gridCol w:w="1106"/>'
        '<w:gridCol w:w="1332"/><w:gridCol w:w="1332"/></w:tblGrid>\n'
        f'{rows}    </w:tbl>\n'
    )

    units_note = (
        '    <w:p><w:pPr><w:pStyle w:val="Beschreibungstext"/>'
        '<w:rPr><w:i/><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:i/><w:color w:val="000000"/></w:rPr>'
        '<w:t>Umrechnung Einheiten:</w:t></w:r>\n'
        '    </w:p>\n'
        '    <w:p><w:pPr><w:pStyle w:val="Beschreibungstext"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve">1 kN/m\u00b3 = 0.1 t/m\u00b3'
        '         1 kN/m\u00b2 = 0.1 t/m\u00b2 = 0.01 kg/cm\u00b2'
        '         1 MN/m\u00b2 = 100 t/m\u00b2 =10 kg/cm\u00b2</w:t></w:r>\n'
        '    </w:p>\n'
    )

    formula_note = (
        '    <w:p><w:pPr><w:pStyle w:val="Beschreibungstext"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t>F\u00fcr die Bestimmung der charakteristischen Werte X</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="16"/></w:rPr><w:t>k</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve"> kann folgende Formel verwendet werden:</w:t></w:r>\n'
        '    </w:p>\n'
        '    <w:p><w:pPr><w:pStyle w:val="Beschreibungstext"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t>X</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="16"/></w:rPr><w:t>k</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve"> = X</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="16"/></w:rPr><w:t>m</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve"> \u2013 \u03b3 (X</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="16"/></w:rPr><w:t>m</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/></w:rPr><w:t xml:space="preserve"> \u2013 X</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/><w:sz w:val="16"/></w:rPr><w:t>extr</w:t></w:r>'
        '<w:r><w:rPr><w:color w:val="000000"/></w:rPr><w:t>)</w:t></w:r>\n'
        '    </w:p>\n'
        '    <w:p><w:pPr><w:pStyle w:val="Beschreibungstext"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t>Faktor f\u00fcr Zuverl\u00e4ssigkeit \u03b3:</w:t></w:r>\n'
        '    </w:p>\n'
        '    <w:p><w:pPr><w:pStyle w:val="Beschreibungstext"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve">\u03b3 = 0.40  f\u00fcr Koh\u00e4sion c\' (berechneter Wert ist auf die ganze '
        'Zahl abzurunden)</w:t></w:r>\n'
        '    </w:p>\n'
        '    <w:p><w:pPr><w:pStyle w:val="Beschreibungstext"/>'
        '<w:rPr><w:color w:val="000000"/></w:rPr></w:pPr>\n'
        '      <w:r><w:rPr><w:color w:val="000000"/></w:rPr>'
        '<w:t xml:space="preserve">\u03b3 = 0.20  f\u00fcr \u00fcbrige Parameter</w:t></w:r>\n'
        '    </w:p>\n'
    )

    return caption + table + units_note + formula_note
