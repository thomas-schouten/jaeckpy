#!/usr/bin/env python3
"""
GIS-Browser Kanton Zürich – Headless Kartendruck
=================================================
Erzeugt PDFs der vier Karten direkt aus maps.zh.ch – kein Fenster öffnet sich.

Vorgehensweise:
  1. Adresse über swisstopo-API geocodieren (→ LV95-Koordinaten)
  2. Für jede Karte die korrekte maps.zh.ch-URL mit x/y/scale/topic/offlayers aufbauen
  3. Chromium headless laden, kurz warten bis die Karte gerendert ist, PDF speichern

Anforderungen:
    pip install playwright requests
    playwright install chromium

Verwendung:
    python gis_browser_print.py
    python gis_browser_print.py -a "Schaffhauserstrasse 492, Zürich" -s 500
    python gis_browser_print.py -a "Seestrasse 5, Küsnacht" -s 1000 -o ~/Desktop/pdfs
    python gis_browser_print.py -a "..." --maps av_sw grundwasser
    python gis_browser_print.py -a "..." --landscape

──────────────────────────────────────────────────────────────────────────────
WIE MAN DIE TOPIC/LAYER-IDs FÜR NEUE KARTEN FINDET
──────────────────────────────────────────────────────────────────────────────
1. Karte in maps.zh.ch öffnen und auf die gewünschte Adresse navigieren
2. URL aus der Adressleiste kopieren – sie enthält alle nötigen Parameter:
   topic=...   → Karten-ID
   offlayers=  → kommaseparierte Layer-IDs die ausgeblendet werden sollen
   onlayers=   → kommaseparierte Layer-IDs die eingeblendet werden sollen
3. Diese Werte in die MAPS-Konfiguration unten eintragen
"""

import argparse
import re
import sys
import time
from pathlib import Path
from datetime import datetime

try:
    import requests
except ImportError:
    sys.exit("Fehler: 'requests' fehlt → pip install requests")

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
except ImportError:
    sys.exit("Fehler: Playwright fehlt → pip install playwright && playwright install chromium")


# ─────────────────────────────────────────────────────────────────────────────
# KONFIGURATION – hier topic/offlayers/onlayers aus der Browser-URL eintragen
# ─────────────────────────────────────────────────────────────────────────────

MAPS = {
    "av_sw": {
        "label":       "Amtliche Vermessung s/w",
        "output_name": "01_Amtliche_Vermessung_SW",
        # Bekannt aus URL: maps.zh.ch?topic=AVswZH&scale=500&x=...&offlayers=...
        "topic":       "AVswZH",
        "offlayers":   "av-stand,LCOBJ,OSNRPROJ_liegenschaften,OSNRPROJ_selbstrecht,"
                       "OSNR_liegenschaften,OSNR_selbstrecht,av-fixpunkte-nummern,"
                       "bezirkslabels",
        "onlayers":    "LCOBJPROJ",
    },
    "pbv": {
        "label":       "PBV – Prüfperimeter Bodenverschiebungen",
        "output_name": "02_PBV",
        # TODO: Karte in maps.zh.ch öffnen, URL kopieren und topic/offlayers/onlayers eintragen
        # Beispiel-URL aus Browser: maps.zh.ch?topic=???&x=...&y=...&scale=...
        "topic":       "PBVBodenZH",     # ← ggf. anpassen
        "offlayers":   "",
        "onlayers":    "",
    },
    "gewaesserschutz": {
        "label":       "Gewässerschutzkarte",
        "output_name": "03_Gewaesserschutzkarte",
        # TODO: topic/offlayers/onlayers aus Browser-URL eintragen
        "topic":       "GewaesserschutzZH",   # ← ggf. anpassen
        "offlayers":   "",
        "onlayers":    "",
    },
    "grundwasser": {
        "label":       "Grundwasserkarte 1:10 000",
        "output_name": "04_Grundwasserkarte_10000",
        # TODO: topic/offlayers/onlayers aus Browser-URL eintragen
        # Massstab ist immer 1:10 000, unabhängig von --scale
        "topic":       "GrundwasserMittelwasserstandZH",  # ← ggf. anpassen
        "offlayers":   "",
        "onlayers":    "",
        "fixed_scale": 10_000,
    },
}

