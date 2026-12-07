"""Document handler contract.

Every format follows the same three steps:

    extract()  ->  list[Segment]      text pulled out with inline markup
    apply()                            translated text written back IN PLACE
    save()                             the edited original written out

The "in place" part is the whole point.  Rebuilding a document from extracted
text and re-applying styles loses list numbering, hyperlink targets, field
codes, section setup, merged cells and anything the rebuild code forgot about.
Editing the original leaves all of that untouched by construction - the handler
only ever swaps the characters inside existing runs.
"""
from __future__ import annotations

import abc
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..engine.inline import InlineText, Run

log = logging.getLogger("docs")

ProgressCb = Callable[[float, str], None]


class DocumentError(RuntimeError):
    pass


@dataclass
class Segment:
    """One translatable unit of a document."""

    key: str
    text: str                       # tagged text handed to the model
    kind: str = "body"              # body|heading|list_item|table_cell|header|footer|footnote|image
    inline: InlineText | None = None
    ref: Any = None                 # handler-private back-reference
    context: str = ""
    meta: dict = field(default_factory=dict)


class DocumentHandler(abc.ABC):
    """Base class for format handlers."""

    extensions: tuple[str, ...] = ()
    name = "base"

    def __init__(self, path: str | Path, config=None):
        from ..config import get_config

        self.path = Path(path)
        self.config = config or get_config()
        self.segments: list[Segment] = []
        self.warnings: list[str] = []

    # ---- lifecycle ----
    @abc.abstractmethod
    def load(self) -> None: ...

    @abc.abstractmethod
    def extract(self) -> list[Segment]: ...

    @abc.abstractmethod
    def apply(self, translations: list[str]) -> None: ...

    @abc.abstractmethod
    def save(self, out_path: str | Path) -> Path: ...

    def close(self) -> None:
        return None

    def __enter__(self):
        self.load()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    # ---- helpers shared by handlers ----
    def warn(self, message: str) -> None:
        self.warnings.append(message)
        log.warning("%s: %s", self.path.name, message)

    @staticmethod
    def unpack(segment: Segment, translated: str) -> list[Run]:
        """Translated string -> runs carrying the original styles."""
        from ..engine import inline as inline_mod

        assert segment.inline is not None
        text = translated
        if not inline_mod.tags_match(segment.inline.text, text):
            text = inline_mod.repair(text, segment.inline)
        return inline_mod.unpack(text, segment.inline)


# Target language -> the tag that goes in the file name.  "_translated" said
# nothing about direction, so a folder of round-tripped documents was
# impossible to read at a glance.
LANG_TAG = {"ru": "rus", "en": "eng", "de": "deu", "fr": "fra", "es": "spa", "zh": "zho"}


def output_suffix_for(tgt_lang: str, stamp: bool = True, when=None) -> str:
    """'_20260521_143022_rus' - direction first, collisions impossible.

    The timestamp is what stops a second run from overwriting the first: the
    same document translated twice in a row used to land on the same path.
    """
    tag = LANG_TAG.get((tgt_lang or "").lower()[:2], (tgt_lang or "out").lower()[:3])
    if not stamp:
        return f"_{tag}"
    when = when or datetime.now()
    return f"_{when.strftime('%Y%m%d_%H%M%S')}_{tag}"


def output_path_for(source: Path, out_format: str, suffix: str, out_dir: Path | None = None) -> Path:
    """<source dir>/<name><suffix>.<ext> - alongside the original, per the spec."""
    source = Path(source)
    ext = source.suffix.lower().lstrip(".") if out_format in ("", "same") else out_format.lower()
    directory = Path(out_dir) if out_dir else source.parent
    return directory / f"{source.stem}{suffix}.{ext}"
