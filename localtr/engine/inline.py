"""Inline formatting markers.

A paragraph in DOCX (or a text block in PDF) is a sequence of *runs*, each with
its own font/size/colour/weight.  Translating every run separately destroys
quality - the model needs the whole sentence.  So we serialise the paragraph
into a single tagged string::

    Правила <t1>категорирования</t1> объектов<x1/>

ask the model to translate the text while keeping the tags where they belong,
and then split the result back into runs.  The dominant (longest) style stays
untagged, which keeps the markup light and the model reliable.

``<x1/>`` placeholders stand for atomic content that must never be translated
or reordered away: Word field codes, footnote references, images.

Everything here is pure text manipulation - no document library is imported,
which makes it directly unit-testable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Hashable, Iterable

TAG_OPEN = re.compile(r"<t(\d+)>")
TAG_CLOSE = re.compile(r"</t(\d+)>")
TAG_ATOMIC = re.compile(r"<x(\d+)\s*/>")
ANY_TAG = re.compile(r"</?t\d+>|<x\d+\s*/>")


@dataclass
class Run:
    """A piece of text sharing one formatting style."""

    text: str
    style: Hashable = None
    atomic: bool = False        # never translated, carried through verbatim
    payload: Any = None         # handler-specific back-reference (XML element, span dict...)


@dataclass
class InlineText:
    """Result of packing runs into one tagged string."""

    text: str
    styles: dict[int, Hashable] = field(default_factory=dict)
    atomics: dict[int, Run] = field(default_factory=dict)
    default_style: Hashable = None

    @property
    def has_markup(self) -> bool:
        return bool(self.styles or self.atomics)

    def tags(self) -> set[str]:
        return set(ANY_TAG.findall(self.text))


def _merge_adjacent(runs: Iterable[Run]) -> list[Run]:
    merged: list[Run] = []
    for run in runs:
        if not run.atomic and not run.text:
            continue
        if (
            merged
            and not run.atomic
            and not merged[-1].atomic
            and merged[-1].style == run.style
        ):
            merged[-1] = Run(merged[-1].text + run.text, run.style, payload=merged[-1].payload)
        else:
            merged.append(Run(run.text, run.style, run.atomic, run.payload))
    return merged


def pack(runs: Iterable[Run]) -> InlineText:
    """Serialise runs into a tagged string, using the longest style as default."""
    runs = _merge_adjacent(runs)
    if not runs:
        return InlineText(text="")

    weights: dict[Hashable, int] = {}
    for run in runs:
        if not run.atomic:
            weights[run.style] = weights.get(run.style, 0) + len(run.text.strip())
    default_style = max(weights, key=lambda k: weights[k]) if weights else None
    if default_style is not None and isinstance(default_style, tuple) and len(default_style) >= 6:
        default_style = default_style[:5] + (None,) + default_style[6:]

    parts: list[str] = []
    styles: dict[int, Hashable] = {}
    atomics: dict[int, Run] = {}
    style_ids: dict[Hashable, int] = {}
    next_style_id = 1
    next_atomic_id = 1

    for run in runs:
        if run.atomic:
            atomics[next_atomic_id] = run
            parts.append(f"<x{next_atomic_id}/>")
            next_atomic_id += 1
            continue
        if run.style == default_style:
            parts.append(run.text)
            continue
        sid = style_ids.get(run.style)
        if sid is None:
            sid = next_style_id
            style_ids[run.style] = sid
            styles[sid] = run.style
            next_style_id += 1
        # Leading/trailing whitespace outside the tag keeps the markup tidy and
        # stops the model from "helpfully" trimming inside it.
        lead = run.text[: len(run.text) - len(run.text.lstrip())]
        trail = run.text[len(run.text.rstrip()) :]
        core = run.text.strip()
        if core:
            parts.append(f"{lead}<t{sid}>{core}</t{sid}>{trail}")
        else:
            parts.append(run.text)

    return InlineText(
        text="".join(parts), styles=styles, atomics=atomics, default_style=default_style
    )


def strip_tags(text: str) -> str:
    """Plain text with every marker removed (used for length checks and caching)."""
    return ANY_TAG.sub("", text)


def tags_match(source: str, target: str) -> bool:
    """True when the translation kept exactly the markers it was given."""
    return _tag_multiset(source) == _tag_multiset(target)


def _tag_multiset(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for tag in ANY_TAG.findall(text):
        counts[tag] = counts.get(tag, 0) + 1
    return counts


def describe_mismatch(source: str, target: str) -> str:
    src, tgt = _tag_multiset(source), _tag_multiset(target)
    missing = {t: n - tgt.get(t, 0) for t, n in src.items() if n > tgt.get(t, 0)}
    extra = {t: n - src.get(t, 0) for t, n in tgt.items() if n > src.get(t, 0)}
    bits = []
    if missing:
        bits.append(f"missing={missing}")
    if extra:
        bits.append(f"extra={extra}")
    return ", ".join(bits) or "ok"


def repair(text: str, inline: InlineText) -> str:
    """Best-effort fix of a translation whose markers came back damaged.

    Drops unknown tags, closes unclosed ones at the end of the string and
    re-appends atomic placeholders the model swallowed, so that ``unpack``
    never loses content even when the model misbehaves.
    """
    known_styles = set(inline.styles)
    known_atomics = set(inline.atomics)

    def _drop_unknown(match: re.Match) -> str:
        tag = match.group(0)
        m = TAG_ATOMIC.fullmatch(tag)
        if m:
            return tag if int(m.group(1)) in known_atomics else ""
        m = TAG_OPEN.fullmatch(tag) or TAG_CLOSE.fullmatch(tag)
        if m:
            return tag if int(m.group(1)) in known_styles else ""
        return ""

    text = ANY_TAG.sub(_drop_unknown, text)

    for sid in sorted(known_styles):
        opens = len(re.findall(rf"<t{sid}>", text))
        closes = len(re.findall(rf"</t{sid}>", text))
        if opens and not closes:
            orig_match = re.search(rf"<t{sid}>(.*?)</t{sid}>", inline.text)
            orig_words = len(orig_match.group(1).split()) if orig_match else 2
            max_words = max(1, min(10, orig_words + 2))
            m = re.search(rf"<t{sid}>((?:[^\s<>]+\s*){{1,{max_words}}})", text)
            if m:
                end_pos = m.end()
                text = text[:end_pos] + f"</t{sid}>" + text[end_pos:]
            else:
                text += f"</t{sid}>"
        elif closes and not opens:
            text = f"<t{sid}>" + text
        elif opens > closes:
            text += f"</t{sid}>" * (opens - closes)

    for aid in sorted(known_atomics):
        if f"<x{aid}/>" not in text:
            text += f"<x{aid}/>"
    return text


def unpack(translated: str, inline: InlineText) -> list[Run]:
    """Split a tagged translation back into runs carrying the original styles."""
    if not inline.has_markup:
        return [Run(translated, inline.default_style)]

    runs: list[Run] = []
    stack: list[int] = []
    pos = 0
    buf: list[str] = []

    def flush() -> None:
        if buf:
            style = inline.styles[stack[-1]] if stack else inline.default_style
            runs.append(Run("".join(buf), style))
            buf.clear()

    for match in ANY_TAG.finditer(translated):
        buf.append(translated[pos : match.start()])
        pos = match.end()
        tag = match.group(0)

        atomic = TAG_ATOMIC.fullmatch(tag)
        if atomic:
            flush()
            source_run = inline.atomics.get(int(atomic.group(1)))
            if source_run is not None:
                runs.append(Run(source_run.text, source_run.style, True, source_run.payload))
            continue

        opening = TAG_OPEN.fullmatch(tag)
        if opening:
            flush()
            stack.append(int(opening.group(1)))
            continue

        closing = TAG_CLOSE.fullmatch(tag)
        if closing:
            flush()
            sid = int(closing.group(1))
            if sid in stack:                       # tolerate crossed nesting
                stack.remove(sid)
            continue

    buf.append(translated[pos:])
    flush()
    return [r for r in runs if r.text or r.atomic]
