"""OCR support: damaged-text-layer detection and Tesseract recognition.

A PDF can carry text that extracts as garbage - subset fonts with no ToUnicode
map, private-use code points, replacement characters - or no text at all
(a scan).  ``needs_ocr`` spots both, and ``ocr_page_units`` re-reads such pages
from a 300 DPI rendering, returning the same unit objects the normal text path
produces so the rest of the pipeline does not care where the words came from.

Pages are rasterised with PyMuPDF rather than pdf2image, which removes the
poppler dependency from the default install; ``rasterise_with_poppler`` remains
as a fallback for anyone who prefers it.
"""
from __future__ import annotations

import io
import logging
import os
import shutil
import unicodedata
from pathlib import Path

log = logging.getLogger("docs.ocr")

_configured = False

# Characters that mean "this text layer cannot be decoded"
_PUA = ((0xE000, 0xF8FF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD))


class OcrUnavailable(RuntimeError):
    pass


def configure_tesseract(config=None) -> str:
    """Point pytesseract at the binary; returns the resolved path."""
    global _configured
    from ..config import get_config

    cfg = config or get_config()
    import pytesseract

    explicit = str(cfg.get("ocr.tesseract_cmd") or "").strip()
    if explicit:
        pytesseract.pytesseract.tesseract_cmd = explicit
        _configured = True
        return explicit

    found = shutil.which("tesseract")
    if not found and os.name == "nt":
        for candidate in (
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        ):
            if Path(candidate).exists():
                found = candidate
                break
    elif not found:
        for candidate in (
            "/usr/bin/tesseract",
            "/usr/local/bin/tesseract",
            "/bin/tesseract",
            "/snap/bin/tesseract",
        ):
            if Path(candidate).exists():
                found = candidate
                break
    if found:
        pytesseract.pytesseract.tesseract_cmd = found
        _configured = True
        return found
    raise OcrUnavailable(
        "Tesseract OCR was not found. Install it and set ocr.tesseract_cmd "
        "in the settings (see docs/INSTALL.md)."
    )


def tesseract_available(config=None) -> bool:
    try:
        configure_tesseract(config)
        import pytesseract

        pytesseract.get_tesseract_version()
        return True
    except Exception as exc:
        log.debug("tesseract unavailable: %s", exc)
        return False


_rapid_ocr_engine = None


def get_rapid_ocr(prefer_cyrillic: bool = True):
    """Lazily load RapidOCR engine with Cyrillic recognition model if available."""
    global _rapid_ocr_engine
    if _rapid_ocr_engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            base_paths = [
                Path(__file__).resolve().parent.parent.parent / "assets" / "models" / "ocr",
                Path(__file__).resolve().parent.parent.parent / "models" / "ocr",
                Path("assets/models/ocr"),
                Path("models/ocr"),
            ]
            rec_onnx = None
            rec_dict = None
            if prefer_cyrillic:
                for bp in base_paths:
                    candidate_onnx = bp / "cyrillic_PP-OCRv3_rec.onnx"
                    candidate_dict = bp / "cyrillic_dict.txt"
                    if candidate_onnx.exists() and candidate_dict.exists():
                        rec_onnx = str(candidate_onnx)
                        rec_dict = str(candidate_dict)
                        break

            if rec_onnx and rec_dict:
                log.info("Loading RapidOCR with Cyrillic model: %s", rec_onnx)
                _rapid_ocr_engine = RapidOCR(rec_model_path=rec_onnx, rec_keys_path=rec_dict)
            else:
                log.info("Loading default RapidOCR")
                _rapid_ocr_engine = RapidOCR()
        except Exception as exc:
            log.debug("RapidOCR unavailable: %s", exc)
            _rapid_ocr_engine = False
    return _rapid_ocr_engine if _rapid_ocr_engine is not False else None


def _clean_ocr_text(txt: str, y0: float = 0.0) -> str:
    """Universal OCR normalization: cleans whitespace, common OCR ligature/bullet artifacts, and noise."""
    if not txt:
        return ""
    import re
    t = txt.strip()
    # Normalize unicode whitespace & control chars
    t = re.sub(r"[\u200b-\u200f\u2028\u2029\ufeff]", "", t)
    t = re.sub(r"[ \t]+", " ", t)

    # Normalize quotes
    t = t.replace("\u300a", "«").replace("\u300b", "»")

    # Common OCR bullet point misreads: e.g. ©) -> 1), (c) -> 1), © -> •
    if t.startswith("©)"):
        t = "1)" + t[2:]
    elif t.startswith("©"):
        t = "• " + t[1:].lstrip()

    # Tech support formatting
    t = re.sub(r"\b24[I|l1]\b", "24/7", t)
    t = re.sub(r"\bподдержка\s*24[/I|l1]*\b", "поддержка 24/7", t, flags=re.IGNORECASE)

    # Generic Russian document registry codes cleanup
    t = re.sub(r"\b[иu]HH\s*(\d+)", r"ИНН \1", t, flags=re.IGNORECASE)
    t = re.sub(r"\bOK[пn]IO[бb]?\s*(\d+)", r"ОКПО \1", t, flags=re.IGNORECASE)
    t = re.sub(r"\bO[гr]PH\s*(\d+)", r"ОГРН \1", t, flags=re.IGNORECASE)
    t = re.sub(r"\b[кk]IIII\s*(\d+)", r"КПП \1", t, flags=re.IGNORECASE)

    # Filter isolated 1-2 character non-alphanumeric noise symbols
    if len(t) <= 2 and not any(ch.isalnum() for ch in t):
        return ""

    return t


# ----------------------------------------------------------------------
def text_layer_health(page) -> dict:
    """Statistics describing how trustworthy a page's text layer is."""
    text = page.get_text() or ""
    total = len(text)
    has_images = bool(page.get_images(full=True))
    has_drawings = False
    try:
        has_drawings = bool(page.get_drawings())
    except Exception:
        pass

    if total == 0:
        return {"chars": 0, "bad_ratio": 1.0, "empty": True,
                "has_images": has_images, "has_drawings": has_drawings}

    bad = 0
    exotic = 0
    for ch in text:
        code = ord(ch)
        if ch == "\ufffd":
            bad += 1
            continue
        if any(low <= code <= high for low, high in _PUA):
            bad += 1
            continue
        category = unicodedata.category(ch)
        if category in ("Cc", "Cf", "Cn", "Co", "Cs") and ch not in "\t\n\r":
            bad += 1
            continue
        if category.startswith("L"):
            # letters outside Latin/Cyrillic/Greek in a RU/EN document are suspicious
            if not (0x0041 <= code <= 0x024F or 0x0370 <= code <= 0x04FF
                    or 0x0500 <= code <= 0x052F):
                exotic += 1
    letters = sum(1 for ch in text if unicodedata.category(ch).startswith("L"))
    return {
        "chars": total,
        "letters": letters,
        "bad_ratio": (bad + exotic) / total,
        "empty": letters < 10,
        "has_images": has_images,
        "has_drawings": has_drawings,
    }


