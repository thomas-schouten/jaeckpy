#%%
# Merge all hazard-map PDFs under MAIN_FOLDER into one PDF, sorted by
#   0. region, 1. process, 2. return period (numeric),
# and downsample their images to TARGET_DPI to keep the file small.
#
# Expected file names:
#   <Region>_<Process>_HQ<Recurrence>.pdf   e.g. "Bäretswil Nord_Hm_HQ30.pdf"
#   <Region>_<Process>.pdf                  e.g. "Bäretswil Nord_Rp.pdf" (Rp: no return period)
# Subfolders are only walked for files; the order comes from the file name.
#
# The functions live in jaeckpy.PDF (merge.py / compress.py).
import os

import jaeckpy as jp

# >>> Folder that contains all the subfolders <<<
MAIN_FOLDER = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\3 Untersuchungen\KdP_20260907\KdP"
OUTPUT_FILE = os.path.join(MAIN_FOLDER, "merged.pdf")

# >>> Target resolution for embedded images <<<
TARGET_DPI = 200
JPEG_QUALITY = 85  # only used for images that get downsampled/re-encoded

#%%
# Find and sort all PDFs
pdf_files = sorted(jp.PDF.find_pdfs(MAIN_FOLDER), key=jp.PDF.hazard_map_sort_key)

print(f"Found {len(pdf_files)} PDFs, merge order:\n")
for path in pdf_files:
    region, process, hq = jp.PDF.hazard_map_sort_key(path)
    print(f"  {os.path.basename(path)}  (region={region}, process={process}, HQ={hq})")

#%%
# Merge one file at a time, downsampling images on the way
jp.PDF.merge_pdfs_compressed(pdf_files, OUTPUT_FILE, target_dpi=TARGET_DPI, jpeg_quality=JPEG_QUALITY)
