"""PDF handler - translates a PDF in place, keeping its layout.

Approach
--------
Rebuilding a PDF from extracted text throws the document away: columns, table
rules, headers, page geometry, links.  Instead the original file is edited.
For every page the handler

1. rebuilds the visual lines and groups them into logical units - a paragraph,
   a table cell, a header - without ever crossing a column boundary,
2. translates each unit as one piece of text,
3. removes the original glyphs with a redaction that leaves vector art and
   images alone, and
4. re-draws the translation inside the same box, in a metric-compatible font,
   with the original alignment and first-line indent, shrinking only when the
   new wording is too long to fit.

Everything that is not text - table rules, images, page size, rotation - is
never touched, so it survives by construction.  Hyperlinks are re-attached to
the translated wording afterwards.

Pages whose text layer is damaged (mojibake, missing ToUnicode maps) or absent
are routed through OCR instead; see ``ocr.py``.
"""
from __future__ import annotations

import logging
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from ..engine.inline import Run, pack
from . import fonts
from .base import DocumentError, DocumentHandler, Segment

try:
    import pymupdf
except ImportError:
    pymupdf = None

log = logging.getLogger("docs.pdf")

HEADER_ZONE = 0.08          # fraction of page height treated as header/footer band
MIN_BAND = 50.0
MAX_BAND = 80.0
LIST_MARKER = re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]|[а-яa-z][.)]|[•▪∙·\-–—])\s+\S")
SENTENCE_END = (".", "!", "?", ";", ":")
SALUTATION = re.compile(
    r"^[\s]*(уважаем\w+|глубокоуважаем\w+|многоуважаем\w+|дорогой|дорогая|дорогие|здравствуйте|"
    r"добрый\s+(день|вечер|утро)|приветствую|dear\b|hello\b|good\s+(morning|afternoon|evening))",
    re.IGNORECASE,
)
SIGNOFF = re.compile(
    r"^[\s]*(с\s+уважением|с\s+наилучшими|искренне\s+ваш|sincerely|best\s+regards|regards|yours\s+truly)",
    re.IGNORECASE,
)



@dataclass
class PdfSpan:
    text: str
    size: float
    font: str
    flags: int
    color: int
    bbox: tuple[float, float, float, float]

    @property
    def family(self) -> str:
        return fonts.classify_family(self.font)

    @property
    def bold_italic(self) -> tuple[bool, bool]:
        return fonts.style_flags(self.font, self.flags)


@dataclass
class PdfLine:
    """One visual line segment - never spans a column boundary."""

    spans: list[PdfSpan]
    bbox: tuple[float, float, float, float]

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.spans)

    @property
    def size(self) -> float:
        weights: dict[float, int] = {}
        for span in self.spans:
            weights[round(span.size, 1)] = weights.get(round(span.size, 1), 0) + len(span.text)
        return max(weights, key=lambda k: weights[k]) if weights else 10.0


@dataclass
class PdfUnit:
    page_no: int
    lines: list[PdfLine]
    kind: str = "body"
    column: tuple[float, float] = (0.0, 0.0)
    links: list[dict] = field(default_factory=list)
    align: str | None = None
    align_bullet: tuple[float, float, float, float] | None = None
    bg_color: str | None = None

    @property
    def rect(self):
        return (
            min(l.bbox[0] for l in self.lines), min(l.bbox[1] for l in self.lines),
            max(l.bbox[2] for l in self.lines), max(l.bbox[3] for l in self.lines),
        )

    @property
    def dominant_size(self) -> float:
        weights: dict[float, int] = {}
        for line in self.lines:
            for span in line.spans:
                weights[round(span.size, 1)] = weights.get(round(span.size, 1), 0) + len(span.text)
        return max(weights, key=lambda k: weights[k]) if weights else 10.0

    @property
    def line_height(self) -> float:
        if len(self.lines) < 2:
            return self.dominant_size * 1.16
        gaps = [self.lines[i + 1].bbox[1] - self.lines[i].bbox[1]
                for i in range(len(self.lines) - 1)]
        gaps = [g for g in gaps if g > 1]
        return statistics.median(gaps) if gaps else self.dominant_size * 1.16

    @property
    def dominant_color(self) -> int:
        weights: dict[int, int] = {}
        for line in self.lines:
            for span in line.spans:
                weights[span.color] = weights.get(span.color, 0) + len(span.text)
        return max(weights, key=lambda k: weights[k]) if weights else 0


