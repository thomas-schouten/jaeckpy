r"""
PDF: PDFs zusammenfügen (ganze Ordner, oder in bestimmter Reihenfolge mit Verkleinerung der Bilder).

Beispiel::

    import jaeckpy as jp

    jp.PDF.merge_pdfs_from_folder(r"...\Stollenaufnahmen", "Stollenaufnahmen.pdf")

    files = sorted(jp.PDF.find_pdfs(folder), key=jp.PDF.hazard_map_sort_key)
    jp.PDF.merge_pdfs_compressed(files, "merged.pdf", target_dpi=200)
"""
from .._lazy import lazy_dir, lazy_getattr

_LAZY = {
    "merge": ".merge:", "compress": ".compress:",
    "merge_pdfs_from_folder": ".merge", "find_pdfs": ".merge", "hazard_map_sort_key": ".merge",
    "merge_pdfs_compressed": ".merge",
    "downsample_images_in_place": ".compress", "find_image_display_sizes": ".compress",
}

__getattr__ = lazy_getattr(__name__, _LAZY)
__dir__ = lazy_dir(globals(), _LAZY)
__all__ = sorted(_LAZY)
