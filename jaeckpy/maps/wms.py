"""
WMS-Hintergrundkarten (swisstopo, Kanton Zürich) laden, mit Zwischenspeicher.
"""

# Standard libraries
import hashlib
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

# Third-party libraries
import requests as _requests
from PIL import Image as _Image

# Type aliases
PathLike = Union[str, Path]
Extent = Tuple[float, float, float, float]          # xmin, xmax, ymin, ymax

#: Default folder for cached WMS images.
DEFAULT_CACHE_DIR: Path = Path(".wms_cache")


@dataclass(frozen=True)
class Background:
    """
    Beschreibung einer WMS-Karte als Hintergrund.

    :param url:             WMS-Adresse
    :type url:              str
    :param layers:          WMS-Ebenen, in dieser Reihenfolge gezeichnet (erste = unten)
    :type layers:           list of str
    :param version:         WMS-Version; "1.1.1" vermeidet Achsen-Probleme bei manchen Servern
                            (Standard: "1.3.0")
    :type version:          str
    :param transparent:     transparenter Hintergrund (Standard: True)
    :type transparent:      bool
    :param alpha:           Deckkraft in der Karte (Standard: 1.0)
    :type alpha:            float
    :param zorder:          Zeichenreihenfolge (Standard: 0)
    :type zorder:           float
    :param attribution:     Quellenangabe auf der Karte (Standard: "")
    :type attribution:      str
    :param crs:             Koordinatensystem (Standard: "EPSG:2056", LV95)
    :type crs:              str
    :param extra_params:    zusätzliche WMS-Parameter (Standard: keine)
    :type extra_params:     dict
    """
    url: str
    layers: List[str]
    version: Literal["1.1.1", "1.3.0"] = "1.3.0"
    transparent: bool = True
    alpha: float = 1.0
    zorder: float = 0
    attribution: str = ""
    crs: str = "EPSG:2056"
    extra_params: Dict[str, str] = field(default_factory=dict)

    def with_options(self, **changes: Any) -> "Background":
        """
        Gibt eine Kopie mit geänderten Feldern zurück, z.B. ``alpha=0.3``.

        :param changes:     zu ändernde Felder
        :type changes:      Any

        :return:            geänderte Kopie
        :rtype:             Background
        """
        return replace(self, **changes)


#: Standard backgrounds. The Zürich WMS only draws correctly with WMS 1.1.1.
BACKGROUNDS: Dict[str, Background] = {
    "cadastral": Background(
        url="https://wms.geo.admin.ch/",
        layers=["ch.kantone.cadastralwebmap-farbe"],
        transparent=False, alpha=0.7, zorder=0,
        attribution="© swisstopo / Kantone",
    ),
    "gw_zh": Background(
        url="https://wms.zh.ch/AwelGrundWaMWZHWMS",
        layers=["schotter-grundwasserleiter", "bedeckung-grundwasserleiter"],
        version="1.1.1", transparent=True, alpha=0.5, zorder=1,
        attribution="© GIS-ZH, AWEL",
    ),
    "gw_zh_isohypsen": Background(
        url="https://wms.zh.ch/AwelGrundWaMWZHWMS",
        layers=["isohypsen-mittelwasserstand", "mittelwasserangaben", "fliessrichtungen"],
        version="1.1.1", transparent=True, alpha=1.0, zorder=1.5,
        attribution="© GIS-ZH, AWEL",
    ),
    "orthophoto": Background(
        url="https://wms.geo.admin.ch/",
        layers=["ch.swisstopo.swissimage"],
        transparent=False, alpha=1.0, zorder=0,
        attribution="© swisstopo",
    ),
    "lk25": Background(
        url="https://wms.geo.admin.ch/",
        layers=["ch.swisstopo.pixelkarte-farbe-pk25.noscale"],
        transparent=False, alpha=0.8, zorder=0,
        attribution="© swisstopo",
    ),
}


