"""PPTX/PPTM/POTX: text is replaced run by run, everything else is left alone.

python-pptx is safe here in a way openpyxl is not for workbooks: it keeps the
original package and edits the XML in place, so slide layouts, masters,
animations, embedded media and macros survive because they are never rebuilt.

The unit of translation is a paragraph, not a shape.  A shape's text frame can
hold a whole bulleted list, and translating it as one blob loses the bullet
levels; a run is too small, because a sentence broken across runs by a spell
checker would be translated in fragments.  Paragraphs, with the runs packed
into inline markup, keep both the list structure and the character formatting.

Speaker notes are translated too - they are what the presenter actually reads.
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..engine.inline import Run, pack
from .base import DocumentError, DocumentHandler, Segment

log = logging.getLogger("docs.pptx")


class PptxHandler(DocumentHandler):
    extensions = (".pptx", ".pptm", ".potx")
    name = "pptx"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self.prs = None
        self._paragraphs: list = []
        self._diagram_data: list = []

    # ------------------------------------------------------------------
    def load(self) -> None:
        try:
            from pptx import Presentation
        except ImportError as exc:                      # pragma: no cover
            raise DocumentError("python-pptx is not installed") from exc
        import zipfile

        if not zipfile.is_zipfile(self.path):
            raise DocumentError(
                f"файл '{self.path.name}' не является корректным архивом PPTX (размер {self.path.stat().st_size} байт). "
                "Проверьте, что выбран исходный файл презентации, а не текстовая заглушка или ярлык."
            )
        try:
            self.prs = Presentation(str(self.path))
        except Exception as exc:
            raise DocumentError(f"cannot open {self.path.name}: {exc}") from exc

    def close(self) -> None:
        self.prs = None
        self._paragraphs = []

    # ------------------------------------------------------------------
    def extract(self) -> list[Segment]:
        self.segments = []
        self._paragraphs = []
        translate_notes = bool(self.config.get("documents.translate_notes", True))
        translate_tables = bool(self.config.get("documents.translate_tables", True))

        self._diagram_data: list = []

        for index, slide in enumerate(self.prs.slides, start=1):
            for shape in self._walk(slide.shapes):
                self._collect_shape(shape, index, translate_tables)
            if translate_notes and slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame
                if notes is not None:
                    for paragraph in notes.paragraphs:
                        self._add(paragraph, "note", index)
            self._collect_slide_diagrams(slide, index)

        self._collect_layout_text()
        self._collect_orphan_diagrams()

        log.info("%s: %d paragraphs on %d slides",
                 self.path.name, len(self.segments), len(self.prs.slides))
        return self.segments

    def _collect_layout_text(self) -> None:
        """Extract user-defined text from slide layouts (e.g. date/year branding)."""
        seen_texts: dict[str, int] = {}
        self._layout_duplicate_paras: dict[int, list] = {}
        for layout in getattr(self.prs, "slide_layouts", []):
            for shape in self._walk(layout.shapes):
                if getattr(shape, "is_placeholder", False):
                    continue
                if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                    for paragraph in shape.text_frame.paragraphs:
                        txt = paragraph.text.strip()
                        if not txt or txt.startswith("‹#›"):
                            continue
                        if txt in seen_texts:
                            ref_idx = seen_texts[txt]
                            self._layout_duplicate_paras.setdefault(ref_idx, []).append(paragraph)
                        else:
                            ref_idx = len(self._paragraphs)
                            seen_texts[txt] = ref_idx
                            self._add(paragraph, "body", 1)

    def _collect_slide_diagrams(self, slide, slide_no: int) -> None:
        from pptx.oxml import parse_xml
        from pptx.text.text import _Paragraph

        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        for rel in slide.part.rels.values():
            target_ref = getattr(rel, "target_ref", "") or ""
            if "diagram" in target_ref.lower() and "drawing" in target_ref.lower():
                drawing_part = getattr(rel, "target_part", None)
                if not drawing_part:
                    continue
                try:
                    drawing_root = parse_xml(drawing_part.blob)
                except Exception:
                    continue

                # Find matching data part on the same slide
                data_part = None
                data_root = None
                num_draw = "".join(ch for ch in target_ref if ch.isdigit())
                for rel2 in slide.part.rels.values():
                    t2 = getattr(rel2, "target_ref", "") or ""
                    if "diagram" in t2.lower() and "data" in t2.lower():
                        num_data = "".join(ch for ch in t2 if ch.isdigit())
                        if num_draw == num_data or not num_draw:
                            data_part = getattr(rel2, "target_part", None)
                            if data_part:
                                try:
                                    data_root = parse_xml(data_part.blob)
                                except Exception:
                                    pass
                            break

                p_elems = drawing_root.xpath(".//a:p", namespaces=ns)
                diag_paras = []
                for p in p_elems:
                    para = _Paragraph(p, None)
                    if any(r.text.strip() for r in para.runs):
                        ref_idx = len(self._paragraphs)
                        self._add(para, "body", slide_no)
                        if len(self._paragraphs) > ref_idx:
                            diag_paras.append(ref_idx)

                if diag_paras:
                    self._diagram_data.append({
                        "drawing_part": drawing_part,
                        "drawing_root": drawing_root,
                        "data_part": data_part,
                        "data_root": data_root,
                        "para_refs": diag_paras,
                    })

    def _collect_orphan_diagrams(self) -> None:
        from pptx.oxml import parse_xml
        from pptx.text.text import _Paragraph

        seen_parts = {d["drawing_part"] for d in self._diagram_data}
        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        slide_no = len(self.prs.slides) or 1
        for part in self.prs.part.package.iter_parts():
            ct = getattr(part, "content_type", "") or ""
            pn = getattr(part, "partname", "") or ""
            if "diagramDrawing" in ct or ("diagrams/drawing" in pn and pn.endswith(".xml")):
                if part not in seen_parts:
                    try:
                        drawing_root = parse_xml(part.blob)
                    except Exception:
                        continue
                    p_elems = drawing_root.xpath(".//a:p", namespaces=ns)
                    diag_paras = []
                    for p in p_elems:
                        para = _Paragraph(p, None)
                        if any(r.text.strip() for r in para.runs):
                            ref_idx = len(self._paragraphs)
                            self._add(para, "body", slide_no)
                            if len(self._paragraphs) > ref_idx:
                                diag_paras.append(ref_idx)
                    if diag_paras:
                        data_part = None
                        data_root = None
                        data_pn = pn.replace("drawing", "data")
                        for p_cand in self.prs.part.package.iter_parts():
                            if getattr(p_cand, "partname", "") == data_pn:
                                data_part = p_cand
                                try:
                                    data_root = parse_xml(data_part.blob)
                                except Exception:
                                    pass
                                break
                        self._diagram_data.append({
                            "drawing_part": part,
                            "drawing_root": drawing_root,
                            "data_part": data_part,
                            "data_root": data_root,
                            "para_refs": diag_paras,
                        })

        seen_data_parts = {d["data_part"] for d in self._diagram_data if d.get("data_part")}
        for part in self.prs.part.package.iter_parts():
            ct = getattr(part, "content_type", "") or ""
            pn = str(getattr(part, "partname", "") or "")
            if ("diagramData" in ct or ("diagrams/data" in pn and pn.endswith(".xml"))) and part not in seen_data_parts:
                try:
                    data_root = parse_xml(part.blob)
                except Exception:
                    continue
                p_elems = data_root.xpath(".//a:p", namespaces=ns)
                diag_paras = []
                for p in p_elems:
                    para = _Paragraph(p, None)
                    if any(r.text.strip() for r in para.runs):
                        ref_idx = len(self._paragraphs)
                        self._add(para, "body", slide_no)
                        if len(self._paragraphs) > ref_idx:
                            diag_paras.append(ref_idx)
                if diag_paras:
                    self._diagram_data.append({
                        "drawing_part": None,
                        "drawing_root": None,
                        "data_part": part,
                        "data_root": data_root,
                        "para_refs": diag_paras,
                    })

    def _walk(self, shapes):
        """Depth-first over shapes, descending into groups."""
        for shape in shapes:
            if shape.shape_type == 6 and hasattr(shape, "shapes"):   # MSO_SHAPE_TYPE.GROUP
                yield from self._walk(shape.shapes)
            else:
                yield shape

    def _collect_shape(self, shape, slide_no: int, tables: bool) -> None:
        if getattr(shape, "has_table", False) and shape.has_table:
            if not tables:
                return
            for row in shape.table.rows:
                for cell in row.cells:
                    for paragraph in cell.text_frame.paragraphs:
                        self._add(paragraph, "table_cell", slide_no)
            return
        if getattr(shape, "has_chart", False) and shape.has_chart:
            self._collect_chart(shape.chart, slide_no)
            return
        if not getattr(shape, "has_text_frame", False) or not shape.has_text_frame:
            return
        kind = "heading" if self._is_title(shape) else "body"
        for paragraph in shape.text_frame.paragraphs:
            self._add(paragraph, kind, slide_no)

    def _collect_chart(self, chart, slide_no: int) -> None:
        """Chart titles and axis titles are text a reader sees."""
        for holder in (chart, *getattr(chart, "plots", ())):
            try:
                if getattr(holder, "has_title", False) and holder.has_title:
                    frame = holder.chart_title.text_frame
                    for paragraph in frame.paragraphs:
                        self._add(paragraph, "heading", slide_no)
            except Exception:                    # charts vary wildly; never fatal
                continue

    @staticmethod
    def _is_title(shape) -> bool:
        try:
            return shape.is_placeholder and shape.placeholder_format.idx == 0
        except Exception:
            return False

    def _add(self, paragraph, kind: str, slide_no: int) -> None:
        runs = [Run(text=r.text, style=self._style_key(r)) for r in paragraph.runs]
        if not any(r.text.strip() for r in runs):
            return
        inline = pack(runs)
        if not inline.text.strip():
            return
        self.segments.append(Segment(
            key=f"s{slide_no}p{len(self._paragraphs)}", text=inline.text,
            kind=kind, inline=inline, ref=len(self._paragraphs),
        ))
        self._paragraphs.append(paragraph)

    @staticmethod
    def _style_key(run):
        """Identity of a run's formatting, as its own XML says it.

        Comparing the rPr element verbatim is what lets ``apply`` put the
        translation back into runs that already carry the right font, size,
        colour and hyperlink - no attribute has to be enumerated here, so none
        can be forgotten.
        """
        rPr = run._r.find(
            "{http://schemas.openxmlformats.org/drawingml/2006/main}rPr")
        if rPr is None:
            return ""
        from lxml import etree

        return etree.tostring(rPr, encoding="unicode")

    # ------------------------------------------------------------------
    def apply(self, translations: list[str]) -> None:
        from pptx.enum.text import MSO_AUTO_SIZE
        from pptx.text.text import _Paragraph
        from lxml import etree

        for segment, translated in zip(self.segments, translations):
            paragraph = self._paragraphs[segment.ref]
            runs = self.unpack(segment, translated)
            self._rewrite(paragraph, runs)
            for dup_p in getattr(self, "_layout_duplicate_paras", {}).get(segment.ref, []):
                self._rewrite(dup_p, runs)

        import re
        def _norm(s: str) -> str:
            return " ".join((s or "").replace("\xa0", " ").split())

        # Update diagram parts with translated DrawingML XML and sync data parts
        for diag in getattr(self, "_diagram_data", []):
            if diag.get("drawing_part") and diag.get("drawing_root") is not None:
                try:
                    # Switch noAutofit to normAutofit so diagram text doesn't get clipped or blanked in PowerPoint
                    ns_a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
                    for body_pr in diag["drawing_root"].iter(f"{ns_a}bodyPr"):
                        for no_fit in list(body_pr.iter(f"{ns_a}noAutofit")):
                            body_pr.remove(no_fit)
                        if not list(body_pr.iter(f"{ns_a}normAutofit")) and not list(body_pr.iter(f"{ns_a}spAutoFit")):
                            body_pr.append(etree.Element(f"{ns_a}normAutofit"))

                    diag["drawing_part"]._blob = etree.tostring(
                        diag["drawing_root"], encoding="utf-8", xml_declaration=True)
                except Exception as exc:
                    log.warning("cannot serialize translated drawing diagram: %s", exc)

            if diag.get("data_part") and diag.get("data_root") is not None:
                try:
                    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
                    if not diag.get("drawing_part"):
                        diag["data_part"]._blob = etree.tostring(
                            diag["data_root"], encoding="utf-8", xml_declaration=True)
                        continue

                    # Build lookup from normalized original plain text to list of translated runs
                    ref_map: dict[str, list[list[Run]]] = {}
                    for ref_idx in diag["para_refs"]:
                        seg = next((s for s in self.segments if s.ref == ref_idx), None)
                        if seg and seg.text:
                            s_idx = self.segments.index(seg)
                            runs = self.unpack(seg, translations[s_idx])
                            orig_plain = _norm("".join(r.text for r in self.unpack(seg, seg.text)))
                            ref_map.setdefault(orig_plain, []).append(runs)

                    for p in diag["data_root"].xpath(".//a:p", namespaces=ns):
                        para = _Paragraph(p, None)
                        p_text = _norm("".join(r.text for r in para.runs))
                        if not p_text:
                            continue
                        matched_runs = None
                        if p_text in ref_map and ref_map[p_text]:
                            matched_runs = ref_map[p_text].pop(0)
                        else:
                            for k, v_list in list(ref_map.items()):
                                if v_list and (k.startswith(p_text[:20]) or p_text.startswith(k[:20])):
                                    matched_runs = v_list.pop(0)
                                    break
                        if matched_runs:
                            self._rewrite(para, matched_runs)

                    # Replace any Russian placeholder attributes in diagram data (e.g., phldrT="[Текст]")
                    for elem in diag["data_root"].iter():
                        for attr_name, attr_val in list(elem.attrib.items()):
                            if "[Текст]" in attr_val:
                                elem.attrib[attr_name] = attr_val.replace("[Текст]", "[Text]")

                    diag["data_part"]._blob = etree.tostring(
                        diag["data_root"], encoding="utf-8", xml_declaration=True)
                except Exception as exc:
                    log.warning("cannot serialize translated data diagram: %s", exc)

        # Enable auto-fit and word-wrap across all text frames so expanded text never overflows
        for slide in self.prs.slides:
            for shape in self._walk(slide.shapes):
                if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                    try:
                        shape.text_frame.word_wrap = True
                        shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
                    except Exception:
                        pass
                elif getattr(shape, "has_table", False) and shape.has_table:
                    for row in shape.table.rows:
                        for cell in row.cells:
                            try:
                                cell.text_frame.word_wrap = True
                            except Exception:
                                pass

    def _rewrite(self, paragraph, runs: list[Run]) -> None:
        """Put translated text back into runs of matching style.

        Same idea as the DOCX handler: a translated run is assigned to an
        original run with the same rPr when one is free, so bold stays bold
        even when the word order changed. Surplus runs are cleaned up and
        their underline attributes stripped so no ghost lines appear.
        """
        originals = list(paragraph.runs)
        if not originals:
            return
        by_style: dict[str, list] = {}
        for run in originals:
            by_style.setdefault(self._style_key(run), []).append(run)

        used: list = []
        for translated_run in runs:
            pool = by_style.get(translated_run.style or "")
            if pool:
                target = pool.pop(0)
            else:                       # no run of that style left: clone one
                target = self._clone(originals[0], translated_run.style)
                if target is None:
                    target = originals[0]
            target.text = translated_run.text
            used.append(target)

        for run in originals:
            if run not in used:
                run.text = ""
                # Strip underline / strike formatting so empty runs do not render ghost lines
                rPr = run._r.find("{http://schemas.openxmlformats.org/drawingml/2006/main}rPr")
                if rPr is not None:
                    for attr in ("u", "strike", "highlight"):
                        if attr in rPr.attrib:
                            del rPr.attrib[attr]
                # If other runs in this paragraph have content, remove surplus empty run from XML
                if used:
                    parent = run._r.getparent()
                    if parent is not None:
                        try:
                            parent.remove(run._r)
                        except Exception:
                            pass

        # Make sure endParaRPr remains the last element in <a:p>
        end_para = paragraph._p.find("{http://schemas.openxmlformats.org/drawingml/2006/main}endParaRPr")
        if end_para is not None and paragraph._p[-1] != end_para:
            paragraph._p.append(end_para)

    @staticmethod
    def _clone(template, style_key: str):
        try:
            import copy

            from lxml import etree

            new_r = copy.deepcopy(template._r)
            parent = template._r.getparent()
            end_para = parent.find("{http://schemas.openxmlformats.org/drawingml/2006/main}endParaRPr") if parent is not None else None
            if end_para is not None:
                parent.insert(parent.index(end_para), new_r)
            elif parent is not None:
                parent.append(new_r)
            if style_key:
                ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}rPr"
                old = new_r.find(ns)
                if old is not None:
                    new_r.remove(old)
                new_r.insert(0, etree.fromstring(style_key))
            from pptx.text.text import _Run

            return _Run(new_r, template._parent)
        except Exception:
            return None

    # ------------------------------------------------------------------
    def save(self, out_path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.prs.save(str(out_path))
        except Exception as exc:
            raise DocumentError(f"cannot save {out_path.name}: {exc}") from exc
        return out_path

    # ------------------------------------------------------------------
    def image_blobs(self):
        """Every embedded raster image part in the presentation package."""
        if not self.prs:
            return
        for part in self.prs.part.package.iter_parts():
            content_type = str(getattr(part, "content_type", ""))
            if content_type.startswith("image/"):
                blob = getattr(part, "_blob", None) or getattr(part, "blob", None)
                if blob:
                    yield part, blob

    @staticmethod
    def replace_image(part, data: bytes) -> None:
        part._blob = data


class PptHandler(PptxHandler):
    """PPT (97-2003): round-tripped through LibreOffice, like XLS."""

    extensions = (".ppt",)
    name = "ppt"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self._original = Path(path)

    def load(self) -> None:
        from .convert import office_convert

        self.path = office_convert(self._original, "pptx")
        self.warn("PPT was converted through LibreOffice; check animations and embedded media")
        super().load()

    def save(self, out_path) -> Path:
        from .convert import office_convert
        import shutil

        out_path = Path(out_path)
        if out_path.suffix.lower() != ".ppt":
            return super().save(out_path)
        interim = out_path.with_suffix(".pptx")
        super().save(interim)
        produced = office_convert(interim, "ppt", out_dir=out_path.parent)
        if produced != out_path:
            shutil.move(str(produced), str(out_path))
        interim.unlink(missing_ok=True)
        return out_path
