#%%
# Merge all PDFs found under MAIN_FOLDER into one PDF, sorted by:
#   0. Region
#   1. Process
#   2. Recurrence interval (numeric)
#
# Expected filename convention:
#   <Region>_<Process>_HQ<RecurrenceInterval>.pdf   e.g. "Bäretswil Nord_Hm_HQ30.pdf"
#   <Region>_<Process>.pdf                          e.g. "Bäretswil Nord_Rp.pdf"
# (Rp = permanent landslides, which have no recurrence interval.)
#
# Subfolders (e.g. "Hm_HQ30" or "Rp") are just walked for files; the sort
# order is derived from the filename itself, not the folder name.
#
# MEMORY STRATEGY: each source PDF is opened, its images downsampled to
# TARGET_DPI, and its (now-smaller) pages appended to the output -- ONE
# FILE AT A TIME. This is deliberate: the previous version built one
# giant PdfWriter holding every source file's pages before doing any
# downsampling, so peak memory was roughly the SUM of every source
# file's size. Processing file-by-file keeps peak memory roughly
# proportional to the single LARGEST source file instead. This version
# also uses pikepdf for the merge itself (not pypdf) -- pikepdf wraps
# qpdf's C++ backend, which handles large/oddly-structured PDFs more
# gracefully than pypdf's approach of reading the whole file into one
# Python BytesIO blob up front (the direct cause of the MemoryError).
#
# "Effective DPI" for the downsampling step is computed from each
# image's actual displayed size on the page (not just its raw pixel
# count), so a large image shown small is correctly left alone, and a
# modest image stretched across a big page is correctly flagged as
# needing more reduction than its pixel count alone would suggest.
# Images already at or below TARGET_DPI are left untouched.

import io
import math
import os
import re
import pikepdf
from PIL import Image

# >>> Set this to the folder that contains all the subfolders <<<
MAIN_FOLDER = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\3 Untersuchungen\KdP_20260907\KdP"
OUTPUT_FILE = os.path.join(MAIN_FOLDER, "merged.pdf")

# >>> Target resolution for downsampling embedded images <<<
TARGET_DPI = 200
JPEG_QUALITY = 85  # only used for images that get downsampled/re-encoded

#%%
# Matches: <region>_<process>_HQ<number>.pdf  OR  <region>_<process>.pdf
def find_pdfs(folder):
    """Recursively collect all PDF file paths under folder."""
    pdf_files = []
    for root, _, files in os.walk(folder):
        for name in files:
            if name.lower().endswith(".pdf"):
                pdf_files.append(os.path.join(root, name))
    return pdf_files


def parse_sort_key(path):
    """Extract (region, process, recurrence) sort key from filename.

    Filename is <Region>_<Process>_HQ<Recurrence>.pdf  or  <Region>_<Process>.pdf
    Region itself may contain spaces, so we split on "_" and inspect the
    last one or two parts rather than using a single greedy regex.
    """
    name = os.path.basename(path)
    stem = name[:-4] if name.lower().endswith(".pdf") else name  # strip ".pdf"
    parts = stem.split("_")

    if len(parts) < 2:
        print(f"WARNING: filename does not match expected pattern, sorting last: {name}")
        return ("~", "~", 999999)

    last = parts[-1]
    hq_match = re.match(r"^HQ(\d+)$", last, re.IGNORECASE)

    if hq_match:
        if len(parts) < 3:
            print(f"WARNING: filename does not match expected pattern, sorting last: {name}")
            return ("~", "~", 999999)
        recurrence = int(hq_match.group(1))
        process = parts[-2]
        region = "_".join(parts[:-2])
    else:
        # e.g. "..._Rp.pdf" -> no recurrence interval
        recurrence = 0
        process = last
        region = "_".join(parts[:-1])

    return (region, process, recurrence)

#%%
# Find and sort all PDFs
pdf_files = find_pdfs(MAIN_FOLDER)