GEOCODING_URL  = "https://api3.geo.admin.ch/rest/services/api/SearchServer"
GIS_BASE       = "https://maps.zh.ch/"
RENDER_WAIT    = 6   # Sekunden warten bis Kacheln geladen sind


# ─────────────────────────────────────────────────────────────────────────────
# Geocoding
# ─────────────────────────────────────────────────────────────────────────────

def geocode(address: str) -> tuple[float, float, str]:
    """Gibt (easting_LV95, northing_LV95, label) zurück."""
    log(f"Geocodierung: «{address}»")
    r = requests.get(GEOCODING_URL, params={
        "searchText": address,
        "type":       "locations",
        "origins":    "address",
        "sr":         "2056",
        "lang":       "de",
        "limit":      "1",
    }, timeout=15)
    r.raise_for_status()
    results = r.json().get("results", [])
    if not results:
        raise SystemExit(
            f"\nAdresse nicht gefunden: «{address}»\n"
            "Tipp: vollständiger eingeben, z.B. «Bahnhofstrasse 1, Zürich»"
        )
    attrs  = results[0]["attrs"]
    x, y   = float(attrs["x"]), float(attrs["y"])
    # Swisstopo: x = Northing, y = Easting — tauschen wenn nötig
    if x < 1_000_000:
        x, y = y, x
    label = re.sub(r"<[^>]+>", "", attrs.get("label", address))
    log(f"  → {label}  (E={x:.2f}, N={y:.2f})")
    return x, y, label


# ─────────────────────────────────────────────────────────────────────────────
# URL bauen
# ─────────────────────────────────────────────────────────────────────────────

def build_url(cfg: dict, easting: float, northing: float, scale: int) -> str:
    params = [
        f"topic={cfg['topic']}",
        f"scale={scale}",
        f"x={easting:.2f}",
        f"y={northing:.2f}",
        "srid=2056",
    ]
    if cfg.get("offlayers"):
        params.append(f"offlayers={cfg['offlayers']}")
    if cfg.get("onlayers"):
        params.append(f"onlayers={cfg['onlayers']}")
    return GIS_BASE + "?" + "&".join(params)


# ─────────────────────────────────────────────────────────────────────────────
# PDF erzeugen
# ─────────────────────────────────────────────────────────────────────────────

def render_pdf(url: str, out_path: Path, landscape: bool, browser):
    """Lädt die URL in headless Chromium und speichert sie als PDF."""
    page = browser.new_page(
        viewport={"width": 1600, "height": 900},
        locale="de-CH",
    )
    try:
        log(f"  Lade: {url}")
        page.goto(url, wait_until="networkidle", timeout=45_000)

        # Warten bis die Kartenkacheln gerendert sind.
        # networkidle allein reicht nicht – die WMS-Kacheln laden noch nach.
        log(f"  Warte {RENDER_WAIT}s auf Kacheln …")
        time.sleep(RENDER_WAIT)

        # UI-Elemente ausblenden die nicht in den Druck gehören
        page.evaluate("""
            () => {
                const hide = [
                    '.ga-header', '.ga-navbar', '.ga-search',
                    '.ga-left-panel', '.ga-right-panel',
                    '.ga-tooltip', '.ga-popup',
                    '[class*="toolbar"]', '[class*="sidebar"]',
                    '.ga-rotate-handle', '.ga-attribution',
                    'header', 'nav',
                ];
                hide.forEach(sel => {
                    document.querySelectorAll(sel).forEach(el => {
                        el.style.setProperty('display', 'none', 'important');
                    });
                });
            }
        """)
        time.sleep(0.5)

        page.pdf(
            path=str(out_path),
            format="A4",
            landscape=landscape,
            print_background=True,
            margin={"top": "8mm", "right": "8mm", "bottom": "8mm", "left": "8mm"},
        )
    finally:
        page.close()


