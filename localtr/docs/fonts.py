"""Output fonts for regenerated PDF text.

The fonts embedded in a source PDF are usually subsets containing only the
glyphs that document uses - a Cyrillic subset has no Latin letters, so writing
an English translation with it produces blanks.  Translated text is therefore
drawn with bundled Liberation faces, which are metric-compatible with Times New
Roman / Arial / Courier New and cover Latin and Cyrillic in one file, so line
breaks land where they did before.
"""
from __future__ import annotations

import functools
import logging
import re
from pathlib import Path

log = logging.getLogger("docs.fonts")

FONT_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "fonts"

FAMILIES = {
    "serif": "LiberationSerif",
    "sans": "LiberationSans",
    "mono": "LiberationMono",
}
STYLES = {
    (False, False): "Regular",
    (True, False): "Bold",
    (False, True): "Italic",
    (True, True): "BoldItalic",
}

_SERIF_HINTS = ("times", "serif", "roman", "georgia", "garamond", "book", "minion",
                "cambria", "pt serif", "liberationserif")
_MONO_HINTS = ("courier", "mono", "consol", "menlo")


def classify_family(font_name: str) -> str:
    """Map an arbitrary PDF/Word font name onto serif / sans / mono."""
    low = (font_name or "").lower()
    if any(hint in low for hint in _MONO_HINTS):
        return "mono"
    if any(hint in low for hint in _SERIF_HINTS):
        return "serif"
    return "sans"


def style_flags(font_name: str, flags: int = 0) -> tuple[bool, bool]:
    """(bold, italic) from a PDF span's font name and PyMuPDF flags."""
    low = (font_name or "").lower()
    bold = bool(flags & 2 ** 4) or "bold" in low or "black" in low or "heavy" in low
    italic = bool(flags & 2 ** 1) or "italic" in low or "oblique" in low
    return bold, italic


def font_file(family: str, bold: bool, italic: bool) -> Path:
    base = FAMILIES.get(family, FAMILIES["serif"])
    return FONT_DIR / f"{base}-{STYLES[(bold, italic)]}.ttf"


def available() -> bool:
    return font_file("serif", False, False).exists()


CSS_ALIASES = {
    ("serif", False, False): "ltser", ("serif", True, False): "ltserb",
    ("serif", False, True): "ltseri", ("serif", True, True): "ltserbi",
    ("sans", False, False): "ltsan", ("sans", True, False): "ltsanb",
    ("sans", False, True): "ltsani", ("sans", True, True): "ltsanbi",
    ("mono", False, False): "ltmon", ("mono", True, False): "ltmonb",
    ("mono", False, True): "ltmoni", ("mono", True, True): "ltmonbi",
}


def css_family(family: str, bold: bool, italic: bool) -> str:
    return CSS_ALIASES[(family, bold, italic)]


@functools.lru_cache(maxsize=1)
def html_archive():
    """(Archive, CSS) pair registering every bundled face for insert_htmlbox."""
    import pymupdf

    if not available():
        raise FileNotFoundError(
            f"bundled fonts are missing from {FONT_DIR}; see docs/INSTALL.md"
        )
    archive = pymupdf.Archive()
    rules: list[str] = []
    for (family, bold, italic), alias in CSS_ALIASES.items():
        path = font_file(family, bold, italic)
        if not path.exists():
            continue
        archive.add(path.read_bytes(), path.name)
        rules.append(
            f"@font-face {{font-family: {alias}; src: url({path.name});}}"
        )
    css = "\n".join(rules)
    return archive, css


@functools.lru_cache(maxsize=32)
def measure_font(family: str, bold: bool, italic: bool):
    """A pymupdf.Font for width measurements (box fitting)."""
    import pymupdf

    return pymupdf.Font(fontfile=str(font_file(family, bold, italic)))


def text_width(text: str, family: str, bold: bool, italic: bool, size: float) -> float:
    try:
        return measure_font(family, bold, italic).text_length(text, fontsize=size)
    except Exception:
        return len(text) * size * 0.5


_TAG = re.compile(r"<[^>]+>")


def escape_html(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
