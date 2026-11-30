"""
JaeckPy: Python-Werkzeuge für Geologie, Hydrogeologie und GIS bei der Dr. Heinrich Jäckli AG.

Unterpakete (werden erst bei Gebrauch geladen; man braucht also nur die Abhängigkeiten
der Teile, die man verwendet, z.B. ``QGis`` nur in QGIS, ``Geo`` braucht GDAL):

======================  ==========================  ==============================================
Name                    Modul                       Inhalt
======================  ==========================  ==============================================
``jaeckpy.GWData``      ``jaeckpy.gwdata``          Grundwassermessungen, Logger, Pumpversuche
``jaeckpy.Maps``        ``jaeckpy.maps``            Isohypsen, massstäbliche Karten, WMS
``jaeckpy.Geo``         ``jaeckpy.geo``             Raster/Vektor, Geländeanalyse, Koordinaten
``jaeckpy.QGis``        ``jaeckpy.qgis_tools``      QGIS-Layouts, KdP/IK/GK, Darstellung
``jaeckpy.Reports``     ``jaeckpy.reports``         Bohrprofile (PDF) -> Word-Berichte, Baugrundwerte
``jaeckpy.PDF``         ``jaeckpy.pdf``             PDFs zusammenfügen und verkleinern
``jaeckpy.func``        ``jaeckpy.func``            Verschiedenes
======================  ==========================  ==============================================

Beispiel::

    import jaeckpy as jp

    gw = jp.GWData.GroundwaterData("Messungen.xlsx")
    map_plot, surface = gw.plot_isohypsen_map("14.07.2017 10:00", method="rbf")
"""
# Standard libraries
import importlib as _importlib
import sys as _sys
from typing import List as _List

# Local libraries
from ._lazy import lazy_dir as _lazy_dir, lazy_getattr as _lazy_getattr

__version__ = "0.2.0"

#: Capitalised aliases -> subpackages (lower-case module names, as PEP 8 recommends).
_LAZY = {
    "GWData": ".gwdata:",
    "Maps": ".maps:",
    "Geo": ".geo:",
    "QGis": ".qgis_tools:",
    "Reports": ".reports:",
    "PDF": ".pdf:",
    "func": ".func:",
    # lower-case names work too
    "gwdata": ".gwdata:",
    "maps": ".maps:",
    "geo": ".geo:",
    "qgis_tools": ".qgis_tools:",
    "reports": ".reports:",
    "pdf": ".pdf:",
}

__getattr__ = _lazy_getattr(__name__, _LAZY)
__dir__ = _lazy_dir(globals(), _LAZY)
__all__ = ["GWData", "Maps", "Geo", "QGis", "Reports", "PDF", "func", "reload"]


def reload() -> _List[str]:
    """
    Lädt alle bereits importierten jaeckpy-Module neu, z.B. nach Änderungen am Code, während
    QGIS oder Jupyter läuft.

    :return:    Namen der neu geladenen Module
    :rtype:     list of str
    """
    names = sorted(
        (name for name in _sys.modules if name == __name__ or name.startswith(__name__ + ".")),
        key=lambda name: name.count("."),
        reverse=True,
    )
    for name in names:
        _importlib.reload(_sys.modules[name])

    return names