class PdfHandler(DocumentHandler):
    extensions = (".pdf",)
    name = "pdf"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self.doc = None
        self.units: list[PdfUnit] = []
        self._ocr_pages: set[int] = set()
        # kept for the PDF -> DOCX conversion: the table grid we detected
        self.page_columns: dict[int, list[float]] = {}
        self.page_rows: dict[int, list[float]] = {}

    # ------------------------------------------------------------------
    def load(self) -> None:
        try:
            import pymupdf
        except ImportError as exc:  # pragma: no cover
            raise DocumentError("PyMuPDF is not installed") from exc
        try:
            self.doc = pymupdf.open(str(self.path))
        except Exception as exc:
            raise DocumentError(f"cannot open {self.path.name}: {exc}") from exc
        if self.doc.needs_pass:
            raise DocumentError("the PDF is password protected")
        for page in self.doc:
            if page.rotation != 0:
                page.remove_rotation()
        if not fonts.available():
            self.warn("bundled fonts not found - translated PDF text may be unreadable")

    def close(self) -> None:
        if self.doc is not None:
            try:
                self.doc.close()
            except Exception:
                pass
            self.doc = None

    # ------------------------------------------------------------------
    def extract(self, src_lang: str | None = None) -> list[Segment]:
        from .ocr import needs_ocr, ocr_page_units

        src_lang = src_lang or getattr(self, "src_lang", None) or self.config.get("translation.source_lang")
        self.segments = []
        self.units = []
        force_ocr = bool(self.config.get("ocr.force", False))
        threshold = float(self.config.get("ocr.broken_layer_threshold", 0.02))

        for page in self.doc:
            if force_ocr or needs_ocr(page, threshold):
                self._ocr_pages.add(page.number)
                try:
                    page_units = ocr_page_units(page, self.config, src_lang=src_lang)
                    log.info("page %s: damaged text layer -> OCR produced %d units",
                             page.number + 1, len(page_units))
                except Exception as exc:
                    self.warn(f"OCR failed on page {page.number + 1}: {exc}")
                    page_units = self._page_units(page)
            else:
                page_units = self._page_units(page)
            self.units.extend(page_units)

        previous = ""
        for index, unit in enumerate(self.units):
            runs = _unit_runs(unit)
            inline = pack(runs)
            if not inline.text.strip():
                continue
            segment = Segment(
                key=f"u{index}", text=inline.text, kind=unit.kind, inline=inline,
                ref=unit, context=previous[-400:] if unit.kind == "body" else "",
            )
            self.segments.append(segment)
            if unit.kind == "body":
                previous = (previous + " " + inline.text)[-600:]

        log.info("%s: %d units on %d pages (%d OCR pages)",
                 self.path.name, len(self.segments), self.doc.page_count, len(self._ocr_pages))
        return self.segments

    # ------------------------------------------------------------------
    def _page_units(self, page) -> list[PdfUnit]:
        height = page.rect.height
        band = min(MAX_BAND, max(MIN_BAND, height * HEADER_ZONE))
        raw = page.get_text("dict")
        links = [l for l in page.get_links() if l.get("uri")]

        lines: list[PdfLine] = []
        for block in raw["blocks"]:
            if block["type"] != 0:
                continue
            for line in block["lines"]:
                spans = [
                    PdfSpan(text=s["text"], size=s["size"], font=s["font"],
                            flags=s["flags"], color=s.get("color", 0), bbox=tuple(s["bbox"]))
                    for s in line["spans"] if s["text"]
                ]
                if any(s.text.strip() for s in spans):
                    lines.append(PdfLine(spans, tuple(line["bbox"])))
        if not lines:
            return []

        rows = _group_rows(lines)
        starts = _column_starts(rows, page_rect=page.rect, band=band)
        self.page_columns[page.number] = starts
        segments = [seg for row in rows for seg in _split_row(row, starts)]

        edges = _bucket_edges(starts, page.rect)
        buckets: dict[int, list[PdfLine]] = {}
        for segment in segments:
            buckets.setdefault(_bucket_of(segment, edges), []).append(segment)

        for key, group in buckets.items():
            buckets[key] = _sort_reading_order(group)
        row_starts = _row_starts({(f"c{k}", k): v for k, v in buckets.items()})
        self.page_rows[page.number] = row_starts

        bullet_drawings = []
        highlight_drawings = []
        try:
            for d in page.get_drawings():
                r = d.get("rect")
                if not r:
                    continue
                w = r[2] - r[0]
                h = r[3] - r[1]
                if 1.5 <= w <= 6.5 and 1.5 <= h <= 6.5 and abs(w - h) < 1.5:
                    bullet_drawings.append(r)
                fill = d.get("fill")
                if fill and len(fill) >= 3 and d.get("color") is None:
                    if sum(fill[:3]) / 3.0 < 0.99 and not (fill[0] == 0.0 and fill[1] == 0.0 and fill[2] == 0.0):
                        if 4.0 <= h <= 35.0 and (w * h) < 0.20 * (page.rect.width * page.rect.height):
                            r_b = int(round(fill[0] * 255))
                            g_b = int(round(fill[1] * 255))
                            b_b = int(round(fill[2] * 255))
                            hex_fill = f"#{r_b:02x}{g_b:02x}{b_b:02x}"
                            highlight_drawings.append((pymupdf.Rect(r), hex_fill))
        except Exception:
            bullet_drawings = []
            highlight_drawings = []

        units: list[PdfUnit] = []
        for bucket, group in buckets.items():
            column = _column_extent(group, edges, bucket)
            for para in _group_paragraphs(group, column, row_starts, all_lines=lines, bullet_drawings=bullet_drawings):
                p_top = para[0].bbox[1]
                p_bottom = para[-1].bbox[3]
                if p_top > height - 42.0:
                    zone = "footer"
                elif p_bottom < 35.0:
                    zone = "header"
                else:
                    zone = "body"
                u = PdfUnit(page.number, para, zone, column)
                u.align, _ = _alignment(u)
                if bullet_drawings and para:
                    u.align_bullet = _find_bullet_drawing(para[0], bullet_drawings)
                if highlight_drawings and para:
                    for h_rect, hex_fill in highlight_drawings:
                        if any(
                            (min(h_rect.y1, l.bbox[3]) - max(h_rect.y0, l.bbox[1])) > 2.0
                            and (min(h_rect.x1, l.bbox[2]) - max(h_rect.x0, l.bbox[0])) > 5.0
                            for l in para
                        ):
                            u.bg_color = hex_fill
                            break
                units.append(u)

        units.sort(key=lambda u: (round(u.rect[1], 1), u.rect[0]))
        for unit in units:
            unit.links = [
                l for l in links
                if (min(l["from"].y1, unit.rect[3]) - max(l["from"].y0, unit.rect[1])) > 1.0
                and _overlaps(l["from"], unit.rect, tolerance=0.0)
            ]
        return units

    # ------------------------------------------------------------------
    def apply(self, translations: list[str]) -> None:
        if len(translations) != len(self.segments):
            raise DocumentError("translation count does not match segment count")
        for segment, translated in zip(self.segments, translations):
            clean_trans = translated
            if segment.inline and not segment.inline.has_markup:
                clean_trans = re.sub(r"</?[a-zA-Z\u0440-\u044f\u0410-\u042f]\d+\s*/?>", "", clean_trans)
            segment.meta["translated"] = clean_trans

    def save(self, out_path) -> Path:
        import pymupdf

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        by_page: dict[int, list[Segment]] = {}
        for segment in self.segments:
            by_page.setdefault(segment.ref.page_no, []).append(segment)

        try:
            archive, css = fonts.html_archive()
        except FileNotFoundError as exc:
            raise DocumentError(str(exc)) from exc
        min_scale = float(self.config.get("documents.pdf_min_font_scale", 0.40))
        if self._ocr_pages:
            min_scale = min(min_scale, 0.35)
        elif getattr(self, "tgt_lang", "") in ("ru", "rus", "russian"):
            min_scale = min(min_scale, 0.42)

        for page in self.doc:
            if page.rotation != 0:
                page.remove_rotation()
            segments = by_page.get(page.number, [])
            if not segments:
                continue

            # Strip vector text glyphs if this page contains outlined text
            if page.number in self._ocr_pages:
                try:
                    drawings = page.get_drawings()
                except Exception:
                    drawings = []
                if drawings:
                    strip_vector_glyphs(page)

                # Clean raster text areas on OCR pages using seamless inpainting
                try:
                    import cv2
                    import numpy as np

                    page_img_infos = page.get_images(full=True)
                    target_lines = [line for segment in segments for line in segment.ref.lines]

                    # 1. Inpaint embedded raster images that hold text (small images only)
                    for info in page_img_infos:
                        xref = info[0]
                        try:
                            img_bbox = page.get_image_bbox(info)
                        except Exception:
                            continue
                        if img_bbox.width < 10 or img_bbox.height < 10:
                            continue

                        # Skip full-page background scans: raw stream coordinates do not match page orientation
                        if img_bbox.width > 0.80 * page.rect.width and img_bbox.height > 0.80 * page.rect.height:
                            continue

                        lines_in_img = [
                            l for l in target_lines
                            if img_bbox.intersects(pymupdf.Rect(l.bbox))
                        ]
                        if not lines_in_img:
                            continue

                        try:
                            pix = pymupdf.Pixmap(self.doc, xref)
                            if pix.alpha or pix.colorspace.n != 3:
                                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                            img_bgr = cv2.imdecode(np.frombuffer(pix.tobytes("png"), np.uint8), cv2.IMREAD_COLOR)
                            if img_bgr is None:
                                continue
                            h_img, w_img = img_bgr.shape[:2]
                            mask = np.zeros((h_img, w_img), dtype=np.uint8)

                            pad_x = max(5, int(round(w_img / img_bbox.width * 2.5)))
                            pad_y = max(4, int(round(h_img / img_bbox.height * 2.0)))
                            for line in lines_in_img:
                                b = line.bbox
                                x0_px = max(0, int((b[0] - img_bbox.x0) / img_bbox.width * w_img) - pad_x)
                                y0_px = max(0, int((b[1] - img_bbox.y0) / img_bbox.height * h_img) - pad_y)
                                x1_px = min(w_img, int((b[2] - img_bbox.x0) / img_bbox.width * w_img) + pad_x)
                                y1_px = min(h_img, int((b[3] - img_bbox.y0) / img_bbox.height * h_img) + pad_y)
                                cv2.rectangle(mask, (x0_px, y0_px), (x1_px, y1_px), 255, -1)

                            clean_bgr = cv2.inpaint(img_bgr, mask, 3, cv2.INPAINT_TELEA)
                            ok, clean_buf = cv2.imencode(".png", clean_bgr)
                            if ok:
                                page.replace_image(xref, stream=clean_buf.tobytes())
                        except Exception as exc:
                            log.debug("image %s inpaint failed: %s", xref, exc)

                    # 2. For scanned / OCR pages, inpaint the upright page background cleanly
                    if (not drawings or page.number in self._ocr_pages) and target_lines:
                        pix = page.get_pixmap(dpi=150)
                        img_bgr = cv2.imdecode(np.frombuffer(pix.tobytes("png"), np.uint8), cv2.IMREAD_COLOR)
                        if img_bgr is not None:
                            h_img, w_img = img_bgr.shape[:2]
                            mask = np.zeros((h_img, w_img), dtype=np.uint8)
                            scale = 150.0 / 72.0
                            for line in target_lines:
                                b = line.bbox
                                bx0 = max(0, int(b[0] * scale) - 3)
                                by0 = max(0, int(b[1] * scale) - 2)
                                bx1 = min(w_img, int(b[2] * scale) + 3)
                                by1 = min(h_img, int(b[3] * scale) + 2)
                                cv2.rectangle(mask, (bx0, by0), (bx1, by1), 255, -1)
                            clean_bgr = cv2.inpaint(img_bgr, mask, 3, cv2.INPAINT_TELEA)
                            ok, clean_buf = cv2.imencode(".png", clean_bgr)
                            if ok:
                                clean_pix = pymupdf.Pixmap(clean_buf.tobytes())
                                page.insert_image(page.rect, pixmap=clean_pix, overlay=True)
                except Exception as exc:
                    log.debug("raster text inpaint skipped on page %s: %s", page.number, exc)

            if page.number not in self._ocr_pages or (page.get_text() and len(page.get_text().strip()) > 0):
                for segment in segments:
                    for line in segment.ref.lines:
                        rect = pymupdf.Rect(line.bbox)
                        rect.x0 -= 0.6; rect.y0 -= 0.6; rect.x1 += 0.6; rect.y1 += 0.6
                        page.add_redact_annot(rect)
                _apply_redactions(page)
                self._mask_text_highlights(page, segments)

            occupied = [pymupdf.Rect(s.ref.rect) for s in segments]
            cells = _cell_rects(page)
            button_rects = []
            try:
                for d in page.get_drawings():
                    r = d.get("rect")
                    if r and 17.0 <= r.width <= 26.0 and 17.0 <= r.height <= 26.0 and abs(r.width - r.height) < 3.0:
                        button_rects.append(r)
            except Exception:
                button_rects = []

            # Embedded illustration / photo rects (so text boxes do not expand over images)
            image_rects = []
            try:
                for info in page.get_images():
                    for r in page.get_image_rects(info[0]):
                        if 30.0 <= r.width <= 0.85 * page.rect.width and 20.0 <= r.height <= 0.60 * page.rect.height:
                            image_rects.append(r)
            except Exception:
                image_rects = []
            pending_links: list[tuple] = []

            placed_boxes: list[pymupdf.Rect] = []
            sorted_segments = sorted(segments, key=lambda s: (round(s.ref.rect[1], 1), s.ref.rect[0]))
            for index, segment in enumerate(sorted_segments):
                unit: PdfUnit = segment.ref
                translated = segment.meta.get("translated", segment.text)
                runs = self.unpack(segment, translated)
                future = [s.ref.rect for s in sorted_segments[index + 1:]]
                target = _target_rect(unit, occupied, index, page.rect, cells,
                                      buttons=button_rects, images=image_rects,
                                      placed_boxes=placed_boxes, future_boxes=future)
                align, indent = _alignment(unit)
                html = _unit_html(unit, runs, align, indent, is_ocr=(page.number in self._ocr_pages))

                try:
                    spare, _scale = page.insert_htmlbox(
                        target, html, css=css, archive=archive, scale_low=min_scale)
                    actual_y1 = target.y1 - spare if spare > 0 else target.y1
                    placed_boxes.append(pymupdf.Rect(target.x0, target.y0, target.x1, actual_y1))
                except Exception as exc:
                    self.warn(f"page {page.number + 1}: cannot draw a block ({exc})")
                    placed_boxes.append(target)
                    continue
                if spare < 0:
                    # Stage 5 Layout Verification: Auto-fit clipped text to prevent table/box overflow
                    try:
                        page.add_redact_annot(target)
                        _apply_redactions(page)
                        scale_low_retry = max(0.18, min_scale * 0.60)
                        spare_retry, _scale_retry = page.insert_htmlbox(
                            target, html, css=css, archive=archive, scale_low=scale_low_retry)
                        if spare_retry >= 0:
                            actual_y1 = target.y1 - spare_retry
                            placed_boxes[-1] = pymupdf.Rect(target.x0, target.y0, target.x1, actual_y1)
                        else:
                            self.warn(
                                f"page {page.number + 1}: a block did not fit its box even at "
                                f"{int(scale_low_retry * 100)}% and was clipped")
                    except Exception as exc:
                        log.debug("auto-fit retry skipped on page %s: %s", page.number, exc)
                if unit.links:
                    pending_links.append((target, runs, unit.links))

            self._reattach_links(page, pending_links)

        try:
            # insert_htmlbox embeds a fresh copy of the font for every call,
            # which turned a 235 KB notice into a 27 MB file.  Subsetting
            # merges those copies and keeps only the glyphs actually used.
            try:
                self.doc.subset_fonts(verbose=False)
            except Exception as exc:                # optional: never fail a save
                log.debug("font subsetting skipped: %s", exc)
            self.doc.save(str(out_path), garbage=4, deflate=True,
                          clean=True, use_objstms=1)
        except Exception as exc:
            raise DocumentError(f"cannot save {out_path.name}: {exc}") from exc
        return out_path

    # ------------------------------------------------------------------
    def _sample_page_bg(self, page, target) -> tuple[float, float, float]:
        """Sample background color around target rect to cleanly mask old scanned text."""
        import pymupdf
        from PIL import Image, ImageStat

        try:
            pad = 3.0
            sample_rect = pymupdf.Rect(
                max(page.rect.x0, target.x0 - pad),
                max(page.rect.y0, target.y0 - pad),
                min(page.rect.x1, target.x1 + pad),
                min(page.rect.y1, target.y1 + pad),
            )
            pix = page.get_pixmap(clip=sample_rect, dpi=72)
            if pix.width > 0 and pix.height > 0:
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                stat = ImageStat.Stat(img)
                median = tuple(v / 255.0 for v in stat.median[:3])
                if len(median) >= 3:
                    return median[:3]
        except Exception:
            pass
        return (1.0, 1.0, 1.0)

    def _render_ocr_background(self, page) -> None:
        """Keep the artwork of an OCR'd page by re-laying it as an image."""
        if not page.get_drawings() and page.get_images():
            return
        dpi = int(self.config.get("ocr.dpi", 300))
        pixmap = page.get_pixmap(dpi=min(dpi, 200))
        page.insert_image(page.rect, pixmap=pixmap, overlay=False)

    def _mask_text_highlights(self, page, segments: list[Segment]) -> None:
        """Mask vector graphics rectangles that served as background highlights for original text.

        Original documents (e.g. from legal databases like Garant/Consultant) often place line-by-line
        shading strips behind text. When text is translated, word counts and line breaks change.
        Leaving the original vector strips intact results in empty gray bars extending past the translated
        text or dangling on lines where no translated text exists.
        """
        import pymupdf

        drawings = page.get_drawings()
        if not drawings:
            return
        corner = pymupdf.Rect(page.rect.x0 + 5, page.rect.y0 + 5, page.rect.x0 + 35, page.rect.y0 + 35)
        page_bg = self._sample_page_bg(page, corner)

        for drawing in drawings:
            items = drawing.get("items") or []
            fill = drawing.get("fill")
            color = drawing.get("color")
            is_re = any(it[0] == "re" for it in items)
            r = pymupdf.Rect(drawing["rect"])
            if is_re and color is None and fill and sum(fill[:3]) / 3.0 > 0.70 and 4.0 <= r.height <= 35.0 and r.width >= 60.0 and r.width > r.height * 2.5:
                if any(_overlaps(r, line.bbox) for seg in segments for line in seg.ref.lines):
                    page.draw_rect(r, color=None, fill=page_bg)

    def _reattach_links(self, page, pending: list[tuple]) -> None:
        import pymupdf

        for target, runs, links in pending:
            for run in runs:
                uri = run.style[5] if isinstance(run.style, tuple) and len(run.style) > 5 else None
                needle = run.text.strip()
                if not uri or run.atomic or not needle:
                    continue
                budget = max(2, 3 * sum(1 for l in links if l["uri"] == uri))
                try:
                    quads = page.search_for(needle, clip=target, quads=True)
                except Exception:
                    quads = []
                if not quads and len(needle) > 40:
                    quads = page.search_for(needle[:40], clip=target, quads=True)
                for quad in quads[:budget]:
                    page.insert_link({"kind": pymupdf.LINK_URI, "from": quad.rect, "uri": uri})


