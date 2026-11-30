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
    Class that describes a WMS map to draw as a background.

    :param url:             WMS endpoint
    :type url:              str
    :param layers:          WMS layer names, drawn in order (first = bottom)
    :type layers:           list of str
    :param version:         WMS version; "1.1.1" avoids axis-order problems on some servers (default: "1.3.0")
    :type version:          str
    :param transparent:     request a transparent background (default: True)
    :type transparent:      bool
    :param alpha:           opacity in the plot (default: 1.0)
    :type alpha:            float
    :param zorder:          drawing order in the plot (default: 0)
    :type zorder:           float
    :param attribution:     source note printed on the map (default: "")
    :type attribution:      str
    :param crs:             coordinate reference system (default: "EPSG:2056", LV95)
    :type crs:              str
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
        Function to return a copy with some fields changed, e.g. ``alpha=0.3``.

        :param changes:     fields to change
        :type changes:      Any

        :return:            modified copy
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
    Function to look up a background preset by name and optionally change some fields.

    :param background:  name of a preset in ``BACKGROUNDS`` or a `Background`
    :type background:   str, Background
    :param changes:     fields to change, e.g. ``alpha=0.3`` or ``layers=[...]``
    :type changes:      Any

    :return:            background description
    :rtype:             Background

    :raises KeyError:   for an unknown preset name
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
    Function to fetch a WMS GetMap image for a map extent.
    Images are cached on disk, so re-running a cell does not hit the server again.

    :param background:      background description
    :type background:       Background
    :param extent:          map extent (xmin, xmax, ymin, ymax) in the background's CRS
    :type extent:           tuple of float
    :param width:           image width in pixels
    :type width:            int
    :param height:          image height in pixels
    :type height:           int
    :param image_format:    WMS image format (default: "image/png")
    :type image_format:     str
    :param cache_dir:       folder for cached images; None to disable caching (default: ".wms_cache")
    :type cache_dir:        str, pathlib.Path
    :param timeout:         request timeout in s (default: 60)
    :type timeout:          float

    :return:                RGBA image
    :rtype:                 PIL.Image.Image

    :raises RuntimeError:   if the server returns an error instead of an image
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
