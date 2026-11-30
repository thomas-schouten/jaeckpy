"""
Reports: Berichtsteile aus Felddaten erstellen.

.. warning::
   IN ARBEIT (work in progress). Dieser Teil ist noch nicht überarbeitet und nicht mit echten
   Vorlagen getestet. Insbesondere das Entpacken/Packen der Word-Dateien (``docx_io``) ersetzt
   Hilfsskripte, die nur in der Entwicklungsumgebung vorhanden waren, und muss noch geprüft werden.

- ``borehole_to_docx``: Bohrprofile (PDF) -> Word-Bericht (Ausgeführte Arbeiten, Tabelle 1,
  Untergrundverhältnisse, Tabelle 2 Baugrundwerte)
- ``baugrundwerte``: Baugrundwerte pro Schicht schätzen
- ``sondierungen``: Sondierprotokolle aus der GPS-Datei füllen
- ``docx_io``: Word-Dateien entpacken und wieder packen

Beispiel::

    import jaeckpy as jp

    jp.Reports.create_report("Vorlage.docx", ["RS_1.pdf", "RS_2.pdf"], "Bericht.docx")
    jp.Reports.generate_sondierungen("GPS.xlsx", "Vorlage_Sondierungen.docx", "Sondierungen.docx")

Die Vorlage für die Untergrundverhältnisse liegt unter ``jaeckpy.Reports.UNTERGRUND_VORLAGE``.
"""
# Standard libraries
from pathlib import Path

# Local libraries
from .._lazy import lazy_dir, lazy_getattr

#: Stand dieses Unterpakets.
__status__ = "work in progress"

#: Ordner mit den Word-Vorlagen des Pakets.
TEMPLATE_DIR: Path = Path(__file__).parent / "templates"

#: Vorlage mit Untergrundverhältnissen und Tabelle 2 (Baugrundwerte).
UNTERGRUND_VORLAGE: Path = TEMPLATE_DIR / "Untergrund_vorlage.docx"

_LAZY = {
    "borehole_to_docx": ".borehole_to_docx:", "baugrundwerte": ".baugrundwerte:",
    "build_tabelle2": ".build_tabelle2:", "pdf_n10_extraction": ".pdf_n10_extraction:",
    "sondierungen": ".sondierungen:", "docx_io": ".docx_io:",
    "create_report": ".borehole_to_docx", "parse_pdf": ".borehole_to_docx",
    "parse_all_pdfs": ".borehole_to_docx", "check_plausibility": ".borehole_to_docx",
    "estimate_baugrundwerte": ".baugrundwerte",
    "extract_n10_profile": ".pdf_n10_extraction", "layer_mean_n10": ".pdf_n10_extraction",
    "read_gps": ".sondierungen", "unpack_docx": ".docx_io", "pack_docx": ".docx_io",
}

__getattr__ = lazy_getattr(__name__, _LAZY)
__dir__ = lazy_dir(globals(), _LAZY)
__all__ = sorted(_LAZY) + ["TEMPLATE_DIR", "UNTERGRUND_VORLAGE", "generate_sondierungen"]


def generate_sondierungen(gps_path: str, vorlage_path: str, output_path: str) -> None:
    """
    Füllt die Sondierprotokolle aus der GPS-Datei (siehe ``jaeckpy.reports.sondierungen.generate``).

    :param gps_path:        GPS-Datei (.xlsx)
    :type gps_path:         str
    :param vorlage_path:    Vorlage (Vorlage_Sondierungen.docx)
    :type vorlage_path:     str
    :param output_path:     Ziel-Word-Datei
    :type output_path:      str
    """
    from .sondierungen import generate

    generate(gps_path, vorlage_path, output_path)