# ----------------------------------------------------------------------
# line / column reconstruction
# ----------------------------------------------------------------------
def _group_rows(lines: list[PdfLine]) -> list[list[PdfLine]]:
    """Cluster lines that sit on the same baseline into rows."""
    ordered = sorted(lines, key=lambda l: (round(l.bbox[1], 1), l.bbox[0]))
    rows: list[list[PdfLine]] = []
    for line in ordered:
        placed = False
        for row in reversed(rows[-3:] if len(rows) > 3 else rows):
            reference = row[0]
            tolerance = max(2.0, min(reference.size, line.size) * 0.45)
            if abs(line.bbox[1] - reference.bbox[1]) <= tolerance:
                row.append(line)
                placed = True
                break
        if not placed:
            rows.append([line])
    for row in rows:
        row.sort(key=lambda l: l.bbox[0])
    return rows


def _sort_reading_order(lines: list[PdfLine]) -> list[PdfLine]:
    """Sort lines in visual reading order, keeping side-by-side columns/blocks intact."""
    if len(lines) <= 1:
        return lines

    leadings = [lines[i + 1].bbox[1] - lines[i].bbox[1] for i in range(len(lines) - 1)]
    leadings = [g for g in leadings if 1 < g < 60]
    max_gap = (statistics.median(leadings) if leadings else 14.0) * 1.5

    ordered = sorted(lines, key=lambda l: (round(l.bbox[1], 1), l.bbox[0]))

    blocks: list[dict] = []
    for line in ordered:
        best_block = None
        best_gap = float("inf")
        for b in blocks:
            b_last = b["lines"][-1]
            gap_y = line.bbox[1] - b_last.bbox[3]
            if -2.0 <= gap_y <= max_gap:
                h_ov = _h_overlap(b_last.bbox[0], b_last.bbox[2], line.bbox[0], line.bbox[2])
                if h_ov >= 0.35:
                    if gap_y < best_gap:
                        best_gap = gap_y
                        best_block = b
        if best_block is not None:
            best_block["lines"].append(line)
            bx0, by0, bx1, by1 = best_block["bbox"]
            best_block["bbox"] = (min(bx0, line.bbox[0]), min(by0, line.bbox[1]),
                                  max(bx1, line.bbox[2]), max(by1, line.bbox[3]))
        else:
            blocks.append({"bbox": line.bbox, "lines": [line]})

    blocks.sort(key=lambda b: (round(b["bbox"][1], 1), b["bbox"][0]))
    return [line for b in blocks for line in b["lines"]]



def _column_starts(rows: list[list[PdfLine]], min_rows: int = 3,
                   page_rect=None, band: float = 0.0) -> list[float]:
    """Left edges of real table columns.

    A column start is an x position where text begins while other text already
    sits to its left on the same row, repeated across several rows.  Gap width
    alone cannot be used: a justified line's word gaps are as wide as the gaps
    between narrow table columns, whereas a repeated left edge is unambiguous.
    """
    height = page_rect.height if page_rect is not None else 0.0
    candidates: list[float] = []
    for row in rows:
        if band > 0 and height > 0:
            if row[0].bbox[1] < band or row[0].bbox[3] > height - band:
                continue
        for line in row[1:]:                     # never the first piece of a row
            candidates.append(line.bbox[0])
    if not candidates:
        return []

    candidates.sort()
    clusters: list[list[float]] = [[candidates[0]]]
    for value in candidates[1:]:
        if value - clusters[-1][0] <= 1.0:
            clusters[-1].append(value)
        else:
            clusters.append([value])

    valid_starts: list[float] = []
    for cluster in clusters:
        if len(cluster) >= min_rows:
            med = statistics.median(cluster)
            # Check if this candidate is crossed by continuous full-width prose.
            crossing = 0
            body_count = 0
            for r in rows:
                if band > 0 and height > 0 and (r[0].bbox[1] < band or r[0].bbox[3] > height - band):
                    continue
                body_count += 1
                if r[0].bbox[0] < med - 40 and r[-1].bbox[2] > med + 40:
                    has_col = any(abs(l.bbox[0] - med) <= 3.0 for l in r[1:])
                    if not has_col:
                        crossing += 1
            if body_count > 0 and (crossing / body_count) > 0.25:
                continue
            valid_starts.append(med)
    return valid_starts


def _split_row(row: list[PdfLine], starts: list[float]) -> list[PdfLine]:
    """Merge a row's pieces into segments, never merging across a column start."""
    if not row:
        return []
    segments: list[PdfLine] = []
    current = [row[0]]
    for previous, line in zip(row, row[1:]):
        gap = line.bbox[0] - previous.bbox[2]
        size = max(previous.size, line.size)
        at_column = any(abs(line.bbox[0] - s) <= 2.5 for s in starts)
        if at_column or gap > max(1.6 * size, 14.0):
            segments.append(_join(current))
            current = [line]
        else:
            current.append(line)
    segments.append(_join(current))
    return segments


def _join(pieces: list[PdfLine]) -> PdfLine:
    if len(pieces) == 1:
        return pieces[0]
    spans: list[PdfSpan] = []
    for index, piece in enumerate(pieces):
        if index and spans and not spans[-1].text.endswith(" ") \
                and not piece.spans[0].text.startswith(" "):
            spans[-1] = PdfSpan(spans[-1].text + " ", spans[-1].size, spans[-1].font,
                                spans[-1].flags, spans[-1].color, spans[-1].bbox)
        spans.extend(piece.spans)
    bbox = (min(p.bbox[0] for p in pieces), min(p.bbox[1] for p in pieces),
            max(p.bbox[2] for p in pieces), max(p.bbox[3] for p in pieces))
    return PdfLine(spans, bbox)


def _bucket_edges(starts: list[float], page_rect) -> list[tuple[float, float]]:
    """Column bands running from one column start to the next."""
    if not starts:
        return [(page_rect.x0, page_rect.x1)]
    edges: list[tuple[float, float]] = []
    previous = page_rect.x0
    for start in starts:
        edges.append((previous, start - 1.0))
        previous = start - 1.0
    edges.append((previous, page_rect.x1))
    return edges


def _bucket_of(line: PdfLine, edges: list[tuple[float, float]]) -> int:
    """Index of the band that fully contains the line; -1 when it spans bands."""
    x0, x1 = line.bbox[0], line.bbox[2]
    for index, (left, right) in enumerate(edges):
        if x0 >= left - 1 and x1 <= right + 1:
            return index
    return -1


def _column_extent(group: list[PdfLine], edges: list[tuple[float, float]],
                   bucket: int) -> tuple[float, float]:
    """Left/right edge of a column, ignoring the odd over-hanging line."""
    lefts = sorted(l.bbox[0] for l in group)
    rights = sorted(l.bbox[2] for l in group)
    left = lefts[max(0, int(len(lefts) * 0.1) - 1)] if len(lefts) > 4 else lefts[0]
    right = rights[min(len(rights) - 1, int(len(rights) * 0.9))] if len(rights) > 4 else rights[-1]
    if 0 <= bucket < len(edges):
        band_left, band_right = edges[bucket]
        left = max(left, band_left)
        right = min(right, band_right)
    return (left, max(right, left + 1))


def _row_starts(buckets: dict[tuple[str, int], list[PdfLine]]) -> list[float]:
    """Y positions where a new table row begins.

    In a table every cell of a row starts on the same baseline, and at least
    one column has a vertical gap before it (cells of the previous row are of
    different heights).  Requiring both conditions distinguishes a real row
    boundary from two columns whose interior lines merely happen to line up.
    """
    if len(buckets) < 2:
        return set()

    present: dict[float, set] = {}
    gapped: dict[float, bool] = {}
    for key, lines in buckets.items():
        if not lines:
            continue
        sizes = [l.size for l in lines]
        leading = (statistics.median(sizes) if sizes else 10.0) * 1.16
        for index, line in enumerate(lines):
            row = next((y for y in present if abs(y - line.bbox[1]) <= 2.0), line.bbox[1])
            present.setdefault(row, set()).add(key)
            gap = index == 0 or (line.bbox[1] - lines[index - 1].bbox[3]) > leading * 0.35
            gapped[row] = gapped.get(row, False) or gap
    return sorted(y for y, owners in present.items() if len(owners) >= 2 and gapped.get(y))


def _find_bullet_drawing(line: PdfLine, bullet_drawings: list):
    bbox = line.bbox
    for b in bullet_drawings:
        if (0 < bbox[0] - b[2] < 22.0) and (abs((bbox[1] + bbox[3]) / 2.0 - (b[1] + b[3]) / 2.0) < 6.5):
            return b
    return None


def _has_bullet_drawing(line: PdfLine, bullet_drawings: list) -> bool:
    return _find_bullet_drawing(line, bullet_drawings) is not None


def _group_paragraphs(lines: list[PdfLine], column: tuple[float, float],
                      row_starts: list[float] | None = None,
                      all_lines: list[PdfLine] | None = None,
                      bullet_drawings: list | None = None) -> list[list[PdfLine]]:
    """Chain consecutive lines into paragraphs.

    Under-merging only costs translation context; over-merging moves text into
    the wrong box, so every ambiguous case breaks the paragraph.
    """
    if not lines:
        return []
    leadings = [lines[i + 1].bbox[1] - lines[i].bbox[1] for i in range(len(lines) - 1)]
    leadings = [g for g in leadings if 1 < g < 60]
    leading = statistics.median(leadings) if leadings else lines[0].size * 1.16
    right_edge = column[1]

    paragraphs: list[list[PdfLine]] = [[lines[0]]]
    col_center = (column[0] + column[1]) / 2.0
    col_w = max(1.0, column[1] - column[0])
    center_tol = max(25.0, col_w * 0.12)

    for previous, line in zip(lines, lines[1:]):
        gap = line.bbox[1] - previous.bbox[3]
        text = previous.text.rstrip()
        ends_short = previous.bbox[2] < right_edge - max(6.0, previous.size * 0.45)
        h_ov = _h_overlap(previous.bbox[0], previous.bbox[2], line.bbox[0], line.bbox[2])
        # Two lines are in the "same row" only if horizontally separated in different columns/bands
        same_row = (
            line.bbox[1] < previous.bbox[3] - 2.0
            and h_ov < 0.2
            and (line.bbox[0] > previous.bbox[2] + 4.0 or previous.bbox[0] > line.bbox[2] + 4.0)
        )
        is_salutation = bool(SALUTATION.match(previous.text)) or bool(SALUTATION.match(line.text))
        is_signoff = bool(SIGNOFF.match(previous.text)) or bool(SIGNOFF.match(line.text))

        prev_center = (previous.bbox[0] + previous.bbox[2]) / 2.0
        line_center = (line.bbox[0] + line.bbox[2]) / 2.0
        is_both_centered = (
            abs(prev_center - line_center) <= 25.0
            and abs(prev_center - col_center) <= center_tol
            and abs(line_center - col_center) <= center_tol
        )

        # Real paragraph indent requires the line to actually shift right relative to previous/column
        indent_shift = (
            (line.bbox[0] - previous.bbox[0] >= 12.0)
            or (previous.bbox[0] - column[0] < 10.0 and line.bbox[0] - column[0] >= 12.0)
        )
        is_indent = (
            not is_both_centered
            and indent_shift
            and (text.endswith(SENTENCE_END) or ends_short)
        )

        # Intervening lines check: if any other line on the page sits vertically
        # between previous and line, they cannot belong to the same paragraph.
        has_intervening = False
        if all_lines:
            p_bottom = previous.bbox[3]
            l_top = line.bbox[1]
            if l_top > p_bottom:
                for other in all_lines:
                    if other is previous or other is line:
                        continue
                    mid_y = (other.bbox[1] + other.bbox[3]) / 2.0
                    if p_bottom - 1.0 < mid_y < l_top + 1.0:
                        has_intervening = True
                        break

        bad_h_ov = (h_ov < 0.4) and not is_both_centered

        # Weight transition: distinct bold heading followed by regular body text or vice versa
        prev_all_bold = bool(previous.spans and all(s.bold_italic[0] for s in previous.spans))
        line_all_bold = bool(line.spans and all(s.bold_italic[0] for s in line.spans))
        weight_transition = (prev_all_bold != line_all_bold) and (ends_short or gap > 0)

        # Bullet drawing and indent shift detection
        has_bullet = _has_bullet_drawing(line, bullet_drawings) if bullet_drawings else False
        prev_has_bullet = _has_bullet_drawing(previous, bullet_drawings) if bullet_drawings else False
        is_first_line_indent_cont = (
            previous.bbox[0] > column[0] + 8.0
            and abs(line.bbox[0] - column[0]) < 8.0
            and not (ends_short or text.endswith(SENTENCE_END))
        )
        x_shift = (abs(line.bbox[0] - previous.bbox[0]) >= 6.0) and not is_first_line_indent_cont and (ends_short or text.endswith(SENTENCE_END))

        new_paragraph = (
            same_row
            or has_bullet
            or prev_has_bullet
            or x_shift
            or weight_transition
            or has_intervening
            or bool(row_starts and any(abs(line.bbox[1] - y) <= 2.0 for y in row_starts))
            or bad_h_ov
            or gap > leading * 0.55
            or abs(line.size - previous.size) > 0.6
            or bool(LIST_MARKER.match(line.text))
            or (ends_short and text.endswith(SENTENCE_END) and not is_both_centered)
            or is_salutation
            or is_signoff
            or is_indent
        )

        if new_paragraph:
            paragraphs.append([line])
        else:
            paragraphs[-1].append(line)
    return paragraphs


# ----------------------------------------------------------------------
# geometry
# ----------------------------------------------------------------------
def _overlaps(a, b, tolerance: float = 1.0) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return not (ax1 < bx0 - tolerance or ax0 > bx1 + tolerance
                or ay1 < by0 - tolerance or ay0 > by1 + tolerance)