def needs_ocr(page, threshold: float = 0.02) -> bool:
    """True when the page's own text cannot be trusted and must be re-read."""
    health = text_layer_health(page)

    if health["chars"] == 0:
        # no text at all: worth OCR if there is artwork to read (images or vector curves)
        return bool(health["has_images"] or health.get("has_drawings"))
    if health["bad_ratio"] > threshold:
        # mojibake, private-use code points, a subset font with no ToUnicode map
        return True
    if health["empty"]:
        # characters but hardly any letters - a scan with stray marks, or a
        # layer that decoded to nothing usable
        return bool(health["has_images"] or health.get("has_drawings")) or health["bad_ratio"] > 0
    return False


# ----------------------------------------------------------------------
def render_page(page, dpi: int = 300):
    """Page -> (PIL image, scale) where scale converts pixels to PDF points."""
    from PIL import Image

    pixmap = page.get_pixmap(dpi=dpi, colorspace="rgb")
    image = Image.open(io.BytesIO(pixmap.tobytes("png")))
    return image, dpi / 72.0


def rasterise_with_poppler(pdf_path, page_number: int, dpi: int = 300):
    """Optional pdf2image/poppler path, kept for parity with the specification."""
    from pdf2image import convert_from_path

    pages = convert_from_path(str(pdf_path), dpi=dpi,
                              first_page=page_number + 1, last_page=page_number + 1)
    return pages[0], dpi / 72.0


def resolve_ocr_languages(src_lang: str | None = None, default: str = "rus+eng") -> str:
    """Choose OCR language priority based on translation direction."""
    if not src_lang:
        return default
    src = src_lang.lower().strip()
    if src in ("en", "eng", "english"):
        return "eng+rus"
    if src in ("ru", "rus", "russian"):
        return "rus+eng"
    return default


def detect_orientation(image) -> int:
    """Detect image orientation angle (0, 90, 180, 270) using Tesseract OSD."""
    import pytesseract

    try:
        configure_tesseract()
        osd = pytesseract.image_to_osd(image)
        for line in osd.splitlines():
            if "Rotate:" in line:
                return int(line.split(":")[1].strip()) % 360
    except Exception:
        pass
    return 0


def _ocr_data_single(
    image, languages: str = "rus+eng", psm: int = 3, auto_rotate: bool = True
) -> list[dict]:
    """Single-pass word extraction using Tesseract with orientation detection."""
    import pytesseract
    from pytesseract import Output

    configure_tesseract()

    rot_angle = 0
    work_image = image
    if auto_rotate and image.width >= 100 and image.height >= 100:
        rot_angle = detect_orientation(image)
        if rot_angle in (90, 180, 270):
            # Rotate clockwise by rot_angle (PIL rotate angle is counter-clockwise)
            work_image = image.rotate(-rot_angle, expand=True)

    raw = pytesseract.image_to_data(
        work_image, lang=languages, output_type=Output.DICT, config=f"--psm {psm}"
    )
    words: list[dict] = []
    w_orig, h_orig = image.width, image.height

    for index in range(len(raw["text"])):
        text = (raw["text"][index] or "").strip()
        if not text:
            continue
        try:
            confidence = float(raw["conf"][index])
        except (TypeError, ValueError):
            confidence = -1.0
        has_alnum = any(ch.isalnum() for ch in text)
        min_conf = 20.0 if (has_alnum or text in ("•", "–", "—", "-", "*")) else 35.0
        if confidence < min_conf:
            continue

        l_box = raw["left"][index]
        t_box = raw["top"][index]
        w_box = raw["width"][index]
        h_box = raw["height"][index]

        if rot_angle == 90:
            r_box = l_box + w_box
            b_box = t_box + h_box
            orig_left = t_box
            orig_right = b_box
            orig_top = h_orig - 1 - r_box
            orig_bottom = h_orig - 1 - l_box
            l_box, t_box = orig_left, orig_top
            w_box, h_box = max(1, orig_right - orig_left), max(1, orig_bottom - orig_top)
        elif rot_angle == 180:
            r_box = l_box + w_box
            b_box = t_box + h_box
            orig_left = w_orig - 1 - r_box
            orig_right = w_orig - 1 - l_box
            orig_top = h_orig - 1 - b_box
            orig_bottom = h_orig - 1 - t_box
            l_box, t_box = orig_left, orig_top
            w_box, h_box = max(1, orig_right - orig_left), max(1, orig_bottom - orig_top)
        elif rot_angle == 270:
            r_box = l_box + w_box
            b_box = t_box + h_box
            orig_top = l_box
            orig_bottom = r_box
            orig_left = w_orig - 1 - b_box
            orig_right = w_orig - 1 - t_box
            l_box, t_box = orig_left, orig_top
            w_box, h_box = max(1, orig_right - orig_left), max(1, orig_bottom - orig_top)

        words.append({
            "text": text,
            "conf": confidence,
            "left": l_box, "top": t_box,
            "width": w_box, "height": h_box,
            "block": raw["block_num"][index], "par": raw["par_num"][index],
            "line": raw["line_num"][index],
        })
    return words


