"""
PDFs zusammenfügen: ganze Ordner, oder eine Liste von Dateien mit Verkleinerung der Bilder (speicherschonend, Datei für Datei).
"""

# Standard libraries
import os
import re
from pathlib import Path
from typing import List, Sequence, Tuple, Union

# Type aliases
PathLike = Union[str, Path]


def merge_pdfs_from_folder(
        input_folder: PathLike,
        output_file: PathLike = "merged.pdf",
        verbose: bool = True,
    ) -> Path:
    """
    Sucht alle PDFs in einem Ordner (inkl. Unterordner) und fügt sie zu einem PDF zusammen,
    sortiert nach Unterordner und Dateiname. Nicht lesbare Dateien werden übersprungen.

    :param input_folder:        Ordner
    :type input_folder:         str, pathlib.Path
    :param output_file:         Ziel-PDF (Standard: "merged.pdf" im aktuellen Ordner)
    :type output_file:          str, pathlib.Path
    :param verbose:             Fortschritt ausgeben (Standard: True)
    :type verbose:              bool

    :return:                    Pfad des PDFs
    :rtype:                     pathlib.Path

    :raises NotADirectoryError: wenn der Ordner nicht existiert
    :raises ValueError:         wenn keine PDFs gefunden werden
    """
    from pypdf import PdfReader, PdfWriter

    root = Path(input_folder).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"'{root}' is not a valid directory.")

    # Find and sort all PDFs by subfolder, then filename
    pdf_files = sorted(root.rglob("*.pdf"), key=lambda p: (p.parent, p.name))

    if not pdf_files:
        raise ValueError(f"No PDF files found under '{root}'.")

    output_path = Path(output_file).resolve()

    if verbose:
        print(f"Found {len(pdf_files)} PDF(s) in '{root}':")

    writer = PdfWriter()
    total_pages = 0
    merged_count = 0

    for pdf_path in pdf_files:
        try:
            reader = PdfReader(str(pdf_path))
            num_pages = len(reader.pages)
            for page in reader.pages:
                writer.add_page(page)
            total_pages += num_pages
            merged_count += 1
            if verbose:
                rel = pdf_path.relative_to(root)
                print(f"  ✓ {rel}  ({num_pages} page{'s' if num_pages != 1 else ''})")
        except Exception as e:
            if verbose:
                print(f"  ✗ Skipping '{pdf_path.name}': {e}")

    with open(output_path, "wb") as f:
        writer.write(f)

    if verbose:
        print(f"\n✅ Merged {merged_count} PDFs ({total_pages} total pages) → {output_path}")

    return output_path


def find_pdfs(folder: PathLike) -> List[str]:
    """
    Sucht alle PDFs in einem Ordner (inkl. Unterordner).

    :param folder:  Ordner
    :type folder:   str, pathlib.Path

    :return:        Pfade (unsortiert)
    :rtype:         list of str
    """
    pdf_files = []
    for root, _, files in os.walk(folder):
        for name in files:
            if name.lower().endswith(".pdf"):
                pdf_files.append(os.path.join(root, name))
    return pdf_files


def hazard_map_sort_key(path: PathLike) -> Tuple[str, str, int]:
    """
    Sortierschlüssel (Region, Prozess, Wiederkehrperiode) für Gefahrenkarten-PDFs mit Namen
    ``<Region>_<Prozess>_HQ<Jahre>.pdf`` (z.B. "Bäretswil Nord_Hm_HQ30.pdf") oder
    ``<Region>_<Prozess>.pdf`` (z.B. "Bäretswil Nord_Rp.pdf", Wiederkehrperiode 0).
    Andere Namen kommen ans Ende (mit Warnung).

    :param path:    PDF
    :type path:     str, pathlib.Path

    :return:        (Region, Prozess, Wiederkehrperiode)
    :rtype:         tuple of (str, str, int)
    """
    name = os.path.basename(str(path))
    stem = name[:-4] if name.lower().endswith(".pdf") else name  # strip ".pdf"
    parts = stem.split("_")

    if len(parts) < 2:
        print(f"WARNING: filename does not match expected pattern, sorting last: {name}")
        return ("~", "~", 999999)

    last = parts[-1]
    hq_match = re.match(r"^HQ(\d+)$", last, re.IGNORECASE)

    if hq_match:
        if len(parts) < 3:
            print(f"WARNING: filename does not match expected pattern, sorting last: {name}")
            return ("~", "~", 999999)
        recurrence = int(hq_match.group(1))
        process = parts[-2]
        region = "_".join(parts[:-2])
    else:
        # e.g. "..._Rp.pdf" -> no recurrence interval
        recurrence = 0
        process = last
        region = "_".join(parts[:-1])

    return (region, process, recurrence)


def merge_pdfs_compressed(
        pdf_files: Sequence[PathLike],
        output_file: PathLike,
        target_dpi: int = 200,
        jpeg_quality: int = 85,
        verbose: bool = True,
    ) -> Path:
    """
    Fügt PDFs in der gegebenen Reihenfolge zusammen und verkleinert dabei die Bilder
    (siehe ``jaeckpy.pdf.compress``). Die Dateien werden einzeln verarbeitet, der
    Speicherbedarf richtet sich also nach der grössten Datei. Fehlerhafte Dateien werden
    übersprungen und aufgelistet.

    :param pdf_files:       PDFs in der gewünschten Reihenfolge
    :type pdf_files:        list of str, pathlib.Path
    :param output_file:     Ziel-PDF
    :type output_file:      str, pathlib.Path
    :param target_dpi:      Zielauflösung der Bilder (Standard: 200)
    :type target_dpi:       int
    :param jpeg_quality:    JPEG-Qualität neu kodierter Bilder (Standard: 85)
    :type jpeg_quality:     int
    :param verbose:         Fortschritt und Grössen ausgeben (Standard: True)
    :type verbose:          bool

    :return:                Pfad des PDFs
    :rtype:                 pathlib.Path
    """
    import pikepdf

    from .compress import downsample_images_in_place

    output_pdf = pikepdf.new()
    total_downsampled = 0
    total_untouched = 0
    total_skipped_images = 0
    failed_files: List[str] = []

    # One file at a time: open -> downsample -> append pages -> close. Peak memory then scales
    # with the largest single file, not with the sum of all files.
    for path in pdf_files:
        if verbose:
            print(f"Processing: {os.path.basename(str(path))}")
        try:
            with pikepdf.open(path) as src:
                n_down, n_un, n_skip = downsample_images_in_place(
                    src, target_dpi=target_dpi, jpeg_quality=jpeg_quality
                )
                total_downsampled += n_down
                total_untouched += n_un
                total_skipped_images += n_skip
                output_pdf.pages.extend(src.pages)
        except Exception as e:
            print(f"  FAILED to process {path}: {e}")
            failed_files.append(str(path))

    if verbose:
        print(f"\nImage downsampling across all files -- "
              f"downsampled: {total_downsampled}, already <= {target_dpi} dpi: {total_untouched}, "
              f"skipped: {total_skipped_images}")
    if failed_files:
        print(f"\nWARNING: {len(failed_files)} file(s) failed and were skipped entirely:")
        for f in failed_files:
            print(f"  {f}")

    output_file = Path(output_file)
    output_pdf.save(output_file)
    output_pdf.close()

    if verbose:
        size_before = sum(os.path.getsize(p) for p in pdf_files if str(p) not in failed_files)
        size_after = os.path.getsize(output_file)
        print(f"\nFinal file: {output_file}")
        print(f"Combined size of source PDFs: {size_before / 1e6:.1f} MB -> {size_after / 1e6:.1f} MB")

    return output_file
