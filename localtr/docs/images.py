"""Optional pass: translate text that lives inside pictures.

Each embedded image is OCR'd, the recognised lines are translated, and the
translation is painted back over the same box: the box is filled with the
colour sampled from its border so the surrounding artwork is untouched, then
the text is drawn at the largest size that still fits.  The edited image
replaces the original in the document, keeping its position and size.

This is off by default: every picture costs an OCR pass plus a model call, and
on photographs or gradient backgrounds the patched box is visible.
"""
from __future__ import annotations

import io
import logging

log = logging.getLogger("docs.images")


def translate_images_in(handler, translator, src_lang: str, tgt_lang: str, config) -> int:
    """Translate pictures inside a loaded document. Returns how many changed."""
    name = getattr(handler, "name", "")
    if name in ("docx", "pptx", "ppt", "xlsx", "xlsm"):
        return _docx_images(handler, translator, src_lang, tgt_lang, config)
    if name == "pdf":
        return _pdf_images(handler, translator, src_lang, tgt_lang, config)
    log.info("image translation is not supported for %s documents", name or "these")
    return 0


# ----------------------------------------------------------------------
def _docx_images(handler, translator, src_lang, tgt_lang, config) -> int:
    changed = 0
    for part, blob in list(handler.image_blobs()):
        new_blob = _translate_blob(blob, translator, src_lang, tgt_lang, config)
        if new_blob is not None:
            handler.replace_image(part, new_blob)
            changed += 1
    return changed


def _pdf_images(handler, translator, src_lang, tgt_lang, config) -> int:
    doc = handler.doc
    changed = 0
    seen: set[int] = set()
    ocr_pages = getattr(handler, "_ocr_pages", set())
    for page in doc:
        if page.number in ocr_pages:
            continue
        for info in page.get_images(full=True):
            xref = info[0]
            if xref in seen:
                continue
            seen.add(xref)
            try:
                blob = doc.extract_image(xref)["image"]
            except Exception:
                continue
            new_blob = _translate_blob(blob, translator, src_lang, tgt_lang, config)
            if new_blob is None:
                continue
            try:
                page.replace_image(xref, stream=new_blob)
                changed += 1
            except Exception as exc:
                log.warning("cannot replace image %s: %s", xref, exc)
    return changed


# ----------------------------------------------------------------------
def _translate_blob(blob: bytes, translator, src_lang, tgt_lang, config) -> bytes | None:
    from PIL import Image

    from .ocr import ocr_image_boxes, tesseract_available

    if not tesseract_available(config):
        raise RuntimeError("Tesseract is not installed")

    try:
        image = Image.open(io.BytesIO(blob))
        image.load()
    except Exception:
        return None
    if image.width < 40 or image.height < 20:
        return None

    try:
        boxes = ocr_image_boxes(image, src_lang=src_lang)
    except Exception as exc:
        log.warning("OCR failed on an embedded image: %s", exc)
        return None
    boxes = [b for b in boxes if b["text"].strip() and any(ch.isalpha() for ch in b["text"]) and b.get("conf", 100) >= 50.0]
    # Filter out single-word gibberish noise on photos
    boxes = [b for b in boxes if len(b["text"].strip()) >= 3 or b.get("conf", 0) >= 75.0]
    # Only translate boxes that actually contain source language text (e.g. Cyrillic for Russian)
    if src_lang == "ru":
        boxes = [b for b in boxes if any('\u0400' <= ch <= '\u04FF' for ch in b["text"])]
    elif src_lang == "en":
        boxes = [b for b in boxes if any('a' <= ch.lower() <= 'z' for ch in b["text"])]
    if not boxes:
        return None

    from ..engine.pipeline import TextItem

    items = [TextItem(b["text"], "image") for b in boxes]
    translations = translator.translate_items(items, src_lang, tgt_lang)
    if all(t == b["text"] for t, b in zip(translations, boxes)):
        return None

    rendered = _draw(image, boxes, translations)
    buffer = io.BytesIO()
    fmt = (image.format or "PNG").upper()
    if fmt not in ("PNG", "JPEG", "TIFF", "BMP"):
        fmt = "PNG"
    rendered.convert("RGB" if fmt == "JPEG" else rendered.mode).save(buffer, format=fmt)
    return buffer.getvalue()


def _draw(image, boxes, translations):
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    from . import fonts

    # 1. Seamless inpaint of text regions
    img_rgb = np.array(image.convert("RGB"))
    img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)
    h_img, w_img = img_bgr.shape[:2]
    mask = np.zeros((h_img, w_img), dtype=np.uint8)

    for box in boxes:
        left, top, right, bottom = box["box"]
        bx0 = max(0, int(left) - 2)
        by0 = max(0, int(top) - 2)
        bx1 = min(w_img, int(right) + 2)
        by1 = min(h_img, int(bottom) + 2)
        if bx1 > bx0 and by1 > by0:
            cv2.rectangle(mask, (bx0, by0), (bx1, by1), 255, -1)

    clean_bgr = cv2.inpaint(img_bgr, mask, 3, cv2.INPAINT_TELEA)
    clean_rgb = cv2.cvtColor(clean_bgr, cv2.COLOR_BGR2RGB)
    canvas = Image.fromarray(clean_rgb)
    draw = ImageDraw.Draw(canvas)

    # 2. Render translated text with exact typography and auto-fit
    for box, text in zip(boxes, translations):
        if not text.strip():
            continue
        left, top, right, bottom = box["box"]
        width, height = max(1, right - left), max(1, bottom - top)

        background = _sample_background(canvas, left, top, right, bottom)
        foreground = _contrasting(background)

        size = max(8, int(height * 0.85))
        font_path = str(fonts.font_file("sans", False, False))
        while size > 6:
            try:
                font = ImageFont.truetype(font_path, size)
            except OSError:
                font = ImageFont.load_default()
                break
            bbox = draw.textbbox((0, 0), text, font=font)
            t_w = bbox[2] - bbox[0]
            t_h = bbox[3] - bbox[1]
            if t_w <= width * 1.15 and t_h <= height * 1.15:
                break
            size -= 1
        else:
            font = ImageFont.load_default()

        bbox = draw.textbbox((0, 0), text, font=font)
        t_w, t_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x_draw = left + max(0, int((width - t_w) / 2)) if width > t_w else left
        y_draw = top + max(0, int((height - t_h) / 2))
        draw.text((x_draw, y_draw), text, fill=foreground, font=font)

    return canvas


def _sample_background(image, left, top, right, bottom):
    """Median colour of the pixels just outside the text box."""
    from PIL import ImageStat

    pad = 3
    region = image.crop((
        max(0, left - pad), max(0, top - pad),
        min(image.width, right + pad), min(image.height, bottom + pad),
    )).convert("RGB")
    try:
        stat = ImageStat.Stat(region)
        return tuple(int(v) for v in stat.median[:3])
    except Exception:
        return (255, 255, 255)


def _contrasting(background) -> tuple[int, int, int]:
    luminance = 0.299 * background[0] + 0.587 * background[1] + 0.114 * background[2]
    return (0, 0, 0) if luminance > 140 else (255, 255, 255)