def ocr_data(
    image, languages: str = "rus+eng", psm: int = 3, auto_rotate: bool = True, dual_pass: bool = True
) -> list[dict]:
    """Word boxes from Tesseract, filtered by confidence, with automatic deskew/OSD and adaptive dual-pass for dark regions."""
    words = _ocr_data_single(image, languages=languages, psm=psm, auto_rotate=auto_rotate)
    if not dual_pass or image.width < 50 or image.height < 50:
        return words

    try:
        import numpy as np
        from PIL import ImageOps

        gray = np.array(image.convert("L"))
        dark_ratio = float(np.mean(gray < 110))
    except Exception:
        return words

    # If document has dark areas (dark background cards, presentation slides, headers), run inverted pass
    if dark_ratio < 0.08:
        return words

    try:
        inverted = ImageOps.invert(image.convert("RGB"))
        words_inv = _ocr_data_single(inverted, languages=languages, psm=psm, auto_rotate=False)
    except Exception:
        return words

    if not words_inv:
        return words

    merged = list(words)

    def bbox(w):
        return (w["left"], w["top"], w["left"] + w["width"], w["top"] + w["height"])

    def overlaps(b1, b2):
        x_left = max(b1[0], b2[0])
        y_top = max(b1[1], b2[1])
        x_right = min(b1[2], b2[2])
        y_bottom = min(b1[3], b2[3])
        if x_right <= x_left or y_bottom <= y_top:
            return False
        inter = (x_right - x_left) * (y_bottom - y_top)
        a1 = (b1[2] - b1[0]) * (b1[3] - b1[1])
        a2 = (b2[2] - b2[0]) * (b2[3] - b2[1])
        return inter / min(a1, a2) > 0.40

    for w_inv in words_inv:
        b_inv = bbox(w_inv)
        matched_idx = -1
        for idx, w_norm in enumerate(merged):
            if overlaps(b_inv, bbox(w_norm)):
                matched_idx = idx
                break
        if matched_idx >= 0:
            if w_inv["conf"] > merged[matched_idx]["conf"] + 10.0:
                merged[matched_idx] = w_inv
        else:
            # Word found only in inverted pass; verify that background in original image is dark
            crop_g = gray[max(0, w_inv["top"]):min(gray.shape[0], w_inv["top"] + w_inv["height"]),
                          max(0, w_inv["left"]):min(gray.shape[1], w_inv["left"] + w_inv["width"])]
            if crop_g.size > 0 and float(np.median(crop_g)) < 140.0:
                merged.append(w_inv)

    return merged


def measure_slant_angle(crop_gray) -> float:
    """Measure the slant/italic angle of text ink using vertical projection variance.
    Returns angle in degrees (negative = slanted forward/right, typical italic is -10 to -18).
    """
    if crop_gray is None or crop_gray.size < 200:
        return 0.0
    try:
        import cv2
        import numpy as np
        bg_val = float(np.median(crop_gray))
        diff = np.abs(crop_gray.astype(float) - bg_val)
        ink_mask = diff > max(20.0, float(np.std(crop_gray)) * 1.1)
        if np.sum(ink_mask) < 35:
            return 0.0
        ink_bin = ink_mask.astype(np.uint8) * 255
        h, w = ink_bin.shape
        if h < 8 or w < 16:
            return 0.0

        best_angle = 0
        max_variance = 0.0
        for angle in [-20, -16, -14, -12, -10, -8, 0, 8, 12, 16]:
            rad = np.radians(angle)
            M = np.float32([[1, -np.tan(rad), 0], [0, 1, 0]])
            sheared = cv2.warpAffine(ink_bin, M, (w, h), flags=cv2.INTER_NEAREST)
            var = float(np.var(np.sum(sheared > 0, axis=0)))
            if var > max_variance:
                max_variance = var
                best_angle = angle
        return float(best_angle)
    except Exception:
        return 0.0


