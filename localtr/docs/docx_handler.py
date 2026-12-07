"""DOCX handler - translates a Word document in place.

Nothing is rebuilt.  The handler opens the original package, walks every
``w:p`` element in every part (body, tables, nested tables, text boxes,
headers, footers, footnotes, endnotes), swaps the characters inside the
existing ``w:r`` runs and saves.  Everything the file already contained -
numbering definitions, hyperlink relationships, field codes, section setup,
merged cells, column widths, styles, themes - is carried over untouched
because it is never regenerated.

Run mapping
-----------
A translated paragraph rarely has the same number of formatted fragments as
the source, so runs are re-assigned by style: each translated fragment claims
the next unused original run with a matching ``w:rPr``, and when there is none
left the previous run is cloned in place.  Leftover runs are emptied.  That
keeps bold/italic/coloured fragments attached to the right words while every
run property survives verbatim.
"""
from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Iterator

from lxml import etree

from ..engine.inline import Run, pack
from .base import DocumentError, DocumentHandler, Segment

log = logging.getLogger("docs.docx")

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"


def qn(tag: str) -> str:
    prefix, _, local = tag.partition(":")
    if prefix == "w":
        return f"{{{W}}}{local}"
    if prefix == "xml":
        return f"{{{XML_NS}}}{local}"
    return tag


# Run children that carry text we translate
TEXT_CHILDREN = {
    qn("w:t"): "text",
    qn("w:tab"): "\t",
    qn("w:cr"): "\n",
    qn("w:noBreakHyphen"): "‑",
    qn("w:softHyphen"): "­",
}
# Any of these inside a run makes the whole run untouchable
ATOMIC_CHILDREN = {
    qn("w:drawing"), qn("w:pict"), qn("w:object"), qn("w:fldChar"),
    qn("w:instrText"), qn("w:footnoteReference"), qn("w:endnoteReference"),
    qn("w:commentReference"), qn("w:sym"), qn("w:ruby"),
}

HEADING_STYLES = {"Heading", "Title", "Subtitle", "Заголовок", "Название"}


