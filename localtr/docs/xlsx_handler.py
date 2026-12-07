"""XLSX/XLSM: translated by editing the strings inside the package.

Why not openpyxl
----------------
openpyxl parses a workbook into its own object model and writes a *new* file
from it.  Whatever the model does not cover is gone: charts, embedded images,
pivot tables, slicers, conditional-formatting variants, VBA.  For a translator
whose whole promise is "nothing but the words changes", that is the wrong tool.

An .xlsx is a zip of XML parts.  Nearly all of its text lives in exactly one
of them - ``xl/sharedStrings.xml`` - because Excel de-duplicates cell strings.
So the handler rewrites that part (plus any inline strings a generator may have
emitted) and copies every other entry byte for byte.  Charts, macros and pivot
caches survive because they are never opened.

Shared strings also de-duplicate the translation: a heading repeated in forty
cells is one segment, translated once, and therefore identical in all forty.

Formulas are untouched - they live in ``<f>`` elements, not string parts - so a
sheet keeps calculating after translation.  Cached formula *results* that are
strings live in the sheet and are deliberately left alone: Excel recomputes
them, and translating a cached value would make it disagree with its formula.
"""
from __future__ import annotations

import logging
import re
import shutil
import zipfile
from pathlib import Path

from ..engine.inline import Run, pack
from .base import DocumentError, DocumentHandler, Segment

log = logging.getLogger("docs.xlsx")

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
SHARED = "xl/sharedStrings.xml"
SHEET = re.compile(r"xl/worksheets/sheet\d+\.xml$")

# Parts whose text is worth translating.  Comments and headers/footers are
# separate parts in the package, so they are listed rather than discovered.
COMMENT = re.compile(r"xl/(?:threadedComments/threadedComment\d+|comments\d+)\.xml$")


def _q(tag: str) -> str:
    return f"{{{NS_MAIN}}}{tag}"


