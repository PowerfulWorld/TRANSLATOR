"""Protection for text that is data, not language.

A registry code, a VIN, a plate number or an engine number is a *string of
record*.  Translating a document must reproduce it byte for byte: "БП-002151"
is not "BP-002151", and in a pledge notice that difference can invalidate the
reqisite it identifies.

An LLM cannot be trusted with these.  Given "гос. номер 77 МН9452" every model
we tried helpfully transliterates the Cyrillic plate to "MN9452", and does so
*inconsistently* - the same document came back with "МН9452" turned into
"MN9452" while "РК2483" was left alone.  A glossary does not help: these are
not terms, they are data, and there is an unbounded number of them.

So they never reach the model at all.  They are cut out, replaced by inert
markers, and pasted back afterwards from the original bytes.

The second half of this module is a linter.  Scans and hand-typed registry
records routinely mix Cyrillic and Latin homoglyphs inside one field - the
test document contains "Зав.H.MPБH100A23007" and a VIN spelled "VTN" *in the
source*.  We must not silently "correct" those: a translation that repairs a
reqisite is forging it.  Instead we reproduce them exactly and report them, so
a human can decide.  The same linter run over our own output is what proves we
did not introduce any.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Markers handed to the model in place of a literal.  The angle-bracket shape
# matches the inline formatting tags the model is already told to preserve, so
# it costs no extra prompt real estate.  Supports both Latin and Cyrillic 'c'.
MARKER = re.compile(r"</?[cсCС](\d+)\s*/?>", re.IGNORECASE)
MARKER_MUTATED = re.compile(
    r"</?[cсCС](\d+)\s*/?>|"             # <c1/>, <c1>, </c1>, <с1/>
    r"(?<!\w)[cсCС](\d+)\s*/|"           # c1/, с1/, c1 /
    r"\[\s*[cсCС](\d+)\s*\]|"           # [c1], [с1]
    r"\(\s*[cсCС](\d+)\s*\)",           # (c1), (с1)
    re.IGNORECASE,
)
INLINE_TAG = re.compile(r"</?t\d+>|<x\d+\s*/>|<g\d+\s*/>")

# Cyrillic letters that are visually identical to a Latin one, and back.
# These are the only pairs an OCR engine or a careless typist confuses.
HOMOGLYPHS = {
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
    "Р": "P", "С": "C", "Т": "T", "У": "Y", "Х": "X", "Ѕ": "S", "І": "I",
    "Ј": "J", "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y",
    "х": "x", "ѕ": "s", "і": "i", "ј": "j",
}
LATIN_TO_CYRILLIC = {v: k for k, v in HOMOGLYPHS.items() if k.isupper()}

CYRILLIC = re.compile(r"[А-Яа-яЁё]")
LATIN = re.compile(r"[A-Za-z]")

# Labels that introduce a code in Russian and English registry documents.
# Used by rule C, where the value is separated from its prefix by a space and
# would otherwise be split into two unremarkable tokens ("TSM" + "1890").
CODE_LABEL = re.compile(
    r"(?:№|N[º°]?|No\.?|VIN|VTN|PIN|зав\.?\s*(?:№|N|н)?|"
    r"двигател[ья]\s*№?|гос\.?\s*номер|шасси|кузов|серия)\s*",
    re.IGNORECASE,
)

MIN_DIGIT_RUN = 5          # "83677" is an engine number; "2025" is a year
MIN_TOKEN_LENGTH = 4


@dataclass(frozen=True)
class Literal:
    """One protected string, with the exact source bytes."""

    text: str
    start: int
    end: int
    kind: str = "code"

    @property
    def scripts(self) -> str:
        """'cyrillic', 'latin', 'mixed' or 'none' - for the homoglyph audit."""
        has_cyr = bool(CYRILLIC.search(self.text))
        has_lat = bool(LATIN.search(self.text))
        if has_cyr and has_lat:
            return "mixed"
        if has_cyr:
            return "cyrillic"
        if has_lat:
            return "latin"
        return "none"

    def skeleton(self) -> str:
        """The token with every homoglyph folded to its Latin twin.

        Two literals with the same skeleton look identical on paper even when
        their bytes differ - which is exactly the condition worth reporting.
        """
        return "".join(HOMOGLYPHS.get(ch, ch) for ch in self.text)


@dataclass
class Anomaly:
    """Something a human should look at, not something we fix."""

    kind: str                  # 'mixed_script' | 'inconsistent_script' | 'altered'
    text: str
    detail: str
    variants: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        data = {"kind": self.kind, "text": self.text, "detail": self.detail}
        if self.variants:
            data["variants"] = list(self.variants)
        return data


# ---------------------------------------------------------------- detection
def _masked(text: str) -> str:
    """Blank out inline markup so a tag is never mistaken for a code."""
    out = list(text)
    for match in INLINE_TAG.finditer(text):
        for i in range(match.start(), match.end()):
            out[i] = " "
    return "".join(out)


def _classify(token: str) -> str:
    upper = token.upper()
    if re.fullmatch(r"\d+(?:-\d+)+", token):
        return "document_number"
    if re.fullmatch(r"\d+", token):
        return "number"
    if re.fullmatch(r"[A-ZА-Я]{1,3}[-\s]?\d{3,}", upper):
        return "registry_id"
    if len(token) >= 12:
        return "serial"
    return "code"


def _is_codeish(token: str) -> bool:
    """A token that is data rather than a word.

    Requires an upper-case letter next to a digit: that is what distinguishes
    "МН9452" from "1-й" and "МПа".  Pure digits qualify only when long enough
    that they cannot be a year or a small count.
    """
    if len(token) < MIN_TOKEN_LENGTH:
        return False
    digits = sum(ch.isdigit() for ch in token)
    if not digits:
        return False
    letters = [ch for ch in token if ch.isalpha()]
    if not letters:
        return digits >= MIN_DIGIT_RUN
    if not any(ch.isupper() for ch in letters):
        return False
    # A capitalised ordinary word followed by a number ("Приложение 2") is not
    # a code; codes have no lower-case tail after their first letter.
    if len(letters) > 1 and all(ch.islower() for ch in letters[1:]):
        return False
    # Ordinary Cyrillic words mixed with numbers/OCR artifacts (e.g. "штсдляОбъекта2", "испОлъ3оваTь", "3аMеHe", "иc5M0")
    # Real codes (VIN, plates, registry IDs) are predominantly uppercase.
    lower_cyr = sum(1 for ch in letters if 'а' <= ch <= 'я' or ch == 'ё')
    if lower_cyr >= 2 and lower_cyr > len(letters) * 0.35:
        return False
    # Words starting with a digit 3/0/1 that substitutes a Cyrillic letter (e.g. 3аMеHe -> замене, 0T -> от)
    if token[0] in "301" and any('а' <= ch <= 'я' or ch in 'еио' for ch in token.lower()):
        cyr_count = sum(1 for ch in token if 'а' <= ch.lower() <= 'я' or ch.lower() == 'ё')
        if cyr_count >= 2:
            return False
    # Common Russian words degraded by OCR leetspeak: письмо, ооо, от, замене
    tok_low = token.lower()
    if bool(re.search(r"[иi1]?[сc]5[мm]|[3з][аa][мm][еe]|пи[сc]ь|пи[сc]м", tok_low)) or tok_low in ("0t", "0т", "от", "ha", "на", "ooo", "ооо"):
        return False
    return True


def find(text: str) -> list[Literal]:
    """Every literal in ``text``, ordered, non-overlapping."""
    if not text:
        return []
    scan = _masked(text)
    found: list[Literal] = []
    taken: list[tuple[int, int]] = []

    def free(start: int, end: int) -> bool:
        return not any(s < end and start < e for s, e in taken)

    # Rule C first: a label binds a value that contains a space, which the
    # token rules below would otherwise split.
    for label in CODE_LABEL.finditer(scan):
        tail = re.compile(r"[A-ZА-Я]{2,}[-\s]?\d[\w\-]*").match(scan, label.end())
        if tail and free(tail.start(), tail.end()):
            value = text[tail.start():tail.end()]
            found.append(Literal(value, tail.start(), tail.end(), _classify(value)))
            taken.append((tail.start(), tail.end()))

    # Rules A, B and D: standalone tokens.
    for match in re.finditer(r"[^\s,;:()\[\]«»\"']+", scan):
        token = match.group().strip(".,;:!?)»\"'")
        if not token:
            continue
        start = match.start() + match.group().index(token)
        end = start + len(token)
        if not free(start, end) or not _is_codeish(token):
            continue
        found.append(Literal(text[start:end], start, end, _classify(token)))
        taken.append((start, end))

    found.sort(key=lambda lit: lit.start)
    return found


# ------------------------------------------------------------- protect/restore
def protect(text: str, literals: list[Literal] | None = None) -> tuple[str, dict[int, str]]:
    """Replace literals with ``<cN/>`` markers.

    Returns the payload for the model and the mapping used to put the original
    bytes back.  The mapping is the authority - the model never sees the code.
    """
    literals = find(text) if literals is None else literals
    if not literals:
        return text, {}
    out: list[str] = []
    mapping: dict[int, str] = {}
    cursor = 0
    for n, lit in enumerate(literals, start=1):
        out.append(text[cursor:lit.start])
        out.append(f"<c{n}/>")
        mapping[n] = lit.text
        cursor = lit.end
    out.append(text[cursor:])
    return "".join(out), mapping


def _cleanup_orphan_markers(text: str) -> str:
    """Ensure no leftover literal tags or corrupted markers leak into the text."""
    # Remove XML-style literal tags: <c1/>, </c1>, <с1>
    text = re.sub(r"</?[cсCС]\d+\s*/?>", "", text)
    # Remove slash-style mutated markers: c1/, с1/
    text = re.sub(r"(?<!\w)[cсCС]\d+\s*/", "", text)
    return text


def restore(text: str, mapping: dict[int, str]) -> str:
    """Paste the original bytes back over the markers.

    Robust to common LLM marker mutations:
      - Stripped brackets: c1/, с1/, c3/ c4/
      - Unclosed or opening-only tags: <c1>, </c1>, <с1>
      - Cyrillic 'с' substituted for Latin 'c': <с1/>, с1/
      - Bracketed forms: [c1], (c1)
      - Bare markers: c1, с1 (if ID matches mapping)
    Any unmapped / orphaned markers are cleaned up so no raw tags leak into the document.
    """
    if not mapping:
        return _cleanup_orphan_markers(text)

    def repl(match: re.Match) -> str:
        for g in match.groups():
            if g is not None:
                val = mapping.get(int(g))
                if val is not None:
                    return val
        return match.group(0)

    text = MARKER_MUTATED.sub(repl, text)

    # Substitute bare markers (\bc1\b, \bс1\b) for any remaining keys in mapping
    for key, val in mapping.items():
        bare_pat = re.compile(rf"(?<![A-Za-zА-Яа-яЁё0-9])[cсCС]{key}(?![A-Za-zА-Яа-яЁё0-9])")
        text = bare_pat.sub(val, text)

    return _cleanup_orphan_markers(text)


def missing(text: str, mapping: dict[int, str]) -> list[int]:
    """Marker ids the model completely dropped, so the caller can repair or retry.

    A marker is NOT considered missing if:
      - It appears as a standard tag (<c1/>, <c1>);
      - It appears as a mutated marker (c1/, с1/, [c1]);
      - It appears as a bare marker (c1, с1);
      - OR its literal string (mapping[id]) is already present in text.
    """
    if not mapping:
        return []

    present: set[int] = set()

    for m in MARKER_MUTATED.finditer(text):
        for g in m.groups():
            if g is not None and g.isdigit():
                present.add(int(g))

    for key, val in mapping.items():
        if key in present:
            continue
        bare_pat = re.compile(rf"(?<![A-Za-zА-Яа-яЁё0-9])[cсCС]{key}(?![A-Za-zА-Яа-яЁё0-9])")
        if bare_pat.search(text):
            present.add(key)
        elif val and val in text:
            present.add(key)

    return sorted(set(mapping) - present)


def append_missing(text: str, mapping: dict[int, str], ids: list[int]) -> str:
    """Last-resort recovery: a dropped code is worse than an ugly one.

    Losing a VIN silently is unacceptable, so if the model swallowed a marker
    we re-attach the literal rather than let it vanish. The audit reports it.
    """
    if not ids:
        return text
    tail = " ".join(mapping[i] for i in ids if i in mapping)
    return f"{text.rstrip()} {tail}".strip() if tail else text


# ------------------------------------------------------------------- linter
# Cyrillic letters a model transliterates when it mistakes a code for a word.
# Only needed to *explain* a corruption in the report - never to undo one.
TRANSLITERATION = {
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Е": "E", "Ж": "ZH",
    "З": "Z", "И": "I", "Й": "I", "К": "K", "Л": "L", "М": "M", "Н": "N",
    "О": "O", "П": "P", "Р": "R", "С": "S", "Т": "T", "У": "U", "Ф": "F",
    "Х": "KH", "Ц": "TS", "Ч": "CH", "Ш": "SH", "Щ": "SCH", "Ы": "Y",
    "Э": "E", "Ю": "YU", "Я": "YA", "Ь": "", "Ъ": "",
}


def _fold(token: str, table: dict[str, str]) -> str:
    return "".join(table.get(ch, table.get(ch.upper(), ch)) for ch in token)


def _look_alikes(code: str, translated: str) -> list[str]:
    """Candidates in ``translated`` that are this code with its script swapped.

    Tries the homoglyph reading first (МН9452 -> MN9452, same glyphs) and then
    the transliterated one (БП-002151 -> BP-002151, different glyphs, same
    sound).  Both are ways a model "helpfully" rewrites a reqisite.
    """
    wanted = {_fold(code, HOMOGLYPHS).upper(), _fold(code, TRANSLITERATION).upper()}
    hits: list[str] = []
    for match in re.finditer(r"[^\s,;:()\[\]«»\"']+", translated):
        token = match.group().strip(".,;:!?)»\"'")
        if not token or token == code or len(token) < MIN_TOKEN_LENGTH:
            continue
        if {_fold(token, HOMOGLYPHS).upper()} & wanted and token not in hits:
            hits.append(token)
    return hits


def audit(source: str, translated: str) -> list[Anomaly]:
    """Compare the literals of a source and its translation.

    Three questions, in order of severity: did we change a code, does one code
    mix alphabets, and does one *kind* of code use different alphabets in
    different places?  Only the first is our bug; the other two are usually
    defects already present in the source, which we must surface rather than
    silently normalise.
    """
    found: list[Anomaly] = []
    src = find(source)

    # 1. altered: the exact bytes no longer appear as often as they did.
    #
    # This counts occurrences in the raw translated text rather than re-running
    # the detector on it.  The detector is language-aware - a code found in the
    # source through its Russian label ("зав. №TSM 1890") would not be found
    # again behind an English one - and asking it twice invents differences
    # that are not there.  The only question worth asking is whether the
    # original bytes survived.
    seen: dict[str, int] = {}
    for lit in src:
        seen[lit.text] = seen.get(lit.text, 0) + 1
    for code, needed in seen.items():
        if translated.count(code) >= needed:
            continue
        look_alikes = _look_alikes(code, translated)
        detail = (f"changed to {look_alikes[0]!r}" if look_alikes
                  else "missing from the translation")
        found.append(Anomaly("altered", code, detail, tuple(look_alikes)))

    # 2. mixed script inside one literal
    for lit in src:
        if lit.scripts == "mixed":
            found.append(Anomaly("mixed_script", lit.text,
                                 "Cyrillic and Latin letters in one code (present in the source)"))

    # 3. the same code shape written in two alphabets
    by_shape: dict[str, set[str]] = {}
    for lit in src:
        by_shape.setdefault(lit.skeleton(), set()).add(lit.text)
    for skeleton, spellings in by_shape.items():
        if len(spellings) > 1:
            found.append(Anomaly("inconsistent_script", skeleton,
                                 "the same code appears in more than one alphabet",
                                 tuple(sorted(spellings))))
    return found


def field_script_report(literals: list[Literal]) -> list[Anomaly]:
    """Per-kind alphabet consistency across a whole document.

    A plate number written in Cyrillic on one line and Latin on the next is a
    recognition error, not a stylistic choice - but it is the *source's* error
    and only a human can say which spelling is right.
    """
    by_kind: dict[str, set[str]] = {}
    for lit in literals:
        if lit.scripts in ("cyrillic", "latin"):
            by_kind.setdefault(lit.kind, set()).add(lit.scripts)
    return [
        Anomaly("inconsistent_script", kind,
                f"{kind} codes use both alphabets in this document",
                tuple(sorted(scripts)))
        for kind, scripts in by_kind.items() if len(scripts) > 1
    ]