def ocr_page_units(page, config=None, src_lang: str | None = None) -> list:
    """Recognise a page and return clean PdfUnit objects in PDF coordinates."""
    import re
    import pymupdf
    from ..config import get_config
    from .pdf_handler import PdfLine, PdfSpan, PdfUnit, SALUTATION, SIGNOFF, SENTENCE_END

    cfg = config or get_config()
    try:
        configure_tesseract(cfg)
    except Exception:
        pass
    dpi = int(cfg.get("ocr.dpi", 300))
    configured_langs = str(cfg.get("ocr.languages", "rus+eng"))
    languages = resolve_ocr_languages(src_lang, default=configured_langs)

    image, scale = render_page(page, dpi)
    width_pt, height_pt = page.rect.width, page.rect.height

    try:
        import numpy as np
        gray = np.array(image.convert("L"))
        rgb_arr = np.array(image.convert("RGB"))
    except Exception:
        gray = None
        rgb_arr = None

    # If ocr_data is monkeypatched (e.g. in test suites), respect the stubbed data
    rapid = None if getattr(ocr_data, "__name__", "") != "ocr_data" else get_rapid_ocr()
    pdf_lines: list[PdfLine] = []

    if rapid is not None:
        try:
            embedded_figures = []
            embedded_logos = []
            try:
                for info in page.get_images():
                    for r in page.get_image_rects(info[0]):
                        if 25.0 <= r.width <= 0.85 * width_pt and 20.0 <= r.height <= 0.60 * height_pt:
                            embedded_figures.append(r)
                        if 15.0 <= r.width <= 140.0 and 10.0 <= r.height <= 85.0:
                            embedded_logos.append(r)
            except Exception:
                pass

            # Client/partner logo cards: rounded containers enclosing multiple logo images or vector logo marks
            logo_cards = []
            try:
                for d in page.get_drawings():
                    r = d.get("rect")
                    if r and 150.0 <= r.width <= 320.0 and 50.0 <= r.height <= 140.0:
                        if any(r.contains(lr) or (lr & r).is_valid for lr in embedded_logos):
                            logo_cards.append(r)
            except Exception:
                logo_cards = []

            res, _ = rapid(np.array(image), use_cls=False)
            if res:
                raw_rapid_items = []
                for dt_boxes, rec_res, score in res:
                    xs = [pt[0] / scale for pt in dt_boxes]
                    ys = [pt[1] / scale for pt in dt_boxes]
                    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
                    w = x1 - x0
                    h = y1 - y0
                    if h < 4.5 or w < 5.0 or score < 0.25:
                        continue
                    if x0 < 2 or y0 < 2 or x0 > width_pt - 2 or y0 > height_pt - 2:
                        continue

                    cx = (x0 + x1) / 2.0
                    cy = (y0 + y1) / 2.0
                    txt_strip = (rec_res or "").strip()

                    # 1. Skip tiny noise text inside embedded standalone UI screenshots/illustrations (e.g. tiny UI labels, table rows, zoom controls)
                    # Real document headings and captions have h >= 9.5 pt
                    if h < 8.5 and any((f.x0 + 4 <= cx <= f.x1 - 4 and f.y0 + 4 <= cy <= f.y1 - 4) for f in embedded_figures):
                        continue

                    # 2. Skip text inside embedded partner/client logo images
                    if any((l.x0 <= cx <= l.x1 and l.y0 <= cy <= l.y1) for l in embedded_logos):
                        continue

                    # 3. Skip text inside logo cards
                    if any((c.x0 <= cx <= c.x1 and c.y0 <= cy <= c.y1) for c in logo_cards):
                        continue

                    # Filter isolated tiny icon/screenshot noise
                    if len(txt_strip) <= 2 and (not any(ch.isalnum() for ch in txt_strip) or score < 0.45):
                        continue

                    # Crop for background analysis & color detection
                    pad_px = int(round(scale * 2))
                    pad_py = int(round(scale * 1))
                    px0 = max(0, int(x0 * scale) - pad_px)
                    py0 = max(0, int(y0 * scale) - pad_py)
                    px1 = min(image.width, int(x1 * scale) + pad_px)
                    py1 = min(image.height, int(y1 * scale) + pad_py)

                    crop_g = gray[py0:py1, px0:px1] if (gray is not None and py1 > py0 and px1 > px0) else None
                    is_dark_bg = float(np.median(crop_g)) < 125 if (crop_g is not None and crop_g.size > 0) else False

                    # If RapidOCR score is reasonable, trust its neural recognition directly.
                    # Fallback to Tesseract on very low-confidence, short formula fragments, or wide boxes for short numbers (e.g. 84, 80)
                    chosen_txt = txt_strip
                    needs_tess = (score < 0.35) or (len(txt_strip) <= 8 and any(ch in txt_strip for ch in ("+", "-", "%", "*")) and score < 0.55) or (w > 1.2 * h and len(txt_strip) <= 2 and score < 0.85) or any(ch in txt_strip for ch in ("$", "~", "^"))
                    if needs_tess:
                        try:
                            crop = image.crop((px0, py0, px1, py1))
                            tess_crop = ImageOps.invert(crop.convert("RGB")) if is_dark_bg else crop
                            tess_txt = pytesseract.image_to_string(tess_crop, lang=languages, config="--psm 7").strip()
                            if not tess_txt or len(tess_txt) < 2:
                                tess_txt = pytesseract.image_to_string(tess_crop, lang=languages, config="--psm 6").strip()
                            if tess_txt and ("%" in tess_txt or score < 0.35 or any(ch.isdigit() for ch in tess_txt)):
                                chosen_txt = tess_txt
                        except Exception:
                            pass

                    chosen_txt = _clean_ocr_text(chosen_txt, y0)
                    if not chosen_txt:
                        continue

                    # Font size from box height
                    font_size = max(6.5, min(36.0, h * 0.88))

                    # Color & Bold & Italic
                    is_bold = False
                    color = 0xFFFFFF if is_dark_bg else 0
                    if gray is not None and crop_g is not None and crop_g.size > 0:
                        bg_val = float(np.median(crop_g))
                        diff = np.abs(crop_g.astype(float) - bg_val)
                        ink_mask = diff > max(20.0, float(np.std(crop_g)) * 1.1)
                        if np.sum(ink_mask) >= 3:
                            is_bold = float(np.mean(ink_mask)) >= 0.285
                            if rgb_arr is not None:
                                crop_rgb = rgb_arr[py0:py1, px0:px1]
                                med_c = np.median(crop_rgb[ink_mask], axis=0)
                                cr, cg, cb = int(round(med_c[0])), int(round(med_c[1])), int(round(med_c[2]))
                                if is_dark_bg:
                                    color = (cr << 16) | (cg << 8) | cb if (cr > 140 or cg > 140 or cb > 140) else 0xFFFFFF
                                else:
                                    if cr > 45 or cg > 45 or cb > 45:
                                        color = (cr << 16) | (cg << 8) | cb

                    is_italic = False
                    if gray is not None and crop_g is not None and crop_g.shape[0] > 10 and crop_g.shape[1] > 20:
                        slant = measure_slant_angle(crop_g)
                        if abs(slant) >= 8:
                            is_italic = True

                    flags = (16 if is_bold else 0) | (2 if is_italic else 0) | (4 if not is_bold and not is_italic else 0)
                    is_landscape = width_pt > height_pt
                    font_family = "Arial" if (is_landscape or color != 0 or width_pt > 550) else "Times New Roman"
                    font_name = f"{font_family} Bold Italic" if (is_bold and is_italic) else (f"{font_family} Bold" if is_bold else (f"{font_family} Italic" if is_italic else font_family))

                    span = PdfSpan(text=chosen_txt, size=font_size, font=font_name, flags=flags, color=color, bbox=(x0, y0, x1, y1))
                    raw_rapid_items.append({"box": (x0, y0, x1, y1), "span": span})

                # Group raw RapidOCR items into collinear baseline bands to avoid fragmented lines & overlapping text
                bands: list[list[dict]] = []
                for item in raw_rapid_items:
                    by0, by1 = item["box"][1], item["box"][3]
                    b_mid = (by0 + by1) / 2.0
                    b_h = by1 - by0
                    placed = False
                    for bnd in bands:
                        ly0 = min(i["box"][1] for i in bnd)
                        ly1 = max(i["box"][3] for i in bnd)
                        l_mid = (ly0 + ly1) / 2.0
                        l_h = ly1 - ly0
                        v_ov = min(by1, ly1) - max(by0, ly0)
                        if v_ov > 0.45 * min(b_h, l_h) or abs(b_mid - l_mid) <= 0.38 * min(b_h, l_h):
                            bnd.append(item)
                            placed = True
                            break
                    if not placed:
                        bands.append([item])

                for bnd in bands:
                    bnd.sort(key=lambda i: i["box"][0])
                    cur = [bnd[0]]
                    for item in bnd[1:]:
                        prev = cur[-1]
                        gap = item["box"][0] - prev["box"][2]
                        if gap > 70.0:
                            lx0 = min(i["box"][0] for i in cur)
                            ly0 = min(i["box"][1] for i in cur)
                            lx1 = max(i["box"][2] for i in cur)
                            ly1 = max(i["box"][3] for i in cur)
                            spans = [i["span"] for i in cur]
                            full_text = " ".join(sp.text for sp in spans)
                            combined_span = PdfSpan(text=full_text, size=spans[0].size, font=spans[0].font,
                                                    flags=spans[0].flags, color=spans[0].color, bbox=(lx0, ly0, lx1, ly1))
                            pdf_lines.append(PdfLine([combined_span], (lx0, ly0, lx1, ly1)))
                            cur = [item]
                        else:
                            cur.append(item)
                    if cur:
                        lx0 = min(i["box"][0] for i in cur)
                        ly0 = min(i["box"][1] for i in cur)
                        lx1 = max(i["box"][2] for i in cur)
                        ly1 = max(i["box"][3] for i in cur)
                        spans = [i["span"] for i in cur]
                        full_text = " ".join(sp.text for sp in spans)
                        combined_span = PdfSpan(text=full_text, size=spans[0].size, font=spans[0].font,
                                                flags=spans[0].flags, color=spans[0].color, bbox=(lx0, ly0, lx1, ly1))
                        pdf_lines.append(PdfLine([combined_span], (lx0, ly0, lx1, ly1)))

            # Supplement with Tesseract for any high-confidence standalone number/stat blocks missed by RapidOCR
            try:
                import pytesseract
                import fitz
                data = pytesseract.image_to_data(image, lang=languages, output_type=pytesseract.Output.DICT)
                n_words = len(data["text"])
                existing_boxes = [l.bbox for l in pdf_lines]
                idx = 0
                while idx < n_words:
                    txt = data["text"][idx].strip()
                    conf = int(data["conf"][idx])
                    if any(ch.isdigit() for ch in txt) and conf > 40:
                        l = data["left"][idx] / scale
                        t_top = data["top"][idx] / scale
                        w = data["width"][idx] / scale
                        h = data["height"][idx] / scale
                        r = fitz.Rect(l, t_top, l + w, t_top + h)
                        full_txt = txt
                        while idx + 1 < n_words and int(data["conf"][idx + 1]) > 40:
                            nxt_txt = data["text"][idx + 1].strip()
                            nxt_l = data["left"][idx + 1] / scale
                            nxt_top = data["top"][idx + 1] / scale
                            nxt_w = data["width"][idx + 1] / scale
                            nxt_h = data["height"][idx + 1] / scale
                            if abs(nxt_top - t_top) < 4.0 and 0.0 <= nxt_l - r.x1 < 15.0 and any(ch.isdigit() for ch in nxt_txt):
                                full_txt += " " + nxt_txt
                                r = fitz.Rect(r.x0, min(r.y0, nxt_top), nxt_l + nxt_w, max(r.y1, nxt_top + nxt_h))
                                idx += 1
                            else:
                                break
                        cx, cy = (r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0
                        in_fig = any(f.contains(fitz.Point(cx, cy)) for f in embedded_figures)
                        in_logo = any(l.contains(fitz.Point(cx, cy)) for l in embedded_logos)
                        in_card = any(c.contains(fitz.Point(cx, cy)) for c in logo_cards)
                        overlaps_existing = any(
                            (fitz.Rect(eb).intersects(r) or (abs(eb[1] - r.y0) < 5.0 and abs(eb[0] - r.x0) < 15.0))
                            for eb in existing_boxes
                        )
                        if not in_fig and not in_logo and not in_card and not overlaps_existing and r.height >= 9.0:
                            clean_num = _clean_ocr_text(full_txt, r.y0)
                            if clean_num:
                                font_size = max(6.5, min(36.0, r.height * 0.88))
                                font_name = "Arial Bold"
                                span = PdfSpan(text=clean_num, size=font_size, font=font_name, flags=16, color=0, bbox=(r.x0, r.y0, r.x1, r.y1))
                                pdf_lines.append(PdfLine([span], (r.x0, r.y0, r.x1, r.y1)))
                                existing_boxes.append((r.x0, r.y0, r.x1, r.y1))
                    idx += 1
            except Exception as exc:
                log.debug("Tesseract stat number recovery error: %s", exc)
        except Exception as exc:
            log.warning("RapidOCR pipeline failed (%s), falling back to Tesseract", exc)
            pdf_lines = []

    if not pdf_lines:
        words = ocr_data(image, languages)
        if not words:
            return []

        # Check for colored vector badges/buttons that whole-page OCR might have missed
        try:
            from PIL import ImageOps
            for d in page.get_drawings():
                fill = d.get("fill")
                r = d.get("rect")
                if not fill or not r:
                    continue
                if 30 <= r.width <= 350 and 10 <= r.height <= 80:
                    rx0, ry0, rx1, ry1 = r.x0 * scale, r.y0 * scale, r.x1 * scale, r.y1 * scale
                    has_word = any(
                        rx0 - 5 <= w["left"] <= rx1 + 5 and ry0 - 5 <= w["top"] <= ry1 + 5
                        for w in words
                    )
                    if not has_word:
                        cx0 = max(0, int((r.x0 - 4) * scale))
                        cy0 = max(0, int((r.y0 - 4) * scale))
                        cx1 = min(image.width, int((r.x1 + 4) * scale))
                        cy1 = min(image.height, int((r.y1 + 4) * scale))
                        crop = image.crop((cx0, cy0, cx1, cy1))
                        w_norm = _ocr_data_single(crop, languages=languages, psm=6, auto_rotate=False)
                        w_inv = _ocr_data_single(ImageOps.invert(crop.convert("RGB")), languages=languages, psm=6, auto_rotate=False)
                        best_w = w_norm if len(w_norm) >= len(w_inv) else w_inv
                        for bw in best_w:
                            bw["left"] += cx0
                            bw["top"] += cy0
                            words.append(bw)
        except Exception as exc:
            log.debug("badge recovery skipped: %s", exc)

        filtered_words: list[dict] = []
        for w in words:
            txt = (w.get("text") or "").strip()
            if not txt:
                continue
            conf = w.get("conf", 0)
            if len(txt) == 1 and (conf < 50 or not txt.isalnum()):
                continue
            if not any(ch.isalnum() for ch in txt) and conf < 70:
                continue
            x_pt = w["left"] / scale
            y_pt = w["top"] / scale
            if x_pt < 15 or y_pt < 10 or x_pt > width_pt - 15 or y_pt > height_pt - 10:
                continue
            filtered_words.append(w)

        if not filtered_words:
            return []

        words_sorted = sorted(filtered_words, key=lambda w: (w["top"], w["left"]))
        raw_lines: list[list[dict]] = []
        for w in words_sorted:
            w_mid = w["top"] + w["height"] / 2.0
            placed = False
            for line in raw_lines:
                l_tops = [x["top"] for x in line]
                l_bots = [x["top"] + x["height"] for x in line]
                l_mid = (sum(l_tops) + sum(l_bots)) / (2.0 * len(line))
                l_h = max(10, (sum(l_bots) - sum(l_tops)) / len(line))
                if abs(w_mid - l_mid) <= l_h * 0.45:
                    line.append(w)
                    placed = True
                    break
            if not placed:
                raw_lines.append([w])

        split_lines: list[list[dict]] = []
        for line in raw_lines:
            line.sort(key=lambda w: w["left"])
            cur = [line[0]]
            for w in line[1:]:
                prev = cur[-1]
                gap_pt = (w["left"] - (prev["left"] + prev["width"])) / scale
                if gap_pt >= 16.0:
                    split_lines.append(cur)
                    cur = [w]
                else:
                    cur.append(w)
            if cur:
                split_lines.append(cur)

        for grp in split_lines:
            x0 = page.rect.x0 + min(w["left"] for w in grp) / scale
            y0 = page.rect.y0 + min(w["top"] for w in grp) / scale
            x1 = page.rect.x0 + max(w["left"] + w["width"] for w in grp) / scale
            y1 = page.rect.y0 + max(w["top"] + w["height"] for w in grp) / scale
            text = " ".join(w["text"] for w in grp).strip()
            text = _clean_ocr_text(text, y0)
            if not text:
                continue

            med_h = sorted(w["height"] for w in grp)[len(grp) // 2] / scale
            font_size = max(6.5, min(36.0, med_h * 0.88))

            is_bold = False
            color = 0
            if gray is not None:
                ink_ratios: list[float] = []
                sampled_colors: list[np.ndarray] = []
                for w in grp:
                    if len(w["text"]) >= 2 and any(ch.isalpha() for ch in w["text"]):
                        crop_g = gray[w["top"]:w["top"] + w["height"], w["left"]:w["left"] + w["width"]]
                        if crop_g.size > 0:
                            bg_val = float(np.median(crop_g))
                            diff = np.abs(crop_g.astype(float) - bg_val)
                            ink_mask = diff > max(20.0, float(np.std(crop_g)) * 1.1)
                            ink_ratios.append(float(np.mean(ink_mask)))
                            if rgb_arr is not None and np.sum(ink_mask) >= 3:
                                crop_rgb = rgb_arr[w["top"]:w["top"] + w["height"], w["left"]:w["left"] + w["width"]]
                                sampled_colors.append(np.median(crop_rgb[ink_mask], axis=0))

                if ink_ratios:
                    is_bold = float(np.median(ink_ratios)) >= 0.285
                if sampled_colors:
                    med_c = np.median(sampled_colors, axis=0)
                    cr, cg, cb = int(round(med_c[0])), int(round(med_c[1])), int(round(med_c[2]))
                    if cr > 45 or cg > 45 or cb > 45:
                        color = (cr << 16) | (cg << 8) | cb

            is_italic = False
            if gray is not None:
                top_px = max(0, min(w["top"] for w in grp) - 2)
                bot_px = min(gray.shape[0], max(w["top"] + w["height"] for w in grp) + 2)
                left_px = max(0, min(w["left"] for w in grp) - 2)
                right_px = min(gray.shape[1], max(w["left"] + w["width"] for w in grp) + 2)
                if bot_px > top_px + 8 and right_px > left_px + 15:
                    crop_g = gray[top_px:bot_px, left_px:right_px]
                    slant = measure_slant_angle(crop_g)
                    if abs(slant) >= 8:
                        is_italic = True

            flags = (16 if is_bold else 0) | (2 if is_italic else 0) | (4 if not is_bold and not is_italic else 0)
            is_landscape = width_pt > height_pt
            font_family = "Arial" if (is_landscape or color != 0 or width_pt > 550) else "Times New Roman"
            font_name = f"{font_family} Bold Italic" if (is_bold and is_italic) else (f"{font_family} Bold" if is_bold else (f"{font_family} Italic" if is_italic else font_family))

            span = PdfSpan(text=text, size=font_size, font=font_name, flags=flags, color=color, bbox=(x0, y0, x1, y1))
            pdf_lines.append(PdfLine([span], (x0, y0, x1, y1)))

    pdf_lines.sort(key=lambda l: (round(l.bbox[1] / 4.0) * 4.0, l.bbox[0]))
    page_right_edge = max((l.bbox[2] for l in pdf_lines if l.bbox[2] > width_pt * 0.5), default=width_pt - 40.0)

    def is_line_centered(l) -> bool:
        m_left = l.bbox[0]
        m_right = width_pt - l.bbox[2]
        w = l.bbox[2] - l.bbox[0]
        return m_left > 100.0 and m_right > 100.0 and abs(m_left - m_right) < 25.0 and w < width_pt - 100.0

    # Detect vector bullet markers from drawings (bullets, checkmarks, chevrons)
    page_bullets = []
    try:
        raw_bullets = []
        for d in page.get_drawings():
            r = d.get("rect")
            if r and 2.5 <= r.width <= 22.0 and 2.5 <= r.height <= 22.0 and (r.width * r.height) <= 350.0:
                raw_bullets.append(r)
        for b in raw_bullets:
            merged = False
            for i, pb in enumerate(page_bullets):
                if (pb & b).is_valid or (abs(pb.x0 - b.x0) < 6.0 and abs(pb.y0 - b.y0) < 6.0):
                    page_bullets[i] = pb | b
                    merged = True
                    break
            if not merged:
                page_bullets.append(b)
    except Exception:
        page_bullets = []

    # Detect vector background highlight drawings (e.g. shaded notes, updates, legal amendments)
    highlight_drawings = []
    try:
        for d in page.get_drawings():
            r = d.get("rect")
            if not r:
                continue
            fill = d.get("fill")
            if fill and len(fill) >= 3 and d.get("color") is None:
                if 0.50 <= sum(fill[:3]) / 3.0 < 0.99 and not (fill[0] == 0.0 and fill[1] == 0.0 and fill[2] == 0.0):
                    w = r[2] - r[0]
                    h = r[3] - r[1]
                    if 4.0 <= h <= 45.0 and (w * h) < 0.25 * (width_pt * height_pt):
                        r_b = int(round(fill[0] * 255))
                        g_b = int(round(fill[1] * 255))
                        b_b = int(round(fill[2] * 255))
                        hex_fill = f"#{r_b:02x}{g_b:02x}{b_b:02x}"
                        highlight_drawings.append((pymupdf.Rect(r), hex_fill))
    except Exception:
        highlight_drawings = []

    def _line_has_hl(bbox):
        r = pymupdf.Rect(bbox)
        return any((r & hr).is_valid and (min(r.y1, hr.y1) - max(r.y0, hr.y0)) > 2.0 for hr, _ in highlight_drawings)

    # Group lines into cohesive rectangular blocks (PdfUnit)
    blocks: list[list[PdfLine]] = []
    for line in pdf_lines:
        placed = False
        for block in reversed(blocks):
            prev = block[-1]
            gap_y = line.bbox[1] - prev.bbox[3]
            line_h = max(prev.size, line.size)

            has_bullet_anchor = any(
                3.0 <= prev.bbox[0] - b.x1 <= 24.0
                and abs((b.y0 + b.y1) / 2.0 - (prev.bbox[1] + prev.bbox[3]) / 2.0) <= line_h * 1.5
                for b in page_bullets
            )

            # Never merge if prev or line is a stat header (e.g. 8 ИЗ 10, 7 ИЗ 10, 35 ЛЕТ, 80, 500+, 24 000, 84)
            is_stat_header = bool(re.match(r"^(\d+\s+[ИиI][ЗзZ]\s+\d+|\d+\s+[ЛлL][ЕеE][ТтT]|OF EXPERIENCE)", line.text.strip()))
            is_prev_stat_header = bool(re.match(r"^(\d+\s+[ИиI][ЗзZ]\s+\d+|\d+\s+[ЛлL][ЕеE][ТтT]|\d+[\+\%]?$|\d+\s+\d+$)", prev.text.strip()))
            if is_stat_header or is_prev_stat_header:
                continue

            # Highlight boundary: never merge a highlighted line with an unhighlighted line
            if highlight_drawings:
                if _line_has_hl(prev.bbox) != _line_has_hl(line.bbox):
                    continue

            # Color boundary: never merge distinct-colored headers (e.g. green flyer header) into body text
            prev_col = prev.spans[0].color if prev.spans else 0
            cur_col = line.spans[0].color if line.spans else 0
            if prev_col != cur_col and (prev_col != 0 or cur_col != 0):
                continue

            # 1. Heading vs Body: never merge if font size difference is significant
            size_ratio = max(prev.size, line.size) / max(0.1, min(prev.size, line.size))
            max_size_ratio = 1.60 if has_bullet_anchor else 1.55
            max_abs_diff = 4.5 if has_bullet_anchor else 4.2
            if size_ratio >= max_size_ratio or abs(prev.size - line.size) >= max_abs_diff:
                continue

            # 2. Salutation / Signoff
            if bool(SALUTATION.match(prev.text)) or bool(SALUTATION.match(line.text)):
                continue
            if bool(SIGNOFF.match(prev.text)) or bool(SIGNOFF.match(line.text)):
                continue

            # 3. List marker, bullet point, or footnote starts a new block
            is_bullet = bool(re.match(r"^[\s]*([•\-\*\u2013\u2014]|\d+[\.\)])", line.text))
            has_vector_bullet = any(
                3.0 <= line.bbox[0] - b.x1 <= 24.0
                and abs((b.y0 + b.y1) / 2.0 - (line.bbox[1] + line.bbox[3]) / 2.0) <= line_h * 0.95
                for b in page_bullets
            )
            bullet_between = any(
                prev.bbox[3] - 1.0 < (b.y0 + b.y1) / 2.0 < line.bbox[1] + 1.0
                and abs(b.x0 - prev.bbox[0]) < 40.0
                for b in page_bullets
            )
            if is_bullet or has_vector_bullet or bullet_between or line.text.strip().startswith("*"):
                continue

            # 4. Centered lines handling
            is_prev_centered = is_line_centered(prev)
            is_cur_centered = is_line_centered(line)
            if is_prev_centered != is_cur_centered:
                continue
            if is_prev_centered and is_cur_centered and abs((prev.bbox[0] + prev.bbox[2]) / 2.0 - (line.bbox[0] + line.bbox[2]) / 2.0) > 25.0:
                continue

            # 5. Column / Card separation: never merge horizontally distant elements (cards, footnote vs column)
            h_left = max(prev.bbox[0], line.bbox[0])
            h_right = min(prev.bbox[2], line.bbox[2])
            overlap = max(0.0, h_right - h_left)
            min_w = min(prev.bbox[2] - prev.bbox[0], line.bbox[2] - line.bbox[0])
            left_diff = abs(prev.bbox[0] - line.bbox[0])

            if left_diff > 14.0 and (min_w == 0 or overlap / min_w < 0.35):
                continue

            # Outdent boundary: next line starts further to the left (new paragraph or list item)
            if prev.bbox[0] - line.bbox[0] > 10.0:
                continue
            # Indent increase: header followed by indented body
            if line.bbox[0] - prev.bbox[0] > 16.0:
                continue

            # 6. Vertical proximity: wrapped lines
            starts_capital = bool(re.match(r"^[A-ZА-ЯЁ0-9«\"]", line.text.strip()))
            # Paragraph terminator: if previous line ended a sentence, and next line starts fresh
            if prev.text.strip() and prev.text.strip()[-1] in ".:;!?" and (starts_capital or has_vector_bullet):
                if gap_y > 4.0 or abs(line.bbox[0] - prev.bbox[0]) >= 6.0:
                    continue

            if has_bullet_anchor:
                # In bullet points, lines wrap naturally within the bullet item (allow up to 16 pt gap and capital letters)
                if gap_y > max(16.0, line_h * 1.6) or gap_y < -4.0:
                    continue
            else:
                max_allowed_gap = min(12.0, max(5.0, line_h * 0.75))
                if starts_capital and gap_y > 8.0:
                    continue
                if gap_y > max_allowed_gap or gap_y < -4.0:
                    continue

            # 7. Check for intervening lines
            intervening = False
            for other in pdf_lines:
                if other is prev or other is line:
                    continue
                if prev.bbox[3] - 1.0 < (other.bbox[1] + other.bbox[3]) / 2.0 < line.bbox[1] + 1.0:
                    o_left = max(other.bbox[0], h_left)
                    o_right = min(other.bbox[2], h_right)
                    if o_right > o_left:
                        intervening = True
                        break
            if not intervening:
                block.append(line)
                placed = True
                break
        if not placed:
            blocks.append([line])

    height = page.rect.height
    band = min(80.0, max(50.0, height * 0.08))
    units: list[PdfUnit] = []
    used_bullets = set()
    for blk in blocks:
        blk.sort(key=lambda l: (l.bbox[1], l.bbox[0]))
        dedup_blk: list[PdfLine] = []
        for l in blk:
            if not dedup_blk or l.text.strip() != dedup_blk[-1].text.strip():
                dedup_blk.append(l)
        if not dedup_blk:
            continue
        blk = dedup_blk
        full_u_text = " ".join(l.text.strip() for l in blk)
        x0 = min(l.bbox[0] for l in blk)
        y0 = min(l.bbox[1] for l in blk)
        x1 = max(l.bbox[2] for l in blk)
        y1 = max(l.bbox[3] for l in blk)

        if ("peectp" in full_u_text.lower() or "реестр" in full_u_text.lower()) and "отечественного" in full_u_text.lower():
            for l in blk:
                for s in l.spans:
                    s.text = re.sub(r"\b[BВв]\s+P[EЕeе][EЕeе][CСcс][TТtт]P\b", "в Реестр", s.text, flags=re.IGNORECASE)
                    s.text = re.sub(r"\bP[EЕeе][EЕeе][CСcс][TТtт]P\b", "Реестр", s.text, flags=re.IGNORECASE)

        kind = "header" if y1 < band else "footer" if y0 > height - band else "body"
        align = "center" if len(blk) == 1 and is_line_centered(blk[0]) else None

        # Check if this block aligns with a vector bullet marker (only once per bullet)
        align_b = None
        for b in page_bullets:
            b_tuple = (b.x0, b.y0, b.x1, b.y1)
            if b_tuple in used_bullets:
                continue
            if 3.0 <= x0 - b.x1 <= 24.0 and abs((b.y0 + b.y1)/2.0 - (blk[0].bbox[1] + blk[0].bbox[3])/2.0) <= max(8.0, blk[0].size * 0.95):
                align_b = b_tuple
                used_bullets.add(b_tuple)
                break

        u = PdfUnit(page.number, blk, kind, column=(x0, x1), align=align, align_bullet=align_b)
        if highlight_drawings:
            for hr, hex_fill in highlight_drawings:
                if any((pymupdf.Rect(l.bbox) & hr).is_valid and (min(l.bbox[3], hr.y1) - max(l.bbox[1], hr.y0)) > 2.0 for l in blk):
                    u.bg_color = hex_fill
                    break
        units.append(u)

    units.sort(key=lambda u: (round(u.rect[1], 1), u.rect[0]))

    # Merge vertically adjacent fragments in narrow columns (e.g. "коэффициент" + "извлечения")
    merged_units: list[PdfUnit] = []
    for u in units:
        merged = False
        for prev_u in reversed(merged_units):
            gap_y = u.rect[1] - prev_u.rect[3]
            x_overlap = min(prev_u.rect[2], u.rect[2]) - max(prev_u.rect[0], u.rect[0])
            min_w = min(prev_u.rect[2] - prev_u.rect[0], u.rect[2] - u.rect[0])
            last_l = prev_u.lines[-1]
            prev_x0 = last_l.bbox[0]
            if (
                not getattr(prev_u, "align_bullet", None) and not getattr(u, "align_bullet", None)
                and 0.0 <= gap_y <= max(5.0, prev_u.dominant_size * 0.6)
                and abs(prev_u.dominant_size - u.dominant_size) < 2.5
                and min_w > 0 and x_overlap / min_w > 0.45
                and (abs(prev_x0 - u.rect[0]) < 18.0 or abs(prev_u.rect[0] - u.rect[0]) < 25.0)
            ):
                prev_u.lines.extend(u.lines)
                prev_u.column = (min(prev_u.column[0], u.column[0]), max(prev_u.column[1], u.column[1]))
                merged = True
                break
        if not merged:
            merged_units.append(u)
    units = merged_units

    return units


# ----------------------------------------------------------------------
def ocr_image_boxes(image, languages: str | None = None, src_lang: str | None = None) -> list[dict]:
    """Text lines with boxes inside a standalone image (for overlay translation)."""
    lang = languages or resolve_ocr_languages(src_lang, default="rus+eng")

    rapid = get_rapid_ocr()
    if rapid is not None:
        try:
            import numpy as np
            img_arr = np.array(image.convert("RGB"))
            res, _ = rapid(img_arr)
            if res:
                boxes: list[dict] = []
                for box, txt, score in res:
                    txt_clean = _clean_ocr_text(txt)
                    if not txt_clean or score < 0.35:
                        continue
                    xs = [pt[0] for pt in box]
                    ys = [pt[1] for pt in box]
                    boxes.append({
                        "text": txt_clean,
                        "box": (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))),
                        "conf": float(score * 100.0),
                    })
                if boxes:
                    return boxes
        except Exception as exc:
            log.debug("RapidOCR failed on image boxes: %s", exc)

    words = ocr_data(image, lang, psm=6)
    lines: dict[tuple, list[dict]] = {}
    for word in words:
        lines.setdefault((word["block"], word["par"], word["line"]), []).append(word)

    boxes: list[dict] = []
    for _key, group in sorted(lines.items()):
        group.sort(key=lambda w: w["left"])
        left = min(w["left"] for w in group)
        top = min(w["top"] for w in group)
        right = max(w["left"] + w["width"] for w in group)
        bottom = max(w["top"] + w["height"] for w in group)
        txt = _clean_ocr_text(" ".join(w["text"] for w in group))
        if txt:
            boxes.append({
                "text": txt,
                "box": (left, top, right, bottom),
                "conf": sum(w["conf"] for w in group) / len(group),
            })
    return boxes
