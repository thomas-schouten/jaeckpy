"""
Ordnervorlagen für Projekte.
"""

# Standard libraries
from pathlib import Path
from typing import List, Sequence, Union

# Type aliases
PathLike = Union[str, Path]

#: Default subfolders of a project GIS folder (numbered in this order).
GIS_SUBFOLDERS: List[str] = ["Doku", "Grundlagen", "Geometrie", "Projekte", "Raster", "Datenabgabe"]


def make_gis_folder(
        project_path: PathLike,
        folder: str = "G_GIS",
        subfolders: Sequence[str] = GIS_SUBFOLDERS,
        temp_folder: str = "T_Temp",
    ) -> Path:
    """
    Erstellt den GIS-Ordner eines Projekts: ``<Projekt>/G_GIS`` mit nummerierten Unterordnern
    (0_Doku, 1_Grundlagen, ...) und einem Ordner für temporäre Dateien. Bestehende Ordner
    bleiben unverändert.

    :param project_path:    Projektordner
    :type project_path:     str, pathlib.Path
    :param folder:          Name des GIS-Ordners (Standard: "G_GIS")
    :type folder:           str
    :param subfolders:      Unterordner, in dieser Reihenfolge nummeriert (Standard: ``GIS_SUBFOLDERS``)
    :type subfolders:       list of str
    :param temp_folder:     Ordner für temporäre Dateien; "" = keiner (Standard: "T_Temp")
    :type temp_folder:      str

    :return:                Pfad des GIS-Ordners
    :rtype:                 pathlib.Path
    """
    main_dir = Path(project_path) / folder
    main_dir.mkdir(parents=True, exist_ok=True)

    for i, subfolder in enumerate(subfolders):
        (main_dir / f"{i}_{subfolder}").mkdir(exist_ok=True)

    if temp_folder:
        (main_dir / temp_folder).mkdir(exist_ok=True)

    return main_dir