def get_background(
        background: Union[str, Background],
        **changes: Any,
    ) -> Background:
    """
    Gibt eine Hintergrund-Vorlage aus ``BACKGROUNDS`` zurück, optional mit geänderten Feldern.

    :param background:  Name der Vorlage ("cadastral", "gw_zh", "gw_zh_isohypsen", "orthophoto",
                        "lk25") oder ein `Background`
    :type background:   str, Background
    :param changes:     zu ändernde Felder, z.B. ``alpha=0.3`` oder ``layers=[...]``
    :type changes:      Any

    :return:            Hintergrund
    :rtype:             Background

    :raises KeyError:   bei unbekanntem Namen
    """
    if isinstance(background, str):
        if background not in BACKGROUNDS:
            raise KeyError(f"Unknown background {background!r}. Available: {list(BACKGROUNDS)}")
        background = BACKGROUNDS[background]

    return background.with_options(**changes) if changes else background


def get_wms(
        background: Background,
        extent: Extent,
        width: int,
        height: int,
        image_format: str = "image/png",
        cache_dir: Optional[PathLike] = DEFAULT_CACHE_DIR,
        timeout: float = 60,
    ) -> _Image.Image:
    """
    Lädt ein WMS-Bild für einen Kartenausschnitt. Bilder werden auf der Festplatte
    zwischengespeichert, damit ein erneutes Ausführen den Server nicht wieder abfragt.

    :param background:      Hintergrund
    :type background:       Background
    :param extent:          Ausschnitt (xmin, xmax, ymin, ymax)
    :type extent:           tuple of float
    :param width:           Bildbreite in Pixel
    :type width:            int
    :param height:          Bildhöhe in Pixel
    :type height:           int
    :param image_format:    Bildformat (Standard: "image/png")
    :type image_format:     str
    :param cache_dir:       Ordner für den Zwischenspeicher; None = ohne (Standard: ".wms_cache")
    :type cache_dir:        str, pathlib.Path
    :param timeout:         maximale Wartezeit in s (Standard: 60)
    :type timeout:          float

    :return:                Bild (RGBA)
    :rtype:                 PIL.Image.Image

    :raises RuntimeError:   wenn der Server eine Fehlermeldung statt eines Bilds liefert
    """
    xmin, xmax, ymin, ymax = extent
    params: Dict[str, Union[str, int]] = {
        "SERVICE": "WMS",
        "REQUEST": "GetMap",
        "VERSION": background.version,
        "LAYERS": ",".join(background.layers),
        "STYLES": ",".join([""] * len(background.layers)),
        "BBOX": f"{xmin},{ymin},{xmax},{ymax}",
        "WIDTH": int(width),
        "HEIGHT": int(height),
        "FORMAT": image_format,
        "TRANSPARENT": "TRUE" if background.transparent else "FALSE",
        # WMS 1.1.1 uses SRS, 1.3.0 uses CRS
        ("SRS" if background.version == "1.1.1" else "CRS"): background.crs,
        **background.extra_params,
    }
    if not background.transparent:
        params["BGCOLOR"] = "0xFFFFFF"

    # Cache lookup
    cache_file: Optional[Path] = None
    if cache_dir is not None:
        key = hashlib.md5((background.url + repr(sorted(params.items()))).encode()).hexdigest()
        cache_file = Path(cache_dir) / f"{key}.png"
        if cache_file.exists():
            return _Image.open(cache_file).convert("RGBA")

    # Request
    response = _requests.get(background.url, params=params, timeout=timeout)
    response.raise_for_status()
    if "image" not in response.headers.get("Content-Type", ""):
        raise RuntimeError(f"WMS error from {background.url}:\n{response.text[:500]}")

    image = _Image.open(BytesIO(response.content)).convert("RGBA")

    # Flatten onto white in case the server ignored TRANSPARENT=FALSE
    if not background.transparent:
        white = _Image.new("RGBA", image.size, (255, 255, 255, 255))
        image = _Image.alpha_composite(white, image)

    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        image.save(cache_file)

    return image