if not pdf_files:
    print(f"No PDF files found in {MAIN_FOLDER}")
else:
    pdf_files.sort(key=parse_sort_key)

    print(f"Found {len(pdf_files)} PDFs, merge order:\n")
    for path in pdf_files:
        key = parse_sort_key(path)
        print(f"  {os.path.basename(path)}  (region={key[0]}, process={key[1]}, HQ={key[2]})")

#%%
# Image-downsampling helpers (operate on a single already-open pikepdf.Pdf)

def mat_mult(m1, m2):
    """Concatenate two PDF-style affine matrices (a,b,c,d,e,f), row-vector
    convention: applying m1 then m2 to a point p gives p @ m1 @ m2."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    a = a1 * a2 + b1 * c2
    b = a1 * b2 + b1 * d2
    c = c1 * a2 + d1 * c2
    d = c1 * b2 + d1 * d2
    e = e1 * a2 + f1 * c2 + e2
    f = e1 * b2 + f1 * d2 + f2
    return (a, b, c, d, e, f)


def find_image_display_sizes(pdf):
    """Walk every page's content stream, tracking the CTM through q/Q/cm,
    and record the displayed width/height (in points) of every image
    XObject 'Do' invocation. Returns dict: objgen -> (max_width_pts,
    max_height_pts) (max across all placements, in case the same image
    is reused at different sizes -- we downsample only as much as the
    LARGEST use allows, to avoid visible quality loss anywhere it
    appears)."""
    sizes = {}

    for page in pdf.pages:
        resources = page.get("/Resources", {})
        xobjects = resources.get("/XObject", {})

        image_names = {}
        for name, xobj in xobjects.items():
            try:
                if xobj.get("/Subtype") == "/Image":
                    image_names[str(name)] = xobj.objgen
            except Exception:
                continue

        if not image_names:
            continue

        try:
            content_ops = pikepdf.parse_content_stream(page)
        except Exception:
            continue

        matrix_stack = []
        ctm = (1, 0, 0, 1, 0, 0)  # identity

        for operands, operator in content_ops:
            op = str(operator)
            if op == "q":
                matrix_stack.append(ctm)
            elif op == "Q":
                if matrix_stack:
                    ctm = matrix_stack.pop()
            elif op == "cm":
                m = tuple(float(x) for x in operands)
                ctm = mat_mult(m, ctm)
            elif op == "Do":
                name = str(operands[0])
                if name in image_names:
                    a, b, c, d, e, f = ctm
                    width_pts = math.hypot(a, b)
                    height_pts = math.hypot(c, d)
                    key = image_names[name]
                    prev = sizes.get(key, (0, 0))
                    sizes[key] = (max(prev[0], width_pts), max(prev[1], height_pts))

    return sizes


def downsample_images_in_place(pdf, target_dpi=200, jpeg_quality=85):
    """Downsample every embedded image in an already-open pikepdf.Pdf
    whose EFFECTIVE on-page DPI exceeds target_dpi, modifying it in
    place. Images at or below target_dpi are left untouched. Images
    that can't be safely processed are skipped with a warning rather
    than aborting the whole file. Returns (n_downsampled, n_untouched,
    n_skipped)."""
    display_sizes = find_image_display_sizes(pdf)

    n_downsampled = 0
    n_skipped = 0
    n_untouched = 0
    seen_objgens = set()

    for page in pdf.pages:
        resources = page.get("/Resources", {})
        xobjects = resources.get("/XObject", {})
        for name, xobj in list(xobjects.items()):
            try:
                if xobj.get("/Subtype") != "/Image":
                    continue
            except Exception:
                continue

            objgen = xobj.objgen
            if objgen in seen_objgens:
                continue
            seen_objgens.add(objgen)

            if objgen not in display_sizes:
                n_skipped += 1
                continue

            display_w_pts, display_h_pts = display_sizes[objgen]
            if display_w_pts <= 0 or display_h_pts <= 0:
                n_skipped += 1
                continue

            try:
                pil_img = pikepdf.PdfImage(xobj).as_pil_image()
            except Exception as e:
                print(f"    SKIP (could not decode {name}): {e}")
                n_skipped += 1
                continue

            px_w, px_h = pil_img.size
            dpi_x = px_w / (display_w_pts / 72.0)
            dpi_y = px_h / (display_h_pts / 72.0)
            effective_dpi = max(dpi_x, dpi_y)

            if effective_dpi <= target_dpi * 1.02:  # small tolerance, skip pointless reprocessing
                n_untouched += 1
                continue

            new_w = max(1, round(display_w_pts / 72.0 * target_dpi))
            new_h = max(1, round(display_h_pts / 72.0 * target_dpi))
            new_w = min(new_w, px_w)
            new_h = min(new_h, px_h)

            try:
                resized = pil_img.resize((new_w, new_h), Image.LANCZOS)

                buf = io.BytesIO()
                if resized.mode not in ("RGB", "L"):
                    resized = resized.convert("RGB")
                resized.save(buf, format="JPEG", quality=jpeg_quality)
                colorspace = pikepdf.Name("/DeviceRGB") if resized.mode == "RGB" else pikepdf.Name("/DeviceGray")

                xobj.write(buf.getvalue(), filter=pikepdf.Name("/DCTDecode"))
                xobj.Width = new_w
                xobj.Height = new_h
                xobj.ColorSpace = colorspace
                xobj.BitsPerComponent = 8
                for key in ("/SMask", "/Mask", "/Decode", "/DecodeParms"):
                    if key in xobj:
                        del xobj[key]

                n_downsampled += 1
                print(f"    {name}: {px_w}x{px_h} ({effective_dpi:.0f} dpi) -> "
                      f"{new_w}x{new_h} ({target_dpi} dpi)")
            except Exception as e:
                print(f"    SKIP (could not re-encode {name}): {e}")
                n_skipped += 1
                continue

    return n_downsampled, n_untouched, n_skipped

#%%
# Process + merge ONE FILE AT A TIME: open -> downsample its images ->
# append its pages to the output -> close, before moving to the next
# file. This keeps peak memory proportional to the largest single
# source file, not the sum of all of them.

output_pdf = pikepdf.new()
total_downsampled = 0
total_untouched = 0
total_skipped_images = 0
failed_files = []

for path in pdf_files:
    print(f"Processing: {os.path.basename(path)}")
    try:
        with pikepdf.open(path) as src:
            n_down, n_un, n_skip = downsample_images_in_place(
                src, target_dpi=TARGET_DPI, jpeg_quality=JPEG_QUALITY
            )
            total_downsampled += n_down
            total_untouched += n_un
            total_skipped_images += n_skip

            output_pdf.pages.extend(src.pages)
    except Exception as e:
        print(f"  FAILED to process {path}: {e}")
        failed_files.append(path)
        continue

print(f"\nImage downsampling across all files -- "
      f"downsampled: {total_downsampled}, already <= {TARGET_DPI} dpi: {total_untouched}, "
      f"skipped: {total_skipped_images}")

if failed_files:
    print(f"\nWARNING: {len(failed_files)} file(s) failed and were skipped entirely:")
    for f in failed_files:
        print(f"  {f}")

#%%
# Save the merged, downsampled output.
output_pdf.save(OUTPUT_FILE)
output_pdf.close()

size_before = None
try:
    size_before = sum(os.path.getsize(p) for p in pdf_files if p not in failed_files)
except Exception:
    pass
size_after = os.path.getsize(OUTPUT_FILE)
print(f"\nFinal file: {OUTPUT_FILE}")
if size_before:
    print(f"Combined size of source PDFs: {size_before / 1e6:.1f} MB")
print(f"Final merged+downsampled size: {size_after / 1e6:.1f} MB")