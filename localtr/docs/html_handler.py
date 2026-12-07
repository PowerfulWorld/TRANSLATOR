"""HTML handler - translates text nodes in place with BeautifulSoup.

The parse tree is edited, never rebuilt: tags, attributes, classes, inline
styles, scripts and stylesheets stay exactly as they were.  Only the character
data inside visible elements is replaced, plus the human-readable attributes
(title, alt, placeholder, meta description) when that is enabled.
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..engine.inline import Run, pack
from .base import DocumentError, DocumentHandler, Segment

log = logging.getLogger("docs.html")

SKIP_TAGS = {"script", "style", "code", "pre", "kbd", "samp", "var", "textarea", "svg"}
INLINE_TAGS = {"a", "b", "strong", "i", "em", "u", "span", "sub", "sup", "small",
               "big", "mark", "abbr", "cite", "q", "s", "del", "ins", "code", "br"}
BLOCK_TAGS = {"p", "div", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
              "caption", "figcaption", "blockquote", "dd", "dt", "label", "legend",
              "summary", "title"}
ATTRIBUTES = (("img", "alt"), ("img", "title"), ("a", "title"), ("input", "placeholder"),
              ("input", "value"), ("textarea", "placeholder"), ("abbr", "title"))
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "title"}


class HtmlHandler(DocumentHandler):
    extensions = (".html", ".htm", ".xhtml")
    name = "html"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self.soup = None
        self._encoding = "utf-8"

    def load(self) -> None:
        try:
            from bs4 import BeautifulSoup
        except ImportError as exc:  # pragma: no cover
            raise DocumentError("beautifulsoup4 is not installed") from exc
        raw = self.path.read_bytes()
        try:
            self.soup = BeautifulSoup(raw, "lxml")
        except Exception:
            self.soup = BeautifulSoup(raw, "html.parser")
        if self.soup.original_encoding:
            self._encoding = self.soup.original_encoding

    # ------------------------------------------------------------------
    def extract(self) -> list[Segment]:
        self.segments = []
        seen: set[int] = set()

        for element in self.soup.find_all(True):
            if element.name in SKIP_TAGS or id(element) in seen:
                continue
            if element.name not in BLOCK_TAGS:
                continue
            if element.find(lambda t: t.name in BLOCK_TAGS):
                continue                        # translate the innermost block only

            runs = _element_runs(element)
            if not runs:
                continue
            inline = pack(runs)
            if not inline.text.strip():
                continue
            seen.add(id(element))
            kind = "heading" if element.name in HEADING_TAGS else \
                "table_cell" if element.name in ("td", "th") else \
                "list_item" if element.name == "li" else "body"
            self.segments.append(Segment(
                key=f"el{len(self.segments)}", text=inline.text, kind=kind,
                inline=inline, ref=("element", element, runs),
            ))

        if self.config.get("documents.translate_html_attributes", True):
            for tag_name, attribute in ATTRIBUTES:
                for element in self.soup.find_all(tag_name):
                    value = (element.get(attribute) or "").strip()
                    if not value:
                        continue
                    inline = pack([Run(value, "attr")])
                    self.segments.append(Segment(
                        key=f"attr{len(self.segments)}", text=inline.text, kind="body",
                        inline=inline, ref=("attribute", element, attribute),
                    ))
            for meta in self.soup.find_all("meta"):
                if (meta.get("name") or "").lower() in ("description", "keywords"):
                    value = (meta.get("content") or "").strip()
                    if value:
                        inline = pack([Run(value, "attr")])
                        self.segments.append(Segment(
                            key=f"meta{len(self.segments)}", text=inline.text, kind="body",
                            inline=inline, ref=("attribute", meta, "content"),
                        ))

        log.info("%s: %d translatable nodes", self.path.name, len(self.segments))
        return self.segments

    # ------------------------------------------------------------------
    def apply(self, translations: list[str]) -> None:
        if len(translations) != len(self.segments):
            raise DocumentError("translation count does not match segment count")

        for segment, translated in zip(self.segments, translations):
            if translated == segment.text:
                continue
            mode = segment.ref[0]
            try:
                if mode == "attribute":
                    _, element, attribute = segment.ref
                    element[attribute] = translated
                    continue
                _, element, original_runs = segment.ref
                new_runs = self.unpack(segment, translated)
                _write_runs(element, original_runs, new_runs)
            except Exception as exc:
                self.warn(f"node {segment.key} could not be written back: {exc}")

    def save(self, out_path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        html = str(self.soup)
        with open(out_path, "w", encoding="utf-8",
                  errors="xmlcharrefreplace", newline="") as fh:
            fh.write(html)
        return out_path

    def plain_text(self) -> str:
        return self.soup.get_text("\n", strip=True) if self.soup else ""


# ----------------------------------------------------------------------
def _element_runs(element) -> list[Run]:
    """Text nodes of a block element, tagged by their inline formatting chain."""
    from bs4 import Comment, NavigableString

    runs: list[Run] = []
    for node in element.descendants:
        if isinstance(node, Comment):
            continue
        if not isinstance(node, NavigableString):
            continue
        parent = node.parent
        if parent is not None and parent.name in SKIP_TAGS:
            continue
        text = str(node)
        if not text.strip():
            continue
        chain: list[str] = []
        walker = parent
        while walker is not None and walker is not element:
            if walker.name in INLINE_TAGS:
                chain.append(walker.name)
            walker = walker.parent
        runs.append(Run(text, tuple(reversed(chain)) or ("text",), payload=node))
    return runs


def _write_runs(element, original_runs: list[Run], new_runs: list[Run]) -> None:
    """Put translated text back into the original NavigableStrings."""
    from bs4 import NavigableString

    by_style: dict[tuple, list] = {}
    for run in original_runs:
        by_style.setdefault(run.style, []).append(run.payload)

    used: set[int] = set()
    leftovers: dict[tuple, int] = {}
    for run in new_runs:
        candidates = by_style.get(run.style) or []
        index = leftovers.get(run.style, 0)
        node = None
        while index < len(candidates):
            candidate = candidates[index]
            index += 1
            if id(candidate) not in used:
                node = candidate
                break
        leftovers[run.style] = index
        if node is None and candidates:
            node = candidates[-1]                       # append to the last one
            node.replace_with(NavigableString(str(node) + run.text))
            continue
        if node is None:
            continue
        used.add(id(node))
        node.replace_with(NavigableString(run.text))

    for run in original_runs:
        if id(run.payload) not in used and run.payload.parent is not None:
            try:
                run.payload.replace_with(NavigableString(""))
            except ValueError:
                pass
