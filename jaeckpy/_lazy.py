"""
Helper for lazy imports, so that ``import jaeckpy`` works without the optional heavy
dependencies (GDAL, QGIS, pdfplumber, ...) of subpackages you do not use.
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
    Function to build a module-level ``__getattr__`` that imports attributes on first access.

    :param package:     name of the package the attributes belong to (``__name__``)
    :type package:      str
    :param attributes:  attribute name -> relative module path, e.g. {"Surface": ".surface"};
                        a value ending in ":" (e.g. ".surface:") returns the module itself
    :type attributes:   dict

    :return:            function suitable as module ``__getattr__``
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
    Function to build a module-level ``__dir__`` that also lists the lazy attributes, so
    tab completion in Jupyter/IPython shows them.

    :param module_globals:  ``globals()`` of the module
    :type module_globals:   dict
    :param attributes:      the lazy attributes (see :func:`lazy_getattr`)
    :type attributes:       dict

    :return:                function suitable as module ``__dir__``
    :rtype:                 Callable
    """
    def __dir__() -> List[str]:
        return sorted(set(module_globals) | set(attributes))

    return __dir__
