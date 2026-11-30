"""
Word-Dateien (.docx) entpacken und wieder zusammenpacken, um das XML als Text zu bearbeiten.

- :func:`unpack_docx` entpackt und setzt jedes öffnende XML-Element auf eine eigene Zeile,
  damit der Code das XML zeilenweise durchsuchen kann. Text in den Elementen bleibt unverändert.
- :func:`pack_docx` macht das rückgängig und packt den Ordner wieder als Word-Datei.
"""

# Standard libraries
import os
import re
import zipfile
from pathlib import Path
from typing import Union

# Type aliases
PathLike = Union[str, Path]

_BETWEEN_TAGS = re.compile(r">(?=<[^/])")          # '>' followed by an opening tag
_INSERTED_BREAKS = re.compile(r">\s*\n\s*<")        # whitespace-only gaps between tags


def unpack_docx(
        docx_path: PathLike,
        out_dir: PathLike,
        split_tags: bool = True,
    ) -> Path:
    """
    Entpackt eine Word-Datei in einen Ordner.

    :param docx_path:   Word-Datei
    :type docx_path:    str, pathlib.Path
    :param out_dir:     Zielordner (wird bei Bedarf erstellt)
    :type out_dir:      str, pathlib.Path
    :param split_tags:  XML-Elemente auf eigene Zeilen setzen (Standard: True)
    :type split_tags:   bool

    :return:            Zielordner
    :rtype:             pathlib.Path
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(docx_path) as zf:
        zf.extractall(out_dir)

    if split_tags:
        for path in out_dir.rglob("*"):
            if path.suffix in (".xml", ".rels") and path.is_file():
                text = path.read_text(encoding="utf-8")
                path.write_text(_BETWEEN_TAGS.sub(">\n", text), encoding="utf-8")

    return out_dir


def pack_docx(
        unpacked_dir: PathLike,
        docx_path: PathLike,
        join_tags: bool = True,
    ) -> Path:
    """
    Packt einen entpackten Ordner wieder als Word-Datei.

    :param unpacked_dir:    Ordner (aus :func:`unpack_docx`)
    :type unpacked_dir:     str, pathlib.Path
    :param docx_path:       Ziel-Word-Datei
    :type docx_path:        str, pathlib.Path
    :param join_tags:       Zeilenumbrüche zwischen XML-Elementen wieder entfernen (Standard: True)
    :type join_tags:        bool

    :return:                Pfad der Word-Datei
    :rtype:                 pathlib.Path
    """
    unpacked_dir = Path(unpacked_dir)
    files = sorted(p for p in unpacked_dir.rglob("*") if p.is_file())
    # Word expects [Content_Types].xml as the first entry
    files.sort(key=lambda p: p.name != "[Content_Types].xml")

    docx_path = Path(docx_path)
    with zipfile.ZipFile(docx_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            arcname = os.path.relpath(path, unpacked_dir).replace(os.sep, "/")
            if join_tags and path.suffix in (".xml", ".rels"):
                text = path.read_text(encoding="utf-8")
                zf.writestr(arcname, _INSERTED_BREAKS.sub("><", text))
            else:
                zf.write(path, arcname)

    return docx_path
