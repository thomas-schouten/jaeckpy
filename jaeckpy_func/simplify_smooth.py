"""
Simplify, then smooth (round off sharp corners), the raster-derived
polygons produced by the Hangmuren_ZSR raster-processing script.

Raster-derived polygons are "blocky" because their boundaries follow
pixel edges. Order matters here:
    1) SIMPLIFY first (Douglas-Peucker) — this removes the staircase-like
       extra vertices along the raster boundary and reduces the shape to
       its essential corners.
    2) SMOOTH second — this rounds off whatever corners remain after
       simplification.
Doing it the other way round would just round every single raster-step
corner individually, instead of the corners of the simplified shape, and
would look far less clean.

HOW TO RUN
    Open QGIS -> Plugins -> Python Console -> "Show Editor" -> open this
    file -> Run script (or paste its contents into the console).
    Requires the Processing framework, which is always available in a
    normal QGIS session (no extra plugins needed — native:* algorithms
    ship with QGIS core).
"""

import processing
from qgis.core import QgsVectorLayer, QgsProject

# ----------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------

INPUT_VECTOR = r"C:\path\to\Hangmuren_ZSR.shp"
OUTPUT_VECTOR = r"C:\path\to\Hangmuren_ZSR_smoothed.shp"

# --- Step 1: simplify (Douglas-Peucker) ---
# Tolerance in map units (meters, for a projected CRS in meters).
# Larger = more aggressive simplification / fewer vertices.
SIMPLIFY = True
SIMPLIFY_TOLERANCE = 2.0

# --- Step 2: smooth (round off remaining corners) ---
SMOOTH_ITERATIONS = 2        # more iterations = rounder corners, but drifts further from the original shape
SMOOTH_OFFSET = 0.25         # 0-0.5; how far each corner gets cut per iteration
SMOOTH_MAX_ANGLE = 180.0     # only round corners sharper than this angle (180 = round everything)

ADD_TO_MAP = True            # load the final result into the current QGIS project

# ----------------------------------------------------------------------
# STEP 0 — LOAD INPUT
# ----------------------------------------------------------------------

layer = QgsVectorLayer(INPUT_VECTOR, "Hangmuren_ZSR_raw", "ogr")
if not layer.isValid():
    raise RuntimeError(f"Failed to load input layer: {INPUT_VECTOR}")

print(f"Loaded {layer.featureCount()} features from {INPUT_VECTOR}")

# ----------------------------------------------------------------------
# STEP 1 — SIMPLIFY (Douglas-Peucker)
# ----------------------------------------------------------------------

if SIMPLIFY:
    print(f"Simplifying geometries (tolerance = {SIMPLIFY_TOLERANCE} map units)...")
    simplify_result = processing.run("native:simplifygeometries", {
        "INPUT": layer,
        "METHOD": 0,  # 0 = Douglas-Peucker
        "TOLERANCE": SIMPLIFY_TOLERANCE,
        "OUTPUT": "memory:",
    })
    simplified_layer = simplify_result["OUTPUT"]
    print(f"Simplify done: {simplified_layer.featureCount()} features")

# ----------------------------------------------------------------------
# STEP 2 — SMOOTH (round off remaining sharp corners)
# ----------------------------------------------------------------------

print("Smoothing geometries (rounding corners)...")
smooth_result = processing.run("native:smoothgeometry", {
    "INPUT": simplified_layer,
    "ITERATIONS": SMOOTH_ITERATIONS,
    "OFFSET": SMOOTH_OFFSET,
    "MAX_ANGLE": SMOOTH_MAX_ANGLE,
    "OUTPUT": "memory:",
})
smoothed_layer = smooth_result["OUTPUT"]
print(f"Smooth done: {smoothed_layer.featureCount()} features")

# ----------------------------------------------------------------------
# STEP 3 — FIX GEOMETRIES (safety net: simplify/smooth can occasionally
#           introduce tiny self-intersections) and SAVE to disk
# ----------------------------------------------------------------------

print("Fixing geometries and writing result to disk...")
fix_result = processing.run("native:fixgeometries", {
    "INPUT": smoothed_layer,
    "OUTPUT": OUTPUT_VECTOR,
})
print("Saved:", fix_result["OUTPUT"])

# ----------------------------------------------------------------------
# STEP 4 — OPTIONALLY ADD RESULT TO THE MAP
# ----------------------------------------------------------------------

if ADD_TO_MAP:
    final_layer = QgsVectorLayer(OUTPUT_VECTOR, "Hangmuren_ZSR_smoothed", "ogr")
    if final_layer.isValid():
        QgsProject.instance().addMapLayer(final_layer)
        print("Added result layer to the map.")
    else:
        print("Warning: could not reload saved layer for display.")

print("Done.")