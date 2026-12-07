"""Plain-text handler.

Blank-line separated blocks are translated as units, so the paragraph structure,
indentation and line breaks of the source survive.  The file's encoding and
line ending style are detected and reproduced.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from ..engine.inline import Run, pack
from .base import DocumentHandler, Segment

log = logging.getLogger("docs.txt")

ENCODINGS = ("utf-8-sig", "utf-8", "cp1251", "cp1252", "koi8-r", "latin-1")


class TextHandler(DocumentHandler):
    extensions = (".txt", ".text", ".md", ".csv")
    name = "txt"

    def __init__(self, path, config=None):
        super().__init__(path, config)
        self.blocks: list[str] = []
        self.encoding = "utf-8"
        self.newline = "\n"

    def load(self) -> None:
        raw = self.path.read_bytes()
        for encoding in ENCODINGS:
            try:
                text = raw.decode(encoding)
                self.encoding = "utf-8" if encoding == "utf-8-sig" else encoding
                break
            except UnicodeDecodeError:
                continue
        else:                                     # pragma: no cover - latin-1 never fails
            text = raw.decode("utf-8", errors="replace")

        self.newline = "\r\n" if "\r\n" in text else "\n"
        text = text.replace("\r\n", "\n")
        # keep the separators so the file can be rebuilt exactly
        self.blocks = re.split(r"(\n\s*\n)", text)

    def extract(self) -> list[Segment]:
        self.segments = []
        for index, block in enumerate(self.blocks):
            if not block.strip() or re.fullmatch(r"\n\s*\n", block):
                continue
            inline = pack([Run(block, "text")])
            self.segments.append(Segment(
                key=f"b{index}", text=inline.text, kind="body", inline=inline, ref=index,
            ))
        return self.segments

    def apply(self, translations: list[str]) -> None:
        for segment, translated in zip(self.segments, translations):
            self.blocks[segment.ref] = translated

    def save(self, out_path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(self.blocks)
        if self.newline != "\n":
            text = text.replace("\n", self.newline)
        # newline="" - the line endings are already exactly what we want, and
        # Python's text mode would translate them a second time on Windows
        with open(out_path, "w", encoding=self.encoding, errors="replace", newline="") as fh:
            fh.write(text)
        return out_path

    def plain_text(self) -> str:
        return "".join(self.blocks)