class XlsxHandler(DocumentHandler):
    extensions = (".xlsx", ".xlsm")
    name = "xlsx"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self._tree = None            # parsed sharedStrings.xml
        self._parts: dict[str, object] = {}   # other parsed parts, by zip name
        self._items: list[tuple[str, list]] = []   # (part name, [<t> elements])
        self._image_overrides: dict[str, bytes] = {}

    # ------------------------------------------------------------------
    def load(self) -> None:
        try:
            from lxml import etree
        except ImportError as exc:                       # pragma: no cover
            raise DocumentError("lxml is not installed") from exc
        if not zipfile.is_zipfile(self.path):
            raise DocumentError(f"{self.path.name} is not a valid xlsx package")
        self._etree = etree
        with zipfile.ZipFile(self.path) as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names:
                raise DocumentError(f"{self.path.name} is not a workbook")
            for name in names:
                if name == SHARED or SHEET.search(name) or COMMENT.search(name):
                    try:
                        self._parts[name] = etree.fromstring(zf.read(name))
                    except Exception as exc:
                        self.warn(f"cannot parse {name}: {exc}")

    # ------------------------------------------------------------------
    def extract(self) -> list[Segment]:
        self.segments = []
        self._items = []

        for name, root in self._parts.items():
            if name == SHARED:
                groups = self._shared_items(root)
            elif SHEET.search(name):
                groups = self._inline_items(root)
            else:
                groups = self._comment_items(root)
            for elements in groups:
                runs = [Run(text=(el.text or ""), style=None) for el in elements]
                if not any(r.text.strip() for r in runs):
                    continue
                inline = pack(runs)
                if not inline.text.strip():
                    continue
                kind = "table_cell" if name == SHARED or SHEET.search(name) else "body"
                self.segments.append(Segment(
                    key=f"{name}#{len(self._items)}", text=inline.text,
                    kind=kind, inline=inline, ref=len(self._items),
                ))
                self._items.append((name, elements))

        log.info("%s: %d string segments across %d parts",
                 self.path.name, len(self.segments), len(self._parts))
        return self.segments

    def _shared_items(self, root) -> list[list]:
        """One group per <si>; rich text keeps its runs so bold stays bold."""
        groups = []
        for si in root.findall(_q("si")):
            runs = si.findall(f"{_q('r')}/{_q('t')}")
            groups.append(runs if runs else si.findall(_q("t")))
        return groups

    def _inline_items(self, root) -> list[list]:
        """<c t="inlineStr"><is><t>…  - rare, but some generators emit it."""
        groups = []
        for is_el in root.iter(_q("is")):
            runs = is_el.findall(f"{_q('r')}/{_q('t')}")
            groups.append(runs if runs else is_el.findall(_q("t")))
        return groups

    def _comment_items(self, root) -> list[list]:
        groups = []
        for parent in list(root.iter(_q("text"))) + list(root.iter(_q("comment"))):
            runs = parent.findall(f"{_q('r')}/{_q('t')}")
            if runs:
                groups.append(runs)
        return groups

    # ------------------------------------------------------------------
    def apply(self, translations: list[str]) -> None:
        for segment, translated in zip(self.segments, translations):
            _, elements = self._items[segment.ref]
            runs = self.unpack(segment, translated)
            self._write_runs(elements, runs)

    def _write_runs(self, elements: list, runs: list[Run]) -> None:
        """Spread the translation over the original <t> elements.

        Excel preserves leading and trailing spaces only when the element says
        so, hence xml:space - dropping it silently trims a cell's padding.
        """
        texts = [""] * len(elements)
        if len(runs) == len(elements):
            texts = [run.text for run in runs]
        else:
            # The model merged or split runs: everything goes in the first
            # element, the rest are emptied.  Losing the internal bold of one
            # cell beats losing its words.
            texts[0] = "".join(run.text for run in runs)
        for element, text in zip(elements, texts):
            element.text = text
            if text != text.strip():
                element.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    # ------------------------------------------------------------------
    def save(self, out_path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        etree = self._etree

        rewritten = {name: etree.tostring(root, xml_declaration=True,
                                          encoding="UTF-8", standalone=True)
                     for name, root in self._parts.items()}
        try:
            with zipfile.ZipFile(self.path) as src, \
                 zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as dst:
                for item in src.infolist():
                    data = self._image_overrides.get(item.filename)
                    if data is None:
                        data = rewritten.get(item.filename)
                    if data is None:
                        # Copied verbatim: charts, images, macros, pivot caches.
                        data = src.read(item.filename)
                    dst.writestr(item, data)
        except Exception as exc:
            raise DocumentError(f"cannot save {out_path.name}: {exc}") from exc
        return out_path

    # ------------------------------------------------------------------
    def image_blobs(self) -> Iterator[tuple[str, bytes]]:
        """Every embedded raster image part in the workbook package."""
        with zipfile.ZipFile(self.path) as zf:
            for item in zf.infolist():
                name = item.filename.lower()
                if (name.startswith("xl/media/") or "/media/" in name) and any(
                    name.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tiff")
                ):
                    yield item.filename, zf.read(item.filename)

    def replace_image(self, part: str, data: bytes) -> None:
        self._image_overrides[part] = data

    def close(self) -> None:
        self._parts.clear()
        self._items.clear()
        self._image_overrides.clear()


class XlsHandler(XlsxHandler):
    """XLS (97-2003): converted to xlsx, translated, converted back.

    The binary BIFF format has no in-place story at all, so the round trip goes
    through LibreOffice.  It is lossy for exotic features, and the user is told
    so rather than finding out from the result.
    """

    extensions = (".xls",)
    name = "xls"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self._original = Path(path)
        self._converted: Path | None = None

    def load(self) -> None:
        from .convert import office_convert

        self._converted = office_convert(self._original, "xlsx")
        self.path = self._converted
        self.warn("XLS was converted through LibreOffice; check charts and macros")
        super().load()

    def save(self, out_path) -> Path:
        from .convert import office_convert

        out_path = Path(out_path)
        interim = out_path.with_suffix(".xlsx")
        super().save(interim)
        if out_path.suffix.lower() == ".xls":
            produced = office_convert(interim, "xls", out_dir=out_path.parent)
            if produced != out_path:
                shutil.move(str(produced), str(out_path))
            interim.unlink(missing_ok=True)
            return out_path
        return interim
