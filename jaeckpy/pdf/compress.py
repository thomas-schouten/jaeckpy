"""
PDFs verkleinern, indem eingebettete Bilder auf eine Zielauflösung reduziert werden.

Die "effektive Auflösung" eines Bilds wird aus seiner tatsächlichen Grösse auf der Seite
berechnet: ein grosses, klein dargestelltes Bild wird reduziert, ein bereits passendes
bleibt unverändert.
"""

# Standard libraries
import io
import math
from typing import Any, Dict, List, Tuple

# Third-party libraries
import pikepdf
from PIL import Image

#: Pillow >= 9.1 moved the resampling filters to Image.Resampling
_LANCZOS = getattr(Image, "Resampling", Image).LANCZOS

# Type aliases
Matrix = Tuple[float, float, float, float, float, float]


def mat_mult(
        m1: Matrix,
        m2: Matrix,
    ) -> Matrix:
    """
    Verknüpft zwei PDF-Transformationsmatrizen (a, b, c, d, e, f).

    :param m1:      erste Matrix
    :type m1:       tuple of float
    :param m2:      zweite Matrix
    :type m2:       tuple of float

    :return:        kombinierte Matrix
    :rtype:         tuple of float
    """
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    a = a1 * a2 + b1 * c2
    b = a1 * b2 + b1 * d2
    c = c1 * a2 + d1 * c2
    d = c1 * b2 + d1 * d2
    e = e1 * a2 + f1 * c2 + e2
    f = e1 * b2 + f1 * d2 + f2
    return (a, b, c, d, e, f)


def find_image_display_sizes(pdf: "pikepdf.Pdf") -> Dict[Tuple[int, int], Tuple[float, float]]:
    """
    Bestimmt die dargestellte Grösse jedes Bilds in einem PDF. Wird ein Bild mehrmals
    verwendet, zählt die grösste Darstellung.

    :param pdf:     geöffnetes PDF
    :type pdf:      pikepdf.Pdf

    :return:        Bild-ID -> (Breite, Höhe) in Punkt
    :rtype:         dict
    """
    sizes: Dict[Tuple[int, int], Tuple[float, float]] = {}

    for page in pdf.pages:
        resources: Any = page.get("/Resources", {})
        xobjects: Any = resources.get("/XObject", {})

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
            content_ops: List[Any] = list(pikepdf.parse_content_stream(page))
        except Exception:
            continue

        matrix_stack: List[Matrix] = []
        ctm: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)  # identity

        for operands, operator in content_ops:
            op = str(operator)
            if op == "q":
                matrix_stack.append(ctm)
            elif op == "Q":
                if matrix_stack:
                    ctm = matrix_stack.pop()
            elif op == "cm":
                m: Matrix = tuple(float(x) for x in operands)  # type: ignore[assignment]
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


def downsample_images_in_place(
        pdf: "pikepdf.Pdf",
        target_dpi: int = 200,
        jpeg_quality: int = 85,
    ) -> Tuple[int, int, int]:
    """
    Reduziert alle Bilder, deren effektive Auflösung über `target_dpi` liegt (neu als JPEG).
    Bilder darunter bleiben unverändert; problematische Bilder werden mit Warnung übersprungen.

    :param pdf:             geöffnetes PDF (wird verändert)
    :type pdf:              pikepdf.Pdf
    :param target_dpi:      Zielauflösung (Standard: 200)
    :type target_dpi:       int
    :param jpeg_quality:    JPEG-Qualität (Standard: 85)
    :type jpeg_quality:     int

    :return:                Anzahl reduzierte, unveränderte und übersprungene Bilder
    :rtype:                 tuple of int
    """
    display_sizes = find_image_display_sizes(pdf)

    n_downsampled = 0
    n_skipped = 0
    n_untouched = 0
    seen_objgens = set()

    for page in pdf.pages:
        resources: Any = page.get("/Resources", {})
        xobjects: Any = resources.get("/XObject", {})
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
                resized = pil_img.resize((new_w, new_h), _LANCZOS)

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