def _h_overlap(a0, a1, b0, b1) -> float:
    left, right = max(a0, b0), min(a1, b1)
    if right <= left:
        return 0.0
    return (right - left) / max(1e-6, min(a1 - a0, b1 - b0))


def _cell_rects(page) -> list:
    """Stroked rectangles on the page - i.e. the table grid.

    A translated cell may be taller than the Russian original, and without
    this the box is free to grow straight through the rule below it: the
    reason "при наличии" came back as "in the presence of" with the second
    line sitting on top of the border.
    """
    import pymupdf

    cells = []
    for drawing in page.get_drawings():
        items = drawing.get("items") or []
        if len(items) != 1 or items[0][0] != "re":
            continue
        rect = pymupdf.Rect(drawing["rect"])
        if rect.width > 4 and rect.height > 4:
            cells.append(rect)
    return cells


def _containing_cell(rect, cells: list, tolerance: float = 6.0):
    """The smallest grid cell holding this block, if any."""
    holding = [
        c for c in cells
        if c.x0 <= rect.x0 + tolerance
        and c.x1 >= rect.x1 - tolerance
        and c.y0 <= rect.y0 + tolerance
        and c.y1 >= rect.y1 - tolerance
    ]
    return min(holding, key=lambda c: c.width * c.height) if holding else None


def _target_rect(unit: PdfUnit, occupied: list, index: int, page_rect,
                 cells: list | None = None, buttons: list | None = None,
                 images: list | None = None,
                 placed_boxes: list | None = None,
                 future_boxes: list | None = None):
    """Box the translation is drawn into, strictly avoiding overlaps with neighbors."""
    import pymupdf

    rect = pymupdf.Rect(unit.rect)
    col_w = unit.column[1] - unit.column[0] if (unit.column and unit.column[1] > unit.column[0]) else 0.0

    limit_right = page_rect.x1 - 4
    limit_left = page_rect.x0 + 4
    limit_top = page_rect.y0 + 4
    limit_down = page_rect.y1 - 4

    # 1. Respect already-placed boxes above (never encroach upwards onto previous text)
    for p_box in (placed_boxes or []):
        h_ov = _h_overlap(rect.x0, rect.x1, p_box.x0, p_box.x1)
        h_overlap_col = _h_overlap(unit.column[0], unit.column[1], p_box.x0, p_box.x1) > 0.1 if col_w > 0 else False
        if (h_ov > 0.15 or h_overlap_col) and (p_box.y0 <= rect.y0 + 2.0 or p_box.y1 <= rect.y1):
            limit_top = max(limit_top, p_box.y1 + 1.5)

    # 2. Respect upcoming blocks below (never encroach downwards onto subsequent text)
    candidate_others = future_boxes if future_boxes is not None else [r for i, r in enumerate(occupied) if i != index]
    for other in candidate_others:
        o_rect = pymupdf.Rect(other) if not isinstance(other, pymupdf.Rect) else other
        h_ov = _h_overlap(rect.x0, rect.x1, o_rect.x0, o_rect.x1)
        h_overlap_col = _h_overlap(unit.column[0], unit.column[1], o_rect.x0, o_rect.x1) > 0.1 if col_w > 0 else False
        
        # If other is located below this rect in reading order / vertical position:
        if (h_ov > 0.15 or h_overlap_col) and o_rect.y0 >= rect.y1 - 1.0:
            limit_down = min(limit_down, o_rect.y0 - 1.0)

        # Left/right neighbors on same vertical band
        if not (o_rect.y1 <= rect.y0 + 1 or o_rect.y0 >= rect.y1 - 1):
            if o_rect.x0 >= rect.x1:
                limit_right = min(limit_right, o_rect.x0 - 3)
            elif o_rect.x1 <= rect.x0:
                limit_left = max(limit_left, o_rect.x1 + 3)

    # 3. Protect embedded illustration / photo figures from being overlapped
    for img in (images or []):
        h_ov = _h_overlap(rect.x0, rect.x1, img.x0, img.x1)
        if (h_ov > 0.15) and img.y0 >= rect.y1:
            limit_down = min(limit_down, img.y0 - 1.5)
        elif not (img.y1 <= rect.y0 + 1 or img.y0 >= rect.y1 - 1):
            if img.x0 >= rect.x1:
                limit_right = min(limit_right, img.x0 - 3)
            elif img.x1 <= rect.x0:
                limit_left = max(limit_left, img.x1 + 3)
            elif img.x0 > rect.x0 and img.width > 80.0:
                limit_right = min(limit_right, max(rect.x1 + 15.0, img.x0 - 3))

    # For blocks located in the left column: never allow limit_right to expand across full page into right-side artwork
    if rect.x1 <= page_rect.width * 0.65 and (col_w == 0 or col_w < page_rect.width * 0.55):
        limit_right = min(limit_right, max(rect.x1 + 35.0, unit.column[1] if col_w > 0 else rect.x1 + 35.0))

    # Bullet alignment
    if getattr(unit, "align_bullet", None):
        bx0, by0, bx1, by1 = unit.align_bullet
        rect.x0 = bx1 + 10.0
        rect.y0 = by0 - 2.0
        rect.x1 = max(rect.x1, min(limit_right, rect.x0 + max(220.0, col_w)))

    # Protect buttons
    for b in (buttons or []):
        if (abs((b.y0 + b.y1) / 2.0 - (rect.y0 + rect.y1) / 2.0) < max(12.0, unit.line_height) or (b.y0 - 5.0 <= rect.y0 <= b.y1 + 5.0)):
            if b.x0 - 5.0 <= rect.x0 < b.x1 + 14.0:
                rect.x0 = b.x1 + 8.0

    if col_w > 0:
        limit_left = max(limit_left, unit.column[0] - 2)
        limit_right = min(limit_right, unit.column[1] + 2)

    full_width = col_w > 0 and (rect.x1 - rect.x0) > col_w * 0.75
    if full_width:
        rect.x0 = min(rect.x0, max(unit.column[0], limit_left))
        rect.x1 = max(rect.x1, min(unit.column[1], limit_right))
    else:
        align, _ = _alignment(unit)
        if align == "left":
            rect.x0 = min(rect.x0, max(limit_left, rect.x0 - 2))
            rect.x1 = max(rect.x1, min(unit.column[1] if col_w > 0 else limit_right, limit_right))
        elif align == "right":
            rect.x0 = min(rect.x0, max(unit.column[0] if col_w > 0 else limit_left, limit_left))
            rect.x1 = max(rect.x1, min(limit_right, rect.x1 + 3))
        else:
            rect.x1 = max(rect.x1, min(limit_right, rect.x1 + 3))
            rect.x0 = min(rect.x0, max(limit_left, rect.x0 - 2))

    # Adjust y0 without breaching limit_top
    rect.y0 = max(limit_top, rect.y0 - unit.dominant_size * 0.15)

    # Strictly clamp y1 within limit_down
    min_h = max(unit.dominant_size, (unit.rect[3] - unit.rect[1]))
    if limit_down > rect.y0 + min_h:
        rect.y1 = min(limit_down, max(rect.y0 + min_h, rect.y1 + unit.line_height * 1.5))
    else:
        rect.y1 = max(rect.y0 + 4.0, limit_down)

    cell = _containing_cell(pymupdf.Rect(unit.rect), cells or [])
    if cell is not None:
        rect.x0 = max(rect.x0, cell.x0 + 0.5)
        rect.x1 = min(rect.x1, cell.x1 - 0.5)
        rect.y0 = max(rect.y0, cell.y0 + 0.5)
        rect.y1 = min(rect.y1, cell.y1 - 0.5)
    return rect


