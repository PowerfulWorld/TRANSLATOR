"""A photograph or scan as a document: OCR, translate, redraw in place.

This is the one input where "preserve the formatting" cannot mean "edit the
original" - a JPEG has no text to edit, only pixels that look like text.  The
text is recognised, translated, and painted back over its own bounding box on
the original image, so the picture, its colours and everything that is not
writing stay exactly as they were.

The result is therefore an approximation by nature, and says so: patches are
visible on gradients and photographs, and a line that grows when translated
has to shrink to fit the box it came from.  For a form, a screenshot or a
scanned page - the cases people actually bring - it reads correctly.

Unlike the in-document image option this is not opt-in: the user handed us a
picture and asked for a translation, so there is nothing else to do with it.
"""
from __future__ import annotations

import logging
from pathlib import Path

from .base import DocumentError, DocumentHandler, Segment

log = logging.getLogger("docs.image")

MIN_SIDE = 40                # below this there is nothing legible to recognise


class ImageHandler(DocumentHandler):
    extensions = (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp")
    name = "image"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self.image = None
        self._boxes: list[dict] = []
        self._translations: list[str] = []

    # ------------------------------------------------------------------
    def load(self) -> None:
        try:
            from PIL import Image
        except ImportError as exc:                       # pragma: no cover
            raise DocumentError("Pillow is not installed") from exc
        try:
            self.image = Image.open(self.path)
            self.image.load()
        except Exception as exc:
            raise DocumentError(f"cannot open {self.path.name}: {exc}") from exc
        if self.image.width < MIN_SIDE or self.image.height < MIN_SIDE:
            raise DocumentError(f"{self.path.name} is too small to contain text")

    def close(self) -> None:
        if self.image is not None:
            try:
                self.image.close()
            except Exception:
                pass
            self.image = None

    # ------------------------------------------------------------------
    def extract(self) -> list[Segment]:
        from .ocr import ocr_image_boxes, tesseract_available

        if not tesseract_available(self.config):
            raise DocumentError(
                "Tesseract is required to translate an image but was not found "
                "(see docs/INSTALL.md)")

        languages = str(self.config.get("ocr.languages", "rus+eng"))
        try:
            boxes = ocr_image_boxes(self.image, languages)
        except Exception as exc:
            raise DocumentError(f"OCR failed on {self.path.name}: {exc}") from exc

        self._boxes = [b for b in boxes
                       if b["text"].strip() and any(ch.isalpha() for ch in b["text"])]
        self.segments = [
            Segment(key=f"b{i}", text=box["text"], kind="image", ref=i)
            for i, box in enumerate(self._boxes)
        ]
        if not self.segments:
            self.warn("no text was recognised in this image")
        log.info("%s: %d text boxes recognised", self.path.name, len(self.segments))
        return self.segments

    def apply(self, translations: list[str]) -> None:
        self._translations = list(translations)

    def save(self, out_path) -> Path:
        from .images import _draw

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        rendered = (_draw(self.image, self._boxes, self._translations)
                    if self._boxes and self._translations else self.image)

        fmt = (self.image.format or "PNG").upper()
        if out_path.suffix.lower() in (".jpg", ".jpeg"):
            fmt = "JPEG"
        try:
            target = rendered.convert("RGB") if fmt == "JPEG" else rendered
            target.save(out_path, format=fmt, quality=95) if fmt == "JPEG" \
                else target.save(out_path, format=fmt)
        except Exception as exc:
            raise DocumentError(f"cannot save {out_path.name}: {exc}") from exc
        return out_path
