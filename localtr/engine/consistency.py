"""One source term, one translation - for the whole document.

The complaint this answers: in a single pledge notice "зав. №" came back as
"factory number", "manufacturer No.", "manufacturer's number" and "serial
number", and "двигатель №" as both "engine number" and "engine No.".  Each
rendering is defensible on its own; together they read as four different
fields, which in a legal document is worse than a plainly awkward phrasing.

The cause is structural.  Segments are translated independently - that is what
makes the pipeline parallel and restartable - so nothing carries a decision
made in paragraph 3 forward to paragraph 40.

Two mechanisms, in this order:

*Before* the document is translated, its repeated phrases are harvested and
translated once each.  They then ride along as a document-scoped glossary, so
every segment that contains one gets the same wording in its prompt and the
same enforcement afterwards.  Consistency by construction.

*After*, the audit re-reads what actually happened and reports any term that
still came out two ways.  It is a metric, not a repair: silently rewriting
translated text to match a majority vote would be guessing.

Harvested terms never override the user's glossary - an explicit decision
beats an inferred one.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass

from .glossary import Glossary, Term, _TOKEN, lemma

log = logging.getLogger("consistency")

# Words that must not start or end a harvested phrase.  A phrase hanging off a
# preposition ("в соответствии") or a conjunction is not a term.
RU_STOP = {
    "и", "в", "во", "на", "с", "со", "по", "к", "из", "от", "до", "за", "для",
    "о", "об", "обо", "при", "над", "под", "перед", "между", "через", "а",
    "но", "или", "либо", "что", "как", "если", "то", "же", "не", "ни", "бы",
    "это", "этот", "эта", "эти", "тот", "та", "те", "их", "его", "её", "ее",
    "был", "была", "было", "были", "есть", "быть", "также", "тако", "такой",
    "который", "которая", "которые", "которых", "всех", "все", "весь",
    "год", "года", "году", "годом", "годы", "месяц", "день", "руб", "рублей",
    "один", "два", "три", "всего", "новый", "новые", "полный", "полные",
    "свой", "своя", "свое", "свои", "сам", "сама", "само", "сами",
    "можно", "нужно", "надо", "очень", "уже", "еще", "ещё", "только",
}
EN_STOP = {
    "the", "a", "an", "and", "or", "of", "in", "on", "at", "to", "for", "with",
    "by", "from", "as", "is", "are", "was", "were", "be", "been", "being", "that",
    "this", "these", "those", "it", "its", "which", "who", "whom", "whose", "shall", "not",
    "save", "saving", "savings", "saved", "spend", "today", "total", "every", "start",
    "full", "new", "role", "team", "high", "low", "more", "less", "year", "month",
    "day", "per", "own", "can", "will", "would", "should", "could", "may", "might",
    "must", "have", "has", "had", "do", "does", "did", "done", "about", "above",
    "after", "again", "against", "all", "am", "any", "before", "below", "between",
    "both", "but", "down", "during", "each", "few", "further", "here", "how",
    "into", "just", "no", "nor", "off", "once", "only", "other", "our", "out",
    "over", "same", "so", "some", "such", "than", "then", "there", "through",
    "too", "under", "until", "up", "very", "what", "when", "where", "while",
    "why", "you", "your",
}
STOP = RU_STOP | EN_STOP

MIN_PHRASE_WORDS = 2
MAX_PHRASE_WORDS = 4
MIN_PHRASE_COUNT = 2        # a phrase said once cannot be inconsistent
MIN_WORD_COUNT = 3          # a single word needs stronger evidence
MIN_WORD_LENGTH = 5         # "год", "шт" are not terminology
MAX_TERMS = 80              # prompt real estate is finite


_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_MARKER = re.compile(r"</?[a-z]\d+\s*/?>")


@dataclass(frozen=True)
class Candidate:
    """A repeated phrase that is probably terminology."""

    text: str
    count: int
    words: int


@dataclass
class Divergence:
    """One source term rendered more than one way."""

    source: str
    renderings: dict[str, int]

    @property
    def dominant(self) -> str:
        return max(self.renderings, key=lambda k: self.renderings[k])

    def as_dict(self) -> dict:
        return {"source": self.source, "renderings": self.renderings,
                "dominant": self.dominant}


# ------------------------------------------------------------------ harvest
def _clauses(text: str) -> list[str]:
    """Split on punctuation so a phrase never spans a clause boundary.

    Without this, "зав. №TSM 1890 гос. номер 77" yields "зав tsm гос номер" -
    a phrase that exists only because the tokeniser ignored the full stops.
    """
    from . import literals

    plain = _MARKER.sub(" ", text)
    # Blank out codes: their letters are not vocabulary.
    for lit in literals.find(plain):
        plain = plain[:lit.start] + " " * len(lit.text) + plain[lit.end:]
    return re.split(r"[.,;:!?()\[\]«»\"'/\\|№…—–\n\r\t]+", plain)


def _phrases(text: str) -> list[tuple[str, ...]]:
    """Word n-grams that could be a term, as lower-case tuples."""
    out: list[tuple[str, ...]] = []
    for clause in _clauses(text):
        words = _WORD.findall(clause)
        for size in range(MIN_PHRASE_WORDS, MAX_PHRASE_WORDS + 1):
            for i in range(len(words) - size + 1):
                gram = tuple(w.lower() for w in words[i:i + size])
                if gram[0] in STOP or gram[-1] in STOP:
                    continue
                if not any(len(w) >= 4 for w in gram):
                    continue
                out.append(gram)
    return out


def harvest(texts: list[str], limit: int = MAX_TERMS) -> list[Candidate]:
    """Repeated phrases of a document, longest and most frequent first.

    A short phrase is dropped when it only ever appears inside a longer one we
    are already keeping: translating "информационной инфраструктуры" separately
    from "объект критической информационной инфраструктуры" is how the two
    drift apart.
    """
    phrase_counts: Counter[tuple[str, ...]] = Counter()
    acronym_counts: Counter[str] = Counter()
    for text in texts:
        for gram in _phrases(text):
            phrase_counts[gram] += 1
        for word in _WORD.findall(" ".join(_clauses(text))):
            if word.isupper() and len(word) >= 2 and word.lower() not in STOP:
                acronym_counts[word] += 1

    kept: list[Candidate] = []
    chosen: list[tuple[str, ...]] = []
    for gram, count in sorted(phrase_counts.items(),
                              key=lambda kv: (-len(kv[0]), -kv[1])):
        if count < MIN_PHRASE_COUNT:
            continue
        if any(_contains(longer, gram) for longer in chosen):
            continue
        chosen.append(gram)
        kept.append(Candidate(" ".join(gram), count, len(gram)))

    covered = {w.lower() for gram in chosen for w in gram}
    for word, count in acronym_counts.items():
        if count >= MIN_WORD_COUNT and word.lower() not in covered:
            kept.append(Candidate(word, count, 1))

    kept.sort(key=lambda c: (-c.words, -c.count))
    return kept[:limit]



def _contains(longer: tuple[str, ...], shorter: tuple[str, ...]) -> bool:
    if len(shorter) >= len(longer):
        return False
    return any(longer[i:i + len(shorter)] == shorter
               for i in range(len(longer) - len(shorter) + 1))


# ------------------------------------------------- document-scoped glossary
class DocumentGlossary(Glossary):
    """The user's glossary plus terms harvested from the document at hand.

    Subclassing keeps every consumer unchanged: matching, prompt lines and
    enforcement all go through ``all()``, so overriding that one method is
    enough to make the extra terms behave exactly like real ones.
    """

    def __init__(self, base: Glossary, extra: list[Term] | None = None):
        self.db_path = base.db_path
        self._lock = base._lock
        self._index_cache = {}
        self._base = base
        self._extra: list[Term] = list(extra or [])

    def all(self, src_lang: str | None = None, tgt_lang: str | None = None,
            bidirectional: bool = True) -> list[Term]:
        terms = self._base.all(src_lang, tgt_lang, bidirectional=bidirectional)
        known = {t.source.strip().lower() for t in terms}
        for term in self._extra:
            if src_lang and tgt_lang:
                if (term.src_lang.lower(), term.tgt_lang.lower()) == (src_lang.lower(), tgt_lang.lower()):
                    if term.source.strip().lower() not in known:
                        terms.append(term)
                        known.add(term.source.strip().lower())
                elif bidirectional and (term.src_lang.lower(), term.tgt_lang.lower()) == (tgt_lang.lower(), src_lang.lower()):
                    inv_source = term.target.strip()
                    if inv_source and inv_source.lower() not in known:
                        terms.append(Term(
                            id=term.id,
                            source=inv_source,
                            target=term.source.strip(),
                            src_lang=src_lang,
                            tgt_lang=tgt_lang,
                            notes=term.notes,
                            created_at=term.created_at,
                        ))
                        known.add(inv_source.lower())
            else:
                if term.source.strip().lower() not in known:
                    terms.append(term)
                    known.add(term.source.strip().lower())
        return terms

    def add_terms(self, terms: list[Term]) -> None:
        self._extra.extend(terms)
        self._index_cache.clear()

    # The document glossary is ephemeral: nothing it learns is written back.
    def add(self, *args, **kwargs):                        # pragma: no cover
        raise NotImplementedError("the document glossary is read-only")


def build_document_glossary(
    texts: list[str], translate_term, base: Glossary,
    src_lang: str = "ru", tgt_lang: str = "en", limit: int = MAX_TERMS,
) -> tuple[DocumentGlossary, list[Candidate]]:
    """Harvest the document's terms, translate each once, register them.

    ``translate_term(text) -> str`` is injected rather than taken from a
    Translator so this stays testable without a backend.
    """
    candidates = harvest(texts, limit)
    if not candidates:
        return DocumentGlossary(base), []

    existing = {t.source.strip().lower() for t in base.all(src_lang, tgt_lang)}
    terms: list[Term] = []
    used: list[Candidate] = []
    for index, candidate in enumerate(candidates):
        if candidate.text.lower() in existing:
            continue                                    # the user already decided
        try:
            target = (translate_term(candidate.text) or "").strip()
        except Exception as exc:                        # one bad term is not fatal
            log.debug("could not pre-translate %r: %s", candidate.text, exc)
            continue
        if not target or target.lower() == candidate.text.lower():
            continue
        terms.append(Term(id=-(index + 1), source=candidate.text, target=target,
                          src_lang=src_lang, tgt_lang=tgt_lang,
                          notes=f"auto: {candidate.count} occurrences"))
        used.append(candidate)

    log.info("document glossary: %d harvested, %d translated", len(candidates), len(terms))
    return DocumentGlossary(base, terms), used


# -------------------------------------------------------------------- audit
def audit(pairs: list[tuple[str, str]], terms: list[str],
          morphology: bool = True) -> list[Divergence]:
    """Report terms that still came out more than one way.

    ``pairs`` is (source segment, translated segment).  A term is looked up by
    lemma so Russian inflection does not count as a difference; what varies on
    the target side is compared as written, because that is what the reader
    sees.
    """
    found: list[Divergence] = []
    for term in terms:
        wanted = _lemmas(term, morphology)
        if not wanted:
            continue
        renderings: Counter[str] = Counter()
        for source, translated in pairs:
            if not _has_lemmas(source, wanted, morphology):
                continue
            renderings[_normalise(translated)] += 1
        if len(renderings) > 1:
            found.append(Divergence(term, dict(renderings)))
    return found


def audit_terms(pairs: list[tuple[str, str]], candidates: list[Candidate],
                extract) -> list[Divergence]:
    """Per-term divergence using a caller-supplied extractor.

    ``extract(translated, term) -> str | None`` says how a term was rendered in
    one segment; the default pipeline passes a function backed by the glossary
    matcher, tests pass a trivial one.
    """
    found: list[Divergence] = []
    for candidate in candidates:
        renderings: Counter[str] = Counter()
        for source, translated in pairs:
            rendered = extract(source, translated, candidate.text)
            if rendered:
                renderings[rendered.strip().lower()] += 1
        if len(renderings) > 1:
            found.append(Divergence(candidate.text, dict(renderings)))
    return found


def _lemmas(text: str, morphology: bool) -> tuple[str, ...]:
    tokens = _TOKEN.findall(text)
    return tuple(lemma(t) if morphology else t.lower() for t in tokens)


def _has_lemmas(text: str, wanted: tuple[str, ...], morphology: bool) -> bool:
    tokens = _lemmas(text, morphology)
    return any(tokens[i:i + len(wanted)] == wanted
               for i in range(len(tokens) - len(wanted) + 1))


def _normalise(text: str) -> str:
    return " ".join(_MARKER.sub(" ", text).lower().split())