def _alignment(unit: PdfUnit) -> tuple[str, float]:
    """(css text-align, first-line indent in points)."""
    if getattr(unit, "align_bullet", None):
        return "left", 0.0
    if unit.align:
        return unit.align, 0.0

    left_edge, right_edge = unit.column
    if right_edge <= left_edge:
        left_edge, right_edge = unit.rect[0], unit.rect[2]

    n = len(unit.lines)
    col_w = right_edge - left_edge
    if col_w > 50:
        diffs = [abs((l.bbox[0] - left_edge) - (right_edge - l.bbox[2])) for l in unit.lines]
        lefts_col = [l.bbox[0] - left_edge for l in unit.lines]
        if all(d < 25.0 for d in diffs) and (n == 1 and lefts_col[0] > 20.0 or n >= 2 and any(l > 10.0 for l in lefts_col)):
            return "center", 0.0

    if n == 1:
        line_w = unit.lines[0].bbox[2] - unit.lines[0].bbox[0]
        if col_w > 120 and line_w < col_w - 50:
            m_l = unit.lines[0].bbox[0] - left_edge
            m_r = right_edge - unit.lines[0].bbox[2]
            if m_l > 30 and m_r > 30 and abs(m_l - m_r) < 60:
                return "center", 0.0

    # a unit indented inside its band (a table cell next to a row number, say)
    # owns its own left edge - otherwise it looks centred when it is not
    left_edge = max(left_edge, min(l.bbox[0] for l in unit.lines))

    lefts = [l.bbox[0] - left_edge for l in unit.lines]
    rights = [right_edge - l.bbox[2] for l in unit.lines]
    indent = 0.0
    if n >= 2 and lefts[0] - min(lefts[1:]) > 5:
        indent = lefts[0] - min(lefts[1:])


    balance = sum(abs(l - r) for l, r in zip(lefts, rights)) / n
    # centred text balances on every line; justified text only runs short on
    # its last one - so a convincing balance is checked first
    if balance < 6 and sum(lefts) / n > 6:
        return "center", 0.0

    wide_enough = (right_edge - left_edge) > 120
    if wide_enough and n >= 2 and all(v < 3.5 for v in lefts[1:]) \
            and all(v < 7.0 for v in rights[:-1]):
        return "justify", indent
    if balance < 10 and sum(lefts) / n > 4:
        return "center", 0.0
    if sum(rights) / n < 8 and sum(lefts) / n > 15:
        return "right", 0.0
    return "left", indent


# ----------------------------------------------------------------------
# text <-> runs
# ----------------------------------------------------------------------
def _color_dist(c1: int, c2: int) -> int:
    r1, g1, b1 = (c1 >> 16) & 0xFF, (c1 >> 8) & 0xFF, c1 & 0xFF
    r2, g2, b2 = (c2 >> 16) & 0xFF, (c2 >> 8) & 0xFF, c2 & 0xFF
    return max(abs(r1 - r2), abs(g1 - g2), abs(b1 - b2))


def _span_style(span: PdfSpan, unit: PdfUnit, base_size: float) -> tuple:
    bold, italic = span.bold_italic
    uri = None
    if span.text.strip():
        for link in unit.links:
            l_from = link["from"]
            x_ov = min(l_from.x1, span.bbox[2]) - max(l_from.x0, span.bbox[0])
            y_ov = min(l_from.y1, span.bbox[3]) - max(l_from.y0, span.bbox[1])
            span_w = max(1e-3, span.bbox[2] - span.bbox[0])
            span_h = max(1e-3, span.bbox[3] - span.bbox[1])
            if x_ov / span_w >= 0.35 and y_ov / span_h >= 0.5:
                uri = link["uri"]
                break
    # Suppress OCR font-size jitter (< 4.0 pt) so normal text lines don't get wrapped in <t1> tags
    size = base_size if abs(span.size - base_size) < 4.0 else round(span.size, 1)
    dom_c = unit.dominant_color
    color = dom_c if _color_dist(span.color, dom_c) < 35 else span.color
    is_sup = span.size < base_size * 0.70 and len(span.text.strip()) <= 3 and any(ch.isalnum() for ch in span.text)
    return (span.family, bold, italic, size, color, uri, is_sup)


def _unit_runs(unit: PdfUnit) -> list[Run]:
    """Flatten a unit's lines into runs, joining wrapped lines with a space."""
    base = unit.dominant_size
    runs: list[Run] = []
    for index, line in enumerate(unit.lines):
        if index and runs:
            previous = runs[-1]
            if previous.text.rstrip().endswith("-"):
                previous.text = previous.text.rstrip()[:-1]      # de-hyphenate
            elif not previous.text.endswith(" "):
                previous.text += " "
        for span in line.spans:
            if span.text:
                runs.append(Run(span.text, _span_style(span, unit, base), payload=span))
    return runs


def _unit_html(unit: PdfUnit, runs: list[Run], align: str, indent: float, is_ocr: bool = False) -> str:
    base_size = unit.dominant_size
    default = _majority_style(runs, base_size)
    family, bold, italic, size, color = default[:5]

    line_height = min(2.2, max(0.95, unit.line_height / max(size, 1.0)))
    style = (
        f"font-family:{fonts.css_family(family, bold, italic)};"
        f"font-size:{size:.1f}px;color:#{color & 0xFFFFFF:06x};"
        f"text-align:{align};line-height:{line_height:.2f};margin:0;padding:0;"
    )
    if getattr(unit, "bg_color", None):
        style += f"background-color:{unit.bg_color};border-radius:2px;"
    if indent > 1:
        style += f"text-indent:{indent:.1f}px;"

    body: list[str] = []
    for run in runs:
        text = fonts.escape_html(run.text)
        if not text:
            continue
        rs = run.style if isinstance(run.style, tuple) and len(run.style) == 7 else default
        r_family, r_bold, r_italic, r_size, r_color, r_uri, r_sup = rs
        if rs[:5] == default[:5] and not r_uri and not r_sup:
            body.append(text)
            continue
        css = [f"font-family:{fonts.css_family(r_family, r_bold, r_italic)}"]
        if is_ocr and abs(r_size - size) < 4.5:
            pass  # suppress font-size variation across OCR lines within the same unit
        elif abs(r_size - size) > 0.15:
            css.append(f"font-size:{r_size:.1f}px")
        if r_uri:
            css.append("color:#0563c1")
        elif (r_color & 0xFFFFFF) != (color & 0xFFFFFF):
            if not is_ocr or _color_dist(r_color, color) >= 35:
                css.append(f"color:#{r_color & 0xFFFFFF:06x}")
        fragment = f'<span style="{";".join(css)}">{text}</span>'
        body.append(f"<sup>{fragment}</sup>" if (r_sup and len(text.strip()) <= 3) else fragment)

    return f'<div style="{style}">{"".join(body)}</div>'


def _majority_style(runs: list[Run], base_size: float) -> tuple:
    weights: dict[tuple, int] = {}
    for run in runs:
        if isinstance(run.style, tuple) and len(run.style) == 7 and not run.style[6]:
            weights[run.style] = weights.get(run.style, 0) + len(run.text.strip())
    if not weights:
        return ("serif", False, False, base_size, 0, None, False)
    best = max(weights, key=lambda k: weights[k])
    return (best[0], best[1], best[2], best[3], best[4], None, False)


def _apply_redactions(page) -> None:
    """Remove the original glyphs while leaving images and vector art alone."""
    import pymupdf

    kwargs = {}
    for name, constant in (("images", "PDF_REDACT_IMAGE_NONE"),
                           ("graphics", "PDF_REDACT_LINE_ART_NONE"),
                           ("text", "PDF_REDACT_TEXT_REMOVE")):
        value = getattr(pymupdf, constant, None)
        if value is not None:
            kwargs[name] = value
    try:
        page.apply_redactions(**kwargs)
    except TypeError:                       # older PyMuPDF signature
        page.apply_redactions()