class DocxHandler(DocumentHandler):
    extensions = (".docx", ".docm")
    name = "docx"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self.document = None
        self._parts: list[tuple[str, etree._Element, object]] = []
        self._dirty_parts: set[int] = set()

    # ------------------------------------------------------------------
    def load(self) -> None:
        try:
            import docx
        except ImportError as exc:  # pragma: no cover
            raise DocumentError("python-docx is not installed") from exc
        import zipfile

        if not zipfile.is_zipfile(self.path):
            raise DocumentError(
                f"файл '{self.path.name}' не является корректным архивом DOCX (размер {self.path.stat().st_size} байт). "
                "Проверьте, что выбран исходный файл документа, а не текстовая заглушка или ярлык."
            )
        try:
            self.document = docx.Document(str(self.path))
        except Exception as exc:
            raise DocumentError(f"cannot open {self.path.name}: {exc}") from exc
        self._collect_parts()

    def _collect_parts(self) -> None:
        """Main document + every header/footer + footnotes/endnotes."""
        doc = self.document
        self._parts = [("body", doc.element.body, None)]

        seen: set[int] = {id(doc.element.body)}
        for section in doc.sections:
            for attr, kind in (
                ("header", "header"), ("footer", "footer"),
                ("even_page_header", "header"), ("even_page_footer", "footer"),
                ("first_page_header", "header"), ("first_page_footer", "footer"),
            ):
                try:
                    container = getattr(section, attr)
                except (AttributeError, KeyError):
                    continue
                if container is None:
                    continue
                element = getattr(container, "_element", None)
                if element is None or id(element) in seen:
                    continue
                seen.add(id(element))
                self._parts.append((kind, element, None))

        for part in list(doc.part.package.parts):
            name = str(getattr(part, "partname", ""))
            if name in ("/word/footnotes.xml", "/word/endnotes.xml"):
                blob = getattr(part, "_blob", None)
                if blob is None:
                    continue
                try:
                    root = etree.fromstring(blob)
                except etree.XMLSyntaxError as exc:
                    self.warn(f"cannot parse {name}: {exc}")
                    continue
                self._parts.append(("footnote", root, part))

    # ------------------------------------------------------------------
    def extract(self) -> list[Segment]:
        cfg = self.config
        want_headers = bool(cfg.get("documents.translate_headers_footers", True))
        want_footnotes = bool(cfg.get("documents.translate_footnotes", True))
        want_tables = bool(cfg.get("documents.translate_tables", True))

        self.segments = []
        for part_index, (part_kind, root, _part) in enumerate(self._parts):
            if part_kind in ("header", "footer") and not want_headers:
                continue
            if part_kind == "footnote" and not want_footnotes:
                continue

            previous_text = ""
            for p_index, paragraph in enumerate(_iter_paragraphs(root)):
                in_table = _has_ancestor(paragraph, qn("w:tbl"))
                if in_table and not want_tables:
                    continue

                runs = _paragraph_runs(paragraph)
                if not runs:
                    continue
                inline = pack(runs)
                if not inline.text.strip():
                    continue

                kind = _classify(paragraph, part_kind, in_table)
                segment = Segment(
                    key=f"p{part_index}:{p_index}",
                    text=inline.text,
                    kind=kind,
                    inline=inline,
                    ref=(part_index, paragraph, runs),
                    context=previous_text[-400:] if kind == "body" else "",
                )
                self.segments.append(segment)
                if kind in ("body", "heading", "list_item"):
                    previous_text = (previous_text + " " + inline.text)[-600:]
        log.info("%s: %d translatable paragraphs", self.path.name, len(self.segments))
        return self.segments

    # ------------------------------------------------------------------
    def apply(self, translations: list[str]) -> None:
        if len(translations) != len(self.segments):
            raise DocumentError("translation count does not match segment count")
        for segment, translated in zip(self.segments, translations):
            if translated == segment.text:
                continue
            part_index, paragraph, original_runs = segment.ref
            try:
                new_runs = self.unpack(segment, translated)
                _rewrite_paragraph(paragraph, original_runs, new_runs)
                self._dirty_parts.add(part_index)
            except Exception as exc:
                self.warn(f"paragraph {segment.key} could not be written back: {exc}")

    def save(self, out_path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        for part_index in sorted(self._dirty_parts):
            kind, root, part = self._parts[part_index]
            if part is not None:                      # footnotes/endnotes: raw XML part
                part._blob = etree.tostring(
                    root, xml_declaration=True, encoding="UTF-8", standalone=True
                )
        try:
            self.document.save(str(out_path))
        except Exception as exc:
            raise DocumentError(f"cannot save {out_path.name}: {exc}") from exc
        return out_path

    # ------------------------------------------------------------------
    def image_blobs(self) -> Iterator[tuple[object, bytes]]:
        """Every embedded raster image, for the optional OCR overlay pass."""
        for part in list(self.document.part.package.parts):
            content_type = str(getattr(part, "content_type", ""))
            if content_type.startswith("image/"):
                blob = getattr(part, "_blob", None) or getattr(part, "blob", None)
                if blob:
                    yield part, blob

    @staticmethod
    def replace_image(part, data: bytes) -> None:
        part._blob = data


# ----------------------------------------------------------------------
# XML helpers
# ----------------------------------------------------------------------
def _iter_paragraphs(root: etree._Element) -> Iterator[etree._Element]:
    """Every w:p anywhere below root, in document order."""
    return root.iter(qn("w:p"))


def _has_ancestor(element: etree._Element, tag: str) -> bool:
    parent = element.getparent()
    while parent is not None:
        if parent.tag == tag:
            return True
        parent = parent.getparent()
    return False


def _classify(paragraph: etree._Element, part_kind: str, in_table: bool) -> str:
    if part_kind in ("header", "footer", "footnote"):
        return part_kind
    if in_table:
        return "table_cell"
    p_pr = paragraph.find(qn("w:pPr"))
    if p_pr is not None:
        if p_pr.find(qn("w:numPr")) is not None:
            return "list_item"
        style = p_pr.find(qn("w:pStyle"))
        if style is not None:
            value = style.get(qn("w:val")) or ""
            if any(value.startswith(prefix) for prefix in HEADING_STYLES):
                return "heading"
    return "body"


def _run_style_key(run: etree._Element) -> tuple:
    """Style identity = the run's own properties + its hyperlink container."""
    r_pr = run.find(qn("w:rPr"))
    rpr_xml = etree.tostring(r_pr, encoding="unicode") if r_pr is not None else ""
    parent = run.getparent()
    link_id = id(parent) if parent is not None and parent.tag == qn("w:hyperlink") else 0
    return (rpr_xml, link_id)


def _run_text(run: etree._Element) -> tuple[str, bool]:
    """(text, atomic) for one run."""
    pieces: list[str] = []
    atomic = False
    for child in run:
        if child.tag in ATOMIC_CHILDREN:
            atomic = True
        elif child.tag == qn("w:t"):
            pieces.append(child.text or "")
    def load(self) -> None:
        try:
            import docx
        except ImportError as exc:  # pragma: no cover
            raise DocumentError("python-docx is not installed") from exc
        import zipfile

        if not zipfile.is_zipfile(self.path):
            raise DocumentError(
                f"файл '{self.path.name}' не является корректным архивом DOCX (размер {self.path.stat().st_size} байт). "
                "Проверьте, что выбран исходный файл документа, а не текстовая заглушка или ярлык."
            )
        try:
            self.document = docx.Document(str(self.path))
        except Exception as exc:
            raise DocumentError(f"cannot open {self.path.name}: {exc}") from exc
        self._collect_parts()

    def _collect_parts(self) -> None:
        """Main document + every header/footer + footnotes/endnotes."""
        doc = self.document
        self._parts = [("body", doc.element.body, None)]

        seen: set[int] = {id(doc.element.body)}
        for section in doc.sections:
            for attr, kind in (
                ("header", "header"), ("footer", "footer"),
                ("even_page_header", "header"), ("even_page_footer", "header"),
                ("first_page_header", "header"), ("first_page_footer", "header"),
            ):
                try:
                    container = getattr(section, attr)
                except (AttributeError, KeyError):
                    continue
                if container is None:
                    continue
                element = getattr(container, "_element", None)
                if element is None or id(element) in seen:
                    continue
                seen.add(id(element))
                self._parts.append((kind, element, None))

        for part in list(doc.part.package.parts):
            name = str(getattr(part, "partname", ""))
            if name in ("/word/footnotes.xml", "/word/endnotes.xml"):
                blob = getattr(part, "_blob", None)
                if blob is None:
                    continue
                try:
                    root = etree.fromstring(blob)
                except etree.XMLSyntaxError as exc:
                    self.warn(f"cannot parse {name}: {exc}")
                    continue
                self._parts.append(("footnote", root, part))

    # ------------------------------------------------------------------
    def extract(self) -> list[Segment]:
        cfg = self.config
        want_headers = bool(cfg.get("documents.translate_headers_footers", True))
        want_footnotes = bool(cfg.get("documents.translate_footnotes", True))
        want_tables = bool(cfg.get("documents.translate_tables", True))

        self.segments = []
        for part_index, (part_kind, root, _part) in enumerate(self._parts):
            if part_kind in ("header", "footer") and not want_headers:
                continue
            if part_kind == "footnote" and not want_footnotes:
                continue

            previous_text = ""
            for p_index, paragraph in enumerate(_iter_paragraphs(root)):
                in_table = _has_ancestor(paragraph, qn("w:tbl"))
                if in_table and not want_tables:
                    continue

                runs = _paragraph_runs(paragraph)
                if not runs:
                    continue
                inline = pack(runs)
                if not inline.text.strip():
                    continue

                kind = _classify(paragraph, part_kind, in_table)
                segment = Segment(
                    key=f"p{part_index}:{p_index}",
                    text=inline.text,
                    kind=kind,
                    inline=inline,
                    ref=(part_index, paragraph, runs),
                    context=previous_text[-400:] if kind == "body" else "",
                )
                self.segments.append(segment)
                if kind in ("body", "heading", "list_item"):
                    previous_text = (previous_text + " " + inline.text)[-600:]
        log.info("%s: %d translatable paragraphs", self.path.name, len(self.segments))
        return self.segments

    # ------------------------------------------------------------------
    def apply(self, translations: list[str]) -> None:
        if len(translations) != len(self.segments):
            raise DocumentError("translation count does not match segment count")
        for segment, translated in zip(self.segments, translations):
            if translated == segment.text:
                continue
            part_index, paragraph, original_runs = segment.ref
            try:
                new_runs = self.unpack(segment, translated)
                _rewrite_paragraph(paragraph, original_runs, new_runs)
                self._dirty_parts.add(part_index)
            except Exception as exc:
                self.warn(f"paragraph {segment.key} could not be written back: {exc}")

    def save(self, out_path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Stage 5 Layout Verification: ensure table row heights expand to fit translated text
        for part_index, (kind, root, part) in self._parts.items():
            if root is not None:
                for trPr in root.iter(qn("w:trPr")):
                    for trHeight in trPr.iter(qn("w:trHeight")):
                        if trHeight.get(qn("w:hRule")) == "exact":
                            trHeight.set(qn("w:hRule"), "atLeast")
                            self._dirty_parts.add(part_index)

        for part_index in sorted(self._dirty_parts):
            kind, root, part = self._parts[part_index]
            if part is not None:                      # footnotes/endnotes: raw XML part
                part._blob = etree.tostring(
                    root, xml_declaration=True, encoding="UTF-8", standalone=True
                )
        try:
            self.document.save(str(out_path))
        except Exception as exc:
            raise DocumentError(f"cannot save {out_path.name}: {exc}") from exc
        return out_path

    # ------------------------------------------------------------------
    def image_blobs(self) -> Iterator[tuple[object, bytes]]:
        """Every embedded raster image, for the optional OCR overlay pass."""
        for part in list(self.document.part.package.parts):
            content_type = str(getattr(part, "content_type", ""))
            if content_type.startswith("image/"):
                blob = getattr(part, "_blob", None) or getattr(part, "blob", None)
                if blob:
                    yield part, blob

    @staticmethod
    def replace_image(part, data: bytes) -> None:
        part._blob = data


# ----------------------------------------------------------------------
# XML helpers
# ----------------------------------------------------------------------
def _iter_paragraphs(root: etree._Element) -> Iterator[etree._Element]:
    """Every w:p anywhere below root, in document order."""
    return root.iter(qn("w:p"))


def _has_ancestor(element: etree._Element, tag: str) -> bool:
    parent = element.getparent()
    while parent is not None:
        if parent.tag == tag:
            return True
        parent = parent.getparent()
    return False


def _classify(paragraph: etree._Element, part_kind: str, in_table: bool) -> str:
    if part_kind in ("header", "footer", "footnote"):
        return part_kind
    if in_table:
        return "table_cell"
    p_pr = paragraph.find(qn("w:pPr"))
    if p_pr is not None:
        if p_pr.find(qn("w:numPr")) is not None:
            return "list_item"
        style = p_pr.find(qn("w:pStyle"))
        if style is not None:
            value = style.get(qn("w:val")) or ""
            if any(value.startswith(prefix) for prefix in HEADING_STYLES):
                return "heading"
    return "body"


def _run_style_key(run: etree._Element) -> tuple:
    """Style identity = the run's own properties + its hyperlink container."""
    r_pr = run.find(qn("w:rPr"))
    rpr_xml = etree.tostring(r_pr, encoding="unicode") if r_pr is not None else ""
    parent = run.getparent()
    link_id = id(parent) if parent is not None and parent.tag == qn("w:hyperlink") else 0
    return (rpr_xml, link_id)


def _run_text(run: etree._Element) -> tuple[str, bool]:
    """(text, atomic) for one run."""
    pieces: list[str] = []
    atomic = False
    for child in run:
        if child.tag in ATOMIC_CHILDREN:
            atomic = True
        elif child.tag == qn("w:t"):
            pieces.append(child.text or "")
        elif child.tag == qn("w:br"):
            # a typed break (page/column) carries layout meaning - keep the run intact
            if child.get(qn("w:type")):
                atomic = True
            else:
                pieces.append("\n")
        elif child.tag in TEXT_CHILDREN:
            pieces.append(TEXT_CHILDREN[child.tag])
    return "".join(pieces), atomic


def _paragraph_runs(paragraph: etree._Element) -> list[Run]:
    """Runs of a paragraph in document order, descending into hyperlinks/sdt."""
    runs: list[Run] = []

    def walk(node: etree._Element) -> None:
        for child in node:
            tag = child.tag
            if tag == qn("w:r"):
                text, atomic = _run_text(child)
                if not text and not atomic:
                    continue
                runs.append(Run(text, _run_style_key(child), atomic, child))
            elif tag in (qn("w:hyperlink"), qn("w:sdtContent"), qn("w:smartTag"),
                         qn("w:ins"), qn("w:sdt"), qn("w:bdo"), qn("w:dir")):
                walk(child)
            elif tag == qn("w:fldSimple"):
                text = "".join(t.text or "" for t in child.iter(qn("w:t")))
                runs.append(Run(text, ("fldSimple", id(child)), True, child))
            # everything else (pPr, bookmarks, proofErr, comments, del) is left alone

    walk(paragraph)
    return runs


def _set_run_text(run: etree._Element, text: str) -> None:
    """Replace a run's textual children with ``text``, keeping w:rPr."""
    for child in list(run):
        if child.tag in TEXT_CHILDREN or child.tag == qn("w:br"):
            run.remove(child)

    if not text:
        r_pr = run.find(qn("w:rPr"))
        if r_pr is not None:
            # Strip underline / strike / highlight formatting so empty runs do not render ghost lines
            for tag_name in (qn("w:u"), qn("w:strike"), qn("w:dstrike"), qn("w:highlight")):
                el = r_pr.find(tag_name)
                if el is not None:
                    r_pr.remove(el)
        return

    # \t and \n must go back as w:tab / w:br elements, not literal characters
    tokens: list[tuple[str, str]] = []
    buf = ""
    for ch in text:
        if ch == "\t":
            if buf:
                tokens.append(("t", buf)); buf = ""
            tokens.append(("tab", ""))
        elif ch == "\n":
            if buf:
                tokens.append(("t", buf)); buf = ""
            tokens.append(("br", ""))
        else:
            buf += ch
    if buf:
        tokens.append(("t", buf))

    for kind, value in tokens:
        if kind == "t":
            element = etree.SubElement(run, qn("w:t"))
            element.text = value
            if value != value.strip():
                element.set(qn("xml:space"), "preserve")
        elif kind == "tab":
            etree.SubElement(run, qn("w:tab"))
        else:
            etree.SubElement(run, qn("w:br"))


def _clone_run(template: etree._Element, r_pr_source: etree._Element | None) -> etree._Element:
    clone = copy.deepcopy(template)
    for child in list(clone):
        if child.tag != qn("w:rPr"):
            clone.remove(child)
    existing = clone.find(qn("w:rPr"))
    if existing is not None:
        clone.remove(existing)
    if r_pr_source is not None:
        clone.insert(0, copy.deepcopy(r_pr_source))
    return clone


def _rewrite_paragraph(
    paragraph: etree._Element, original_runs: list[Run], new_runs: list[Run]
) -> None:
    """Write translated runs back into the paragraph's existing run elements."""
    editable = [r for r in original_runs if not r.atomic and r.payload is not None]
    if not editable:
        return

    style_template: dict[tuple, etree._Element] = {}
    for run in editable:
        style_template.setdefault(run.style, run.payload)

    used = [False] * len(editable)
    cursor = 0
    last_element: etree._Element | None = None

    for new_run in new_runs:
        if new_run.atomic:
            if new_run.payload is not None:
                last_element = new_run.payload
            continue
        if not new_run.text:
            continue

        target_index = None
        for i in range(cursor, len(editable)):
            if not used[i] and editable[i].style == new_run.style:
                target_index = i
                break
        if target_index is None:                       # style exhausted - clone one
            template = style_template.get(new_run.style) or (
                last_element if last_element is not None else editable[0].payload
            )
            r_pr = None
            source = style_template.get(new_run.style)
            if source is not None:
                r_pr = source.find(qn("w:rPr"))
            clone = _clone_run(template, r_pr)
            _set_run_text(clone, new_run.text)
            anchor = last_element if last_element is not None else editable[0].payload
            anchor.addnext(clone)
            last_element = clone
            continue

        element = editable[target_index].payload
        _set_run_text(element, new_run.text)
        used[target_index] = True
        cursor = target_index + 1
        last_element = element

    for i, was_used in enumerate(used):
        if not was_used:
            element = editable[i].payload
            _set_run_text(element, "")
            parent = element.getparent()
            if parent is not None and any(used):
                try:
                    parent.remove(element)
                except Exception:
                    pass


class DocHandler(DocxHandler):
    """DOC (97-2003): converted to DOCX, translated, converted back.

    antiword and similar text extractors are not an option - they drop tables,
    which is most of what the documents people bring actually contain.  The
    round trip through LibreOffice keeps the structure; it is lossy for exotic
    features, and that is said out loud rather than discovered in the result.
    """

    extensions = (".doc",)
    name = "doc"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self._original = Path(path)

    def load(self) -> None:
        from .convert import office_convert

        self.path = office_convert(self._original, "docx")
        self.warn("DOC was converted through LibreOffice; check complex layouts")
        super().load()

    def save(self, out_path) -> Path:
        import shutil

        from .convert import office_convert

        out_path = Path(out_path)
        if out_path.suffix.lower() != ".doc":
            return super().save(out_path)
        interim = out_path.with_suffix(".docx")
        super().save(interim)
        produced = office_convert(interim, "doc", out_dir=out_path.parent)
        if produced != out_path:
            shutil.move(str(produced), str(out_path))
        interim.unlink(missing_ok=True)
        return out_path
