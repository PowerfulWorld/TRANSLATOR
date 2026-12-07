"""Sentence splitting and chunking for long texts.

Design note - why not overlapping chunks
----------------------------------------
The classic "10 % overlap + de-duplicate on join" recipe comes from retrieval,
and it actively hurts translation: the same sentence translated inside two
different chunks comes back worded differently, so the join can neither match
nor drop it reliably.

Instead the previous sentences are handed to the model as *context that must
not be translated*.  The model gets the same continuity, while the chunks
themselves stay disjoint, so joining is exact concatenation with no guessing.

``split_sentences`` is loss-free: ``"".join(split_sentences(t)) == t``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Abbreviations after which a full stop does NOT end a sentence.
RU_ABBREV = {
    "г", "гг", "гр", "ст", "стст", "п", "пп", "подп", "абз", "ч", "чч", "разд",
    "гл", "прил", "прим", "изм", "доп", "утв", "ред", "см", "ср", "рис", "табл",
    "стр", "с", "руб", "коп", "тыс", "млн", "млрд", "трлн", "им", "акад", "проф",
    "доц", "канд", "д-р", "гос", "обл", "респ", "р-н", "ул", "пер", "пр-т", "д",
    "корп", "кв", "оф", "тел", "факс", "эл", "др", "пр", "т", "е", "к", "н", "э",
    "мин", "сек", "ч", "шт", "экз", "куб", "кв", "мм", "см", "км", "кг", "мкм",
}
EN_ABBREV = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "ave", "inc", "ltd", "co",
    "corp", "dept", "est", "etc", "eg", "ie", "vs", "no", "nos", "art", "sec",
    "fig", "figs", "tab", "vol", "ed", "eds", "pp", "p", "ca", "cf", "approx",
    "min", "max", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept",
    "oct", "nov", "dec", "u.s", "u.k",
}
ABBREV = RU_ABBREV | EN_ABBREV

# Abbreviations that *usually* sit mid-sentence but legitimately end one:
# "...от 8 февраля 2018 г. Изменения внесены..." ends a sentence, while
# "...от 13 апреля 2019 г. N 452" does not.  A split is allowed only when a
# normal capitalised word follows - not a bare "N", "№" or a digit.
WEAK_ABBREV = {"г", "гг", "руб", "коп", "тыс", "млн", "млрд", "трлн", "шт", "экз", "чел"}
_REAL_WORD_AFTER = re.compile(r"^[А-ЯЁA-Z][а-яёa-zа-я]{2,}")

# Candidate boundary: terminator(s), optional closing quote/bracket, whitespace.
_BOUNDARY = re.compile(r"([.!?…]+[\"'»“”)\]]*)(\s+)")
_WORD_BEFORE = re.compile(r"([\w\-]+)[\"'»“”)\]]*$", re.UNICODE)
_ONLY_DIGITS = re.compile(r"^\d+$")


def _is_real_boundary(text: str, term_end: int, next_start: int) -> bool:
    """Decide whether the terminator ending at ``term_end`` closes a sentence."""
    head = text[:term_end]
    terminator = head[-1:]

    if terminator in "!?…":
        return True

    # what precedes the full stop
    match = _WORD_BEFORE.search(head[:-1])
    if match:
        word = match.group(1)
        low = word.lower().strip("-")
        if low in WEAK_ABBREV:
            return bool(_REAL_WORD_AFTER.match(text[next_start:]))
        if low in ABBREV:
            return False
        if len(word) == 1 and word.isalpha() and word[0].isupper():
            return False                      # initials: "Д. Медведев"
        if _ONLY_DIGITS.fullmatch(word):
            # "1. Утвердить", "п. 2." - numbering, not a sentence end
            line_start = head.rfind("\n") + 1
            if not head[line_start : match.start()].strip():
                return False

    nxt = text[next_start : next_start + 2]
    if not nxt:
        return True
    first = nxt[0]
    if first.islower():
        return False                          # sentence clearly continues
    return True


def split_sentences(text: str) -> list[str]:
    """Split into sentences, keeping every character (whitespace included)."""
    if not text:
        return []
    out: list[str] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        term_end = match.end(1)
        next_start = match.end(2)
        if _is_real_boundary(text, term_end, next_start):
            out.append(text[start:next_start])
            start = next_start
    # hard breaks: a blank line always ends a sentence
    if start < len(text):
        out.append(text[start:])

    refined: list[str] = []
    for piece in out:
        parts = re.split(r"(\n{2,})", piece)
        buf = ""
        for part in parts:
            buf += part
            if re.fullmatch(r"\n{2,}", part):
                refined.append(buf)
                buf = ""
        if buf:
            refined.append(buf)
    return [p for p in refined if p]


def estimate_tokens(text: str) -> int:
    """Cheap tokeniser-free estimate.

    Modern BPE vocabularies need roughly one token per 3 Cyrillic characters and
    one per 4 Latin characters.  Good enough for chunk sizing; the real budget is
    re-checked against the model context before a request goes out.
    """
    if not text:
        return 0
    cyr = sum(1 for ch in text if "Ѐ" <= ch <= "ӿ")
    ratio = 3.0 if cyr * 2 > len(text) else 4.0
    return max(1, int(len(text) / ratio) + 1)


@dataclass
class Chunk:
    index: int
    text: str                      # translated as-is; concatenation rebuilds the source
    context: str = ""              # preceding sentences, for continuity only
    sentences: list[str] = field(default_factory=list)

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


def build_chunks(
    text: str,
    target_tokens: int = 500,
    max_tokens: int = 900,
    context_sentences: int = 2,
) -> list[Chunk]:
    """Group sentences into chunks of ~``target_tokens`` with a context prefix."""
    sentences = split_sentences(text)
    if not sentences:
        return []

    groups: list[list[str]] = []
    current: list[str] = []
    current_tokens = 0
    for sentence in sentences:
        tokens = estimate_tokens(sentence)
        if current and current_tokens + tokens > target_tokens:
            groups.append(current)
            current, current_tokens = [], 0
        if tokens > max_tokens and not current:
            groups.extend([[part] for part in _split_oversized(sentence, target_tokens)])
            continue
        current.append(sentence)
        current_tokens += tokens
    if current:
        groups.append(current)

    chunks: list[Chunk] = []
    flat: list[str] = [s for g in groups for s in g]
    consumed = 0
    for index, group in enumerate(groups):
        context = ""
        if context_sentences > 0 and consumed > 0:
            context = "".join(flat[max(0, consumed - context_sentences) : consumed]).strip()
        chunks.append(Chunk(index=index, text="".join(group), context=context, sentences=group))
        consumed += len(group)
    return chunks


def _split_oversized(sentence: str, target_tokens: int) -> list[str]:
    """Break a single monstrous sentence on clause punctuation, then on words."""
    parts = re.split(r"(?<=[;:,])(\s+)", sentence)
    merged: list[str] = []
    buf = ""
    for part in parts:
        buf += part
        if estimate_tokens(buf) >= target_tokens:
            merged.append(buf)
            buf = ""
    if buf:
        merged.append(buf)
    if len(merged) > 1:
        return merged

    words = re.split(r"(\s+)", sentence)
    merged, buf = [], ""
    for word in words:
        buf += word
        if estimate_tokens(buf) >= target_tokens:
            merged.append(buf)
            buf = ""
    if buf:
        merged.append(buf)
    return merged or [sentence]


def join_chunks(parts: list[str]) -> str:
    """Chunks are disjoint, so joining is plain concatenation with tidy spacing."""
    out = ""
    for part in parts:
        if out and not out[-1].isspace() and part and not part[0].isspace():
            out += " "
        out += part
    return out
