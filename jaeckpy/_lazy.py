"""
Verzögertes Laden der Unterpakete: ``import jaeckpy`` funktioniert auch ohne GDAL, QGIS, pdfplumber usw., solange diese Teile nicht verwendet werden.
"""

# Standard libraries
import importlib
from types import ModuleType
from typing import Any, Callable, Dict, List


def lazy_getattr(
        package: str,
        attributes: Dict[str, str],
    ) -> Callable[[str], Any]:
    """
    Erstellt ein ``__getattr__`` für ein Modul, das Namen erst beim ersten Zugriff importiert.

    :param package:     Name des Pakets (``__name__``)
    :type package:      str
    :param attributes:  Name -> relatives Modul, z.B. {"Surface": ".surface"}; endet der Wert mit
                        ":" (z.B. ".surface:"), wird das Modul selbst zurückgegeben
    :type attributes:   dict

    :return:            Funktion für ``__getattr__``
    :rtype:             Callable
    """
    def __getattr__(name: str) -> Any:
        if name not in attributes:
            raise AttributeError(f"module {package!r} has no attribute {name!r}")
        target = attributes[name]
        if target.endswith(":"):
            return importlib.import_module(target[:-1], package)
        module: ModuleType = importlib.import_module(target, package)
        return getattr(module, name)

    return __getattr__


def lazy_dir(
        module_globals: Dict[str, Any],
        attributes: Dict[str, str],
    ) -> Callable[[], List[str]]:
    """
    Erstellt ein ``__dir__``, das auch die verzögert geladenen Namen auflistet (für die
    Autovervollständigung in Jupyter).

    :param module_globals:  ``globals()`` des Moduls
    :type module_globals:   dict
    :param attributes:      verzögert geladene Namen (siehe :func:`lazy_getattr`)
    :type attributes:       dict

    :return:                Funktion für ``__dir__``
    :rtype:                 Callable
    """
    def __dir__() -> List[str]:
        public = {name for name in module_globals if not name.startswith("_")}
        return sorted(public | set(attributes))

    return __dir__
