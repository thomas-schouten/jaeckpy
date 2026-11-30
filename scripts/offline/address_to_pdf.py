# %%
from pathlib import Path
from jaeckpy.maps.wms_print import render_address_to_pdf

# %%
AV_LAYERS = [
    "liegensch-bodenb",
    "nachfuehrungsstellen",
    "notariate",
    "hintergrund-weiss",
    "wald",
    "seen",
    "lk500",
    "lk200",
    "lk100",
    "lk50",
    "lk25",
    "up8",
    "grenzen",
    "gemeindegrenzen",
    "LCSF-1",
    "SOSF-1",
    "RESF-1",
    "MBSF-1",
    "TBLI-1",
    "LCOBJPROJ",
]

render_address_to_pdf(
    address="Schaffhauserstrasse 492, Zürich",
    base_wms_url="https://maps.zh.ch/wms/AVswZH",
    layers=AV_LAYERS,
    scale=500,
    out_path=Path(r"O:\Mitarbeiter\Austausch\Schouten_Thomas\GIS\test.pdf"),
)

# %%