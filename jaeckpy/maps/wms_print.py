"""
Geocoding (swisstopo) and simple map prints from WMS services and the maps.zh.ch print service.
"""

# Standard libraries
import copy
import json
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple, Union

# Third-party libraries
import requests as _requests
from PIL import Image as _Image

# Type aliases
PathLike = Union[str, Path]
BBox = Tuple[float, float, float, float]            # xmin, ymin, xmax, ymax

#: swisstopo search API (geocoding).
GEOCODING_URL: str = "https://api3.geo.admin.ch/rest/services/api/SearchServer"

#: maps.zh.ch print service.
ZH_PRINT_URL: str = "https://maps.zh.ch/print/create.json"


def geocode(address: str) -> Tuple[float, float, str]:
    """
    Function to convert an address into LV95 coordinates with the swisstopo search API.

    :param address:     address, e.g. "Schaffhauserstrasse 492, Zürich"
    :type address:      str

    :return:            easting, northing and the label of the match
    :rtype:             tuple of (float, float, str)

    :raises IndexError: if the address is not found
    """
    response = _requests.get(
        GEOCODING_URL,
        params = {
            "searchText": address,
            "type": "locations",
            "origins": "address",
            "sr": "2056",
            "limit": 1,
        },
        timeout = 20,
    )
    response.raise_for_status()

    attrs = response.json()["results"][0]["attrs"]

    return float(attrs["x"]), float(attrs["y"]), attrs.get("label", address)


def bbox_from_center(
        x: float,
        y: float,
        scale: int,
        width_px: int = 1162,
        height_px: int = 192,
        dpi: float = 96,
    ) -> BBox:
    """
    Function to compute a WMS bounding box from a centre point and a map scale.

    :param x:           easting of the centre
    :type x:            float
    :param y:           northing of the centre
    :type y:            float
    :param scale:       map scale denominator
    :type scale:        int
    :param width_px:    image width in pixels (default: 1162)
    :type width_px:     int
    :param height_px:   image height in pixels (default: 192)
    :type height_px:    int
    :param dpi:         screen resolution the scale refers to (default: 96)
    :type dpi:          float

    :return:            bounding box (xmin, ymin, xmax, ymax)
    :rtype:             tuple of float
    """
    meters_per_pixel = scale / (dpi * 39.37)
    width_m = width_px * meters_per_pixel
    height_m = height_px * meters_per_pixel

    return (x - width_m / 2, y - height_m / 2, x + width_m / 2, y + height_m / 2)


def build_wms_url(
        base_url: str,
        layers: Union[str, Sequence[str]],
        bbox: BBox,
        width: int = 1162,
        height: int = 192,
    ) -> str:
    """
    Function to build a WMS 1.1.1 GetMap URL in LV95.

    :param base_url:    WMS endpoint, e.g. "https://maps.zh.ch/wms/AVswZH"
    :type base_url:     str
    :param layers:      layer name(s)
    :type layers:       str, list of str
    :param bbox:        bounding box (xmin, ymin, xmax, ymax)
    :type bbox:         tuple of float
    :param width:       image width in pixels (default: 1162)
    :type width:        int
    :param height:      image height in pixels (default: 192)
    :type height:       int

    :return:            GetMap URL
    :rtype:             str
    """
    if not isinstance(layers, str):
        layers = ",".join(layers)

    return (
        f"{base_url}?"
        f"SERVICE=WMS&REQUEST=GetMap&VERSION=1.1.1"
        f"&FORMAT=image/png; mode=8bit"
        f"&STYLES="
        f"&TRANSPARENT=true"
        f"&LAYERS={layers}"
        f"&SRS=EPSG:2056"
        f"&WIDTH={width}"
        f"&HEIGHT={height}"
        f"&BBOX={','.join(map(str, bbox))}"
    )


def wms_to_pdf(
        wms_url: str,
        out_path: PathLike,
        dpi: float = 300,
    ) -> Path:
    """
    Function to download a WMS image and save it as a PDF.

    :param wms_url:     GetMap URL
    :type wms_url:      str
    :param out_path:    output PDF
    :type out_path:     str, pathlib.Path
    :param dpi:         resolution stored in the PDF (default: 300)
    :type dpi:          float

    :return:            path of the PDF
    :rtype:             pathlib.Path
    """
    response = _requests.get(wms_url, timeout=60)
    response.raise_for_status()

    image = _Image.open(BytesIO(response.content)).convert("RGB")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, "PDF", resolution=float(dpi))

    return out_path


def render_address_to_pdf(
        address: str,
        base_wms_url: str,
        layers: Union[str, Sequence[str]],
        scale: int,
        out_path: PathLike,
    ) -> Path:
    """
    Function to make a PDF map around an address: geocode, compute the bounding box, download, save.

    :param address:         address
    :type address:          str
    :param base_wms_url:    WMS endpoint
    :type base_wms_url:     str
    :param layers:          layer name(s)
    :type layers:           str, list of str
    :param scale:           map scale denominator
    :type scale:            int
    :param out_path:        output PDF
    :type out_path:         str, pathlib.Path

    :return:                path of the PDF
    :rtype:                 pathlib.Path
    """
    x, y, _label = geocode(address)
    url = build_wms_url(base_wms_url, layers, bbox_from_center(x, y, scale))

    return wms_to_pdf(url, out_path)


# =============================================================================
# maps.zh.ch print service
# =============================================================================

def load_print_template(
        name: str,
        template_dir: PathLike = "templates",
    ) -> Dict[str, Any]:
    """
    Function to load a JSON print template (a captured maps.zh.ch print request).

    :param name:            template name without ".json"
    :type name:             str
    :param template_dir:    folder with the templates (default: "templates")
    :type template_dir:     str, pathlib.Path

    :return:                print request
    :rtype:                 dict
    """
    return json.loads((Path(template_dir) / f"{name}.json").read_text())


class PrintClient:
    """
    Class to render PDFs with the maps.zh.ch print service from a captured request template.

    :param print_url:   print service endpoint (default: ``ZH_PRINT_URL``)
    :type print_url:    str
    :param timeout:     request timeout in s (default: 120)
    :type timeout:      float
    """
    def __init__(
            self,
            print_url: str = ZH_PRINT_URL,
            timeout: float = 120,
        ):
        self.print_url = print_url
        self.timeout = timeout

    def render(
            self,
            template: Dict[str, Any],
            x: float,
            y: float,
            scale: int,
            out_path: PathLike,
        ) -> Path:
        """
        Function to render one map: the template is centred on (x, y) at the given scale.

        :param template:    print request (see :func:`load_print_template`)
        :type template:     dict
        :param x:           easting of the map centre
        :type x:            float
        :param y:           northing of the map centre
        :type y:            float
        :param scale:       map scale denominator
        :type scale:        int
        :param out_path:    output PDF
        :type out_path:     str, pathlib.Path

        :return:            path of the PDF
        :rtype:             pathlib.Path

        :raises RuntimeError: if the print service returns an error
        """
        payload: Dict[str, Any] = copy.deepcopy(template)
        pages: List[Dict[str, Any]] = payload["pages"]
        pages[0]["center"] = [x, y]
        pages[0]["scale"] = scale

        response = _requests.post(self.print_url, json=payload, timeout=self.timeout)
        if response.status_code != 200:
            raise RuntimeError(response.text)

        pdf = _requests.get(response.json()["getURL"], timeout=self.timeout)
        pdf.raise_for_status()

        out_path = Path(out_path)
        out_path.write_bytes(pdf.content)

        return out_path
