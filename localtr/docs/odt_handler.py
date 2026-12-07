"""ODT handler - edits an OpenDocument text file in place with odfpy.

Same principle as the DOCX handler: the package is opened, the character data
inside existing text nodes is replaced, and the file is written back.  Styles,
automatic styles, list definitions, tables, master pages (headers and footers)
and embedded objects are never regenerated, so they cannot be damaged.
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..engine.inline import Run, pack
from .base import DocumentError, DocumentHandler, Segment

log = logging.getLogger("docs.odt")


class OdtHandler(DocumentHandler):
    extensions = (".odt", ".ott", ".fodt")
    name = "odt"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self.doc = None

    def load(self) -> None:
        try:
            from odf.opendocument import load
        except ImportError as exc:  # pragma: no cover
            raise DocumentError("odfpy is not installed") from exc
        try:
            self.doc = load(str(self.path))
        except Exception as exc:
            raise DocumentError(f"cannot open {self.path.name}: {exc}") from exc

    # ------------------------------------------------------------------
    def extract(self) -> list[Segment]:
        from odf import text as odf_text

        self.segments = []
        paragraphs = []
        for element_type in (odf_text.P, odf_text.H):
            paragraphs.extend(self.doc.getElementsByType(element_type))

        want_tables = bool(self.config.get("documents.translate_tables", True))
        previous = ""
        for index, paragraph in enumerate(paragraphs):
            kind = _classify(paragraph)
            if kind == "table_cell" and not want_tables:
                continue
            runs = _paragraph_runs(paragraph)
            if not runs:
                continue
            inline = pack(runs)
            if not inline.text.strip():
                continue
            self.segments.append(Segment(
                key=f"p{index}", text=inline.text, kind=kind, inline=inline,
                ref=(paragraph, runs), context=previous[-400:] if kind == "body" else "",
            ))
            if kind == "body":
                previous = (previous + " " + inline.text)[-600:]

        log.info("%s: %d translatable paragraphs", self.path.name, len(self.segments))
        return self.segments

    def apply(self, translations: list[str]) -> None:
        if len(translations) != len(self.segments):
            raise DocumentError("translation count does not match segment count")
        for segment, translated in zip(self.segments, translations):
            if translated == segment.text:
                continue
            _paragraph, original_runs = segment.ref
            try:
                new_runs = self.unpack(segment, translated)
                _write_runs(original_runs, new_runs)
            except Exception as exc:
                self.warn(f"paragraph {segment.key} could not be written back: {exc}")

    def save(self, out_path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.doc.save(str(out_path))
        except Exception as exc:
            raise DocumentError(f"cannot save {out_path.name}: {exc}") from exc
        return out_path


# ----------------------------------------------------------------------
def _classify(paragraph) -> str:
    if paragraph.qname[1] == "h":
        return "heading"
    node = paragraph.parentNode
    while node is not None:
        name = getattr(node, "qname", (None, ""))[1]
        if name in ("table-cell", "covered-table-cell"):
            return "table_cell"
        if name in ("header", "footer", "header-left", "footer-left"):
            return "header" if "header" in name else "footer"
        if name == "note-body":
            return "footnote"
        node = getattr(node, "parentNode", None)
    return "body"


def _text_nodes(node, chain: tuple = ()):  # -> iterator of (Text node, style chain)
    from odf.element import Text

    for child in list(getattr(node, "childNodes", [])):
        if isinstance(child, Text):
            yield child, chain
        else:
            name = getattr(child, "qname", (None, ""))[1]
            if name in ("s", "tab", "line-break"):
                continue                              # layout markers, keep as they are
            style = child.getAttribute("stylename") if hasattr(child, "getAttribute") else None
            yield from _text_nodes(child, chain + ((name, style),))


def _paragraph_runs(paragraph) -> list[Run]:
    runs: list[Run] = []
    for node, chain in _text_nodes(paragraph):
        data = node.data or ""
        if not data.strip():
            continue
        runs.append(Run(data, chain or ("text",), payload=node))
    return runs


def _write_runs(original_runs: list[Run], new_runs: list[Run]) -> None:
    by_style: dict[tuple, list] = {}
    for run in original_runs:
        by_style.setdefault(run.style, []).append(run.payload)

    cursor: dict[tuple, int] = {}
    used: set[int] = set()
    for run in new_runs:
        nodes = by_style.get(run.style) or []
        index = cursor.get(run.style, 0)
        node = None
        while index < len(nodes):
            candidate = nodes[index]
            index += 1
            if id(candidate) not in used:
                node = candidate
                break
        cursor[run.style] = index
        if node is None and nodes:
            nodes[-1].data = (nodes[-1].data or "") + run.text     # overflow into the last
            continue
        if node is None:
            continue
        node.data = run.text
        used.add(id(node))

    for run in original_runs:
        if id(run.payload) not in used:
            run.payload.data = ""