_OP_ARGS = {
    'q': 0, 'Q': 0, 'h': 0, 'W': 0, 'W*': 0, 'n': 0,
    'f': 0, 'F': 0, 'f*': 0, 'b': 0, 'B': 0, 'b*': 0, 'B*': 0, 's': 0, 'S': 0,
    'm': 2, 'l': 2, 'c': 6, 'v': 4, 'y': 4, 're': 4,
    'cm': 6, 'Do': 1, 'sh': 1, 'gs': 1, 'cs': 1, 'CS': 1,
    'w': 1, 'J': 1, 'j': 1, 'M': 1, 'd': 2, 'ri': 1, 'i': 1,
}
_PATH_PAINTERS = {'f', 'F', 'f*', 'b', 'B', 'b*', 'B*', 's', 'S', 'n'}
_PATH_OPS = {'m', 'l', 'c', 'v', 'y', 'h', 're'}


def _clean_content_stream(stream_str: str, page, button_boxes: list) -> bytes:
    """Internal helper to clean one PDF content stream (page stream or Form XObject)."""
    tokens = stream_str.split()
    operands = []
    new_stream_parts = []
    current_path_ops = []
    in_path = False

    block_depth = 0
    discard_until_depth = None

    for tok in tokens:
        if tok == 'q':
            block_depth += 1
            if discard_until_depth is not None:
                continue
            new_stream_parts.append('q')
            continue
        elif tok == 'Q':
            if discard_until_depth is not None:
                if block_depth == discard_until_depth:
                    discard_until_depth = None
                block_depth -= 1
                continue
            block_depth -= 1
            new_stream_parts.append('Q')
            continue

        if discard_until_depth is not None:
            continue

        if tok in _OP_ARGS or tok in ('scn', 'SCN', 'sc', 'SC', 'g', 'G', 'rg', 'RG', 'k', 'K'):
            if tok in _OP_ARGS:
                n_args = _OP_ARGS[tok]
                args = operands[-n_args:] if n_args > 0 else []
                operands = operands[:-n_args] if n_args > 0 else operands
            else:
                args = operands[:]
                operands = []
            op_tuple = (tok, args)
            if tok in _PATH_OPS:
                in_path = True
                current_path_ops.append(op_tuple)
            elif tok in _PATH_PAINTERS:
                current_path_ops.append(op_tuple)
                xs, ys = [], []
                for p_op, p_args in current_path_ops:
                    if p_op == 're' and len(p_args) == 4:
                        try:
                            x, y, w, h = float(p_args[0]), float(p_args[1]), float(p_args[2]), float(p_args[3])
                            xs.extend([x, x + w])
                            ys.extend([y, y + h])
                        except ValueError:
                            pass
                    elif p_op in ('m', 'l') and len(p_args) == 2:
                        try:
                            xs.append(float(p_args[0]))
                            ys.append(float(p_args[1]))
                        except ValueError:
                            pass
                    elif p_op in ('c', 'v', 'y'):
                        for k in range(0, len(p_args), 2):
                            try:
                                xs.append(float(p_args[k]))
                                ys.append(float(p_args[k + 1]))
                            except (ValueError, IndexError):
                                pass

                w = max(xs) - min(xs) if xs else 0.0
                h = max(ys) - min(ys) if ys else 0.0
                cx = (min(xs) + max(xs)) / 2.0 if xs else 0.0
                cy_pdf = (min(ys) + max(ys)) / 2.0 if ys else 0.0
                cy_mupdf = page.rect.height - cy_pdf

                has_curves = any(p_op in ('c', 'v', 'y') for p_op, _ in current_path_ops)
                m_count = sum(1 for p_op, _ in current_path_ops if p_op == 'm')
                has_clip = any(p_op in ('W', 'W*') for p_op, _ in current_path_ops)

                # Compound text clipping paths (e.g. gradient title headings)
                if has_clip and m_count > 6:
                    discard_until_depth = block_depth
                    if new_stream_parts and new_stream_parts[-1] == 'q':
                        new_stream_parts.pop()
                    current_path_ops = []
                    in_path = False
                    continue

                # True bullet squares have 4 straight sides (len <= 6), no curves, ~3.18 pt
                is_bullet = (
                    not has_curves
                    and len(current_path_ops) <= 6
                    and (
                        (abs(w - 3.18) < 0.80 and abs(h - 3.18) < 0.80)
                        or (abs(w - h) < 0.35 and 2.0 <= w <= 4.5)
                    )
                )
                # True clips contain W/W* and are not compound paths of text letters (m_count <= 6)
                is_clip = has_clip and (m_count <= 6)
                # Keep circular button badges (diameter ~ 20-26 pt, exact circular aspect ratio)
                is_button_circle = (20.0 <= w <= 26.0 and 20.0 <= h <= 26.0 and abs(w - h) < 0.3)
                # Keep small arrow / chevron icons inside or near circular buttons
                is_button_arrow = (6.0 <= w <= 16.0 and 6.0 <= h <= 16.0) and any(
                    b.contains(pymupdf.Point(cx, cy_mupdf)) for b in button_boxes
                )

                is_real_rect = any(p_op == 're' for p_op, _ in current_path_ops) and (w >= 14.0 and h >= 14.0)
                is_stripe = (w <= 2.5 and h >= 14.0) or (h <= 6.0 and w >= 14.0)
                # Keep clipping paths, bullets, circular buttons, arrows, container cards, panels, rectangles, stripes, and large illustrations
                if is_real_rect or is_stripe or is_clip or is_bullet or is_button_circle or is_button_arrow or (w >= 35.0 or h >= 35.0):
                    for p_op, p_args in current_path_ops:
                        new_stream_parts.append(' '.join(p_args + [p_op]))
                current_path_ops = []
                in_path = False
            else:
                if in_path:
                    current_path_ops.append(op_tuple)
                else:
                    new_stream_parts.append(' '.join(args + [tok]))
        else:
            operands.append(tok)

    return '\n'.join(new_stream_parts).encode('latin1')


def strip_vector_glyphs(page) -> None:
    """Omit vector letter glyphs from content streams (including Form XObjects)
    while universally preserving container cards, background fills, images,
    icons, and bullet squares.
    """
    button_boxes = []
    try:
        for d in page.get_drawings():
            r = d.get("rect")
            if r and 20.0 <= r.width <= 26.0 and 20.0 <= r.height <= 26.0 and abs(r.width - r.height) < 0.3:
                button_boxes.append(r)
    except Exception:
        button_boxes = []

    # 1. Clean direct page content stream(s)
    contents = page.get_contents()
    if contents:
        if len(contents) > 1:
            page.clean_contents()
            contents = page.get_contents()
        if contents:
            try:
                stream = page.read_contents().decode('latin1')
                clean_bytes = _clean_content_stream(stream, page, button_boxes)
                page.parent.update_stream(contents[0], clean_bytes)
            except Exception as exc:
                log.debug("error stripping page content stream: %s", exc)

    # 2. Clean any Form XObjects referenced by this page
    try:
        doc = page.parent
        for x in page.get_xobjects():
            xref = x[0]
            subtype = doc.xref_get_key(xref, "Subtype")
            if subtype and "/Form" in subtype[1]:
                raw = doc.xref_stream(xref)
                if raw:
                    stream = raw.decode('latin1')
                    clean_bytes = _clean_content_stream(stream, page, button_boxes)
                    doc.update_stream(xref, clean_bytes)
    except Exception as exc:
        log.debug("error stripping Form XObjects on page %s: %s", page.number, exc)