# ─────────────────────────────────────────────────────────────────────────────
# Hauptfunktion
# ─────────────────────────────────────────────────────────────────────────────

def log(msg: str):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def print_map(key: str, cfg: dict, easting: float, northing: float,
              scale: int, landscape: bool, output_dir: Path, browser) -> Path:
    effective_scale = cfg.get("fixed_scale", scale)
    out_path        = output_dir / f"{cfg['output_name']}.pdf"
    url             = build_url(cfg, easting, northing, effective_scale)

    log(f"\n{'─'*60}")
    log(f"Karte:     {cfg['label']}")
    log(f"Massstab:  1:{effective_scale:,}")
    log(f"Ausgabe:   {out_path.name}")

    render_pdf(url, out_path, landscape, browser)
    size_kb = out_path.stat().st_size // 1024
    log(f"✓ Gespeichert ({size_kb} KB): {out_path}")
    return out_path


def parse_args():
    p = argparse.ArgumentParser(
        description="GIS-Browser ZH – headless Kartendruck als PDF",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--address",   "-a", default=None,
                   help='Adresse, z.B. "Schaffhauserstrasse 492, Zürich"')
    p.add_argument("--scale",     "-s", type=int, default=500,
                   help="Massstab-Nenner (500 = 1:500). Standard: 500")
    p.add_argument("--output",    "-o", default="./gis_output",
                   help="Ausgabeordner. Standard: ./gis_output")
    p.add_argument("--maps", nargs="+",
                   choices=["av_sw", "pbv", "gewaesserschutz", "grundwasser", "all"],
                   default=["all"],
                   help="Welche Karten drucken. Standard: all")
    p.add_argument("--landscape", action="store_true", default=False,
                   help="A4 Querformat (Standard: Hochformat)")
    p.add_argument("--wait", type=int, default=RENDER_WAIT,
                   help=f"Sekunden warten nach Laden. Standard: {RENDER_WAIT}")
    return p.parse_args()


def main():
    args = parse_args()

    # Render-Wartezeit überschreiben falls angegeben
    global RENDER_WAIT
    RENDER_WAIT = args.wait

    # Adresse abfragen
    address = args.address
    if not address:
        print("\n" + "═" * 60)
        print("  GIS-Browser Kanton Zürich – Headless Kartendruck")
        print("═" * 60)
        address = input("\nAdresse (z.B. «Schaffhauserstrasse 492, Zürich»): ").strip()
        if not address:
            sys.exit("Keine Adresse eingegeben.")

    maps_to_print = args.maps
    if "all" in maps_to_print:
        maps_to_print = ["av_sw", "pbv", "gewaesserschutz", "grundwasser"]

    output_dir = Path(args.output).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n  Adresse:  {address}")
    print(f"  Massstab: 1:{args.scale:,}  (Grundwasser: immer 1:{MAPS['grundwasser']['fixed_scale']:,})")
    print(f"  Karten:   {', '.join(maps_to_print)}")
    print(f"  Format:   A4 {'Quer' if args.landscape else 'Hoch'}format")
    print(f"  Ausgabe:  {output_dir.resolve()}\n")

    # Geocodierung
    easting, northing, label = geocode(address)

    saved, failed = [], []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,   # ← kein Fenster
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        for key in maps_to_print:
            cfg = MAPS[key]
            try:
                path = print_map(key, cfg, easting, northing,
                                 args.scale, args.landscape, output_dir, browser)
                saved.append(path)
            except Exception as e:
                log(f"  ✗ FEHLER bei {key}: {e}")
                failed.append(key)

        browser.close()

    # Zusammenfassung
    print(f"\n{'═' * 60}")
    print("  Fertig!")
    for f in saved:
        kb = f.stat().st_size // 1024 if f.exists() else 0
        print(f"  ✓  {f.name}  ({kb} KB)")
    for k in failed:
        print(f"  ✗  {k}  (fehlgeschlagen)")
    print(f"\n  Ordner: {output_dir.resolve()}\n")


if __name__ == "__main__":
    main()