import requests
from io import BytesIO
from PIL import Image
from pathlib import Path

# -----------------------------
# Geocoding (Swisstopo)
# -----------------------------

GEOCODING_URL = "https://api3.geo.admin.ch/rest/services/api/SearchServer"


def geocode(address: str):
    r = requests.get(
        GEOCODING_URL,
        params={
            "searchText": address,
            "type": "locations",
            "origins": "address",
            "sr": "2056",
            "limit": 1,
        },
        timeout=20,
    )
    r.raise_for_status()

    res = r.json()["results"][0]["attrs"]

    # LV95 correct mapping
    x = float(res["x"])
    y = float(res["y"])

    label = res.get("label", address)

    return x, y, label


# -----------------------------
# BBOX from center + scale
# -----------------------------

def bbox_from_center(x, y, scale, width_px=1162, height_px=192, dpi=96):
    """
    Converts map scale to WMS BBOX.

    This matches your observed GetMap request geometry.
    """

    meters_per_pixel = scale / (dpi * 39.37)

    width_m = width_px * meters_per_pixel
    height_m = height_px * meters_per_pixel

    return [
        x - width_m / 2,
        y - height_m / 2,
        x + width_m / 2,
        y + height_m / 2,
    ]


# -----------------------------
# WMS URL builder
# -----------------------------

def build_wms_url(base_url, layers, bbox, width=1162, height=192):

    if isinstance(layers, list):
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


# -----------------------------
# Render WMS → PDF
# -----------------------------

def wms_to_pdf(wms_url: str, out_path: Path, dpi=300):
    """
    Downloads WMS image and saves as PDF.
    """

    r = requests.get(wms_url, timeout=60)
    r.raise_for_status()

    img = Image.open(BytesIO(r.content)).convert("RGB")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    img.save(out_path, "PDF", resolution=float(dpi))

    return out_path


# -----------------------------
# Full pipeline helper
# -----------------------------

def render_address_to_pdf(
    address: str,
    base_wms_url: str,
    layers,
    scale: int,
    out_path: Path,
):

    x, y, label = geocode(address)

    bbox = bbox_from_center(x, y, scale)

    url = build_wms_url(
        base_wms_url,
        layers,
        bbox,
    )

    return wms_to_pdf(url, out_path)