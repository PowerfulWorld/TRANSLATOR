"""Deterministic stand-in for the real model.

Used by the test suite and by the GUI's "no model loaded" demo mode.  It
transliterates instead of translating, which is deterministic, obviously
non-source at a glance, and - because "щ" becomes "shch" - changes the length of
the text, so layout reflow and box-fitting logic get properly exercised.
Markup tags are stepped over untouched, so tag-integrity tests are meaningful.
"""
from __future__ import annotations

import json
import re

from ..inline import ANY_TAG
from ..prompt import TEXT_CLOSE, TEXT_OPEN
from .base import Backend, GenerationParams

RU2EN = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e",
    "ю": "yu", "я": "ya",
}
EN2RU = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х",
    "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н", "o": "о", "p": "п",
    "q": "к", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в", "w": "в", "x": "кс",
    "y": "й", "z": "з",
}
_GLOSSARY_PLACEHOLDER = re.compile(r"<g\d+\s*/>")


def _translit(text: str, table: dict[str, str]) -> str:
    out: list[str] = []
    for ch in text:
        low = ch.lower()
        repl = table.get(low)
        if repl is None:
            out.append(ch)
        elif ch.isupper():
            out.append(repl.capitalize() if repl else "")
        else:
            out.append(repl)
    return "".join(out)


def transliterate(text: str, to_lang: str) -> str:
    """Transliterate everything outside markup tags."""
    table = RU2EN if to_lang == "en" else EN2RU
    out: list[str] = []
    pos = 0
    for match in ANY_TAG.finditer(text):
        out.append(_translit(text[pos : match.start()], table))
        out.append(match.group(0))
        pos = match.end()
    out.append(_translit(text[pos:], table))
    return "".join(out)


class MockBackend(Backend):
    name = "mock"

    def __init__(self) -> None:
        self._loaded = False
        self.calls = 0

    def load(self, **kwargs) -> None:
        self._loaded = True

    def unload(self) -> None:
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def info(self) -> dict:
        return {"backend": self.name, "loaded": self._loaded, "model": "mock/translit",
                "n_ctx": self.context_size, "calls": self.calls}

    def complete(self, messages: list[dict], params: GenerationParams) -> str:
        self.calls += 1
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")

        if system.startswith("You are a bilingual terminology assistant"):
            return self._alternatives(user)
        if system.startswith("You rewrite one sentence"):
            return self._refine(user)

        target = "ru" if " to Russian" in system else "en"
        body = self._extract(user)
        # placeholders are restored by the caller; leave them alone
        pieces = _GLOSSARY_PLACEHOLDER.split(body)
        markers = _GLOSSARY_PLACEHOLDER.findall(body)
        out = []
        for i, piece in enumerate(pieces):
            out.append(transliterate(piece, target))
            if i < len(markers):
                out.append(markers[i])
        return "".join(out)

    @staticmethod
    def _extract(user: str) -> str:
        if TEXT_OPEN in user:
            body = user.split(TEXT_OPEN, 1)[1]
            if TEXT_CLOSE in body:
                body = body.split(TEXT_CLOSE, 1)[0]
            return body.strip("\n")
        return user

    @staticmethod
    def _alternatives(user: str) -> str:
        match = re.search(r"Selected fragment: (.*)", user)
        base = (match.group(1).strip() if match else "term")
        return json.dumps([base, f"{base} (var. 2)", f"alternative {base}"], ensure_ascii=False)

    @staticmethod
    def _refine(user: str) -> str:
        current = re.search(r"Current translation: (.*)", user)
        pair = re.search(r'Replace the fragment "(.*?)" with "(.*?)"', user)
        text = current.group(1).strip() if current else ""
        if pair:
            text = text.replace(pair.group(1), pair.group(2))
        return text
