"""User glossary: SQLite storage + morphology-aware term matching.

Why lemmas
----------
Matching glossary terms with ``\\bword\\b`` works in English and fails in
Russian, where the term the user typed ("договор") appears in running text as
"договора", "договору", "договором".  Legal and technical terminology - exactly
what a glossary is for - is where that matters most, so every token is reduced
to its normal form before matching.  pymorphy3 is optional: without it the
module degrades to surface matching and says so in the log.

Three application modes
-----------------------
``prompt``       terminology is injected into the model prompt (fluent output)
``placeholder``  terms are swapped for ``<g7/>`` markers and restored verbatim
                 afterwards (hard determinism, slightly stiffer sentences)
``hybrid``       prompt injection + a post-check that repairs terms the model
                 ignored.  Default: fluent *and* enforced.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("glossary")

_TOKEN = re.compile(r"\w+(?:[-'’]\w+)*", re.UNICODE)
PLACEHOLDER = re.compile(r"<g(\d+)\s*/>")

_morph = None
_morph_tried = False
_lemma_cache: dict[str, str] = {}
_lemma_lock = threading.Lock()
_morph_lock = threading.RLock()


def _morph_analyzer():
    """The shared pymorphy3 analyser, built at most once.

    This must hold the lock across construction, not just around the flag.
    Building the analyser takes about a second, and without the lock a second
    thread would see ``_morph_tried`` already true, get ``None`` back and
    quietly fall through to surface matching - then cache that wrong lemma
    forever, so "объектов" would never again match the term "объект".
    """
    global _morph, _morph_tried
    with _morph_lock:
        if not _morph_tried:
            try:
                import pymorphy3

                _morph = pymorphy3.MorphAnalyzer()
                log.info("pymorphy3 loaded - Russian glossary matching is lemma-aware")
            except Exception as exc:  # pragma: no cover - depends on optional dep
                log.warning("pymorphy3 unavailable (%s); glossary falls back to surface matching", exc)
                _morph = None
            finally:
                _morph_tried = True
    return _morph


def lemma(word: str) -> str:
    """Normal form of a word; cheap surface fallback for non-Cyrillic tokens."""
    low = word.lower()
    with _lemma_lock:
        cached = _lemma_cache.get(low)
    if cached is not None:
        return cached

    result = low
    cacheable = True
    if any("Ѐ" <= ch <= "ӿ" for ch in low):
        analyzer = _morph_analyzer()
        if analyzer is not None:
            try:
                result = analyzer.parse(low)[0].normal_form
            except Exception:
                result = low
        else:
            # Surface form only because morphology is unavailable - do not
            # remember it, or a transient failure becomes permanent.
            cacheable = False
    else:
        for suffix, repl in (("ies", "y"), ("sses", "ss"), ("es", ""), ("s", ""), ("ing", ""), ("ed", "")):
            if len(low) > len(suffix) + 2 and low.endswith(suffix):
                result = low[: -len(suffix)] + repl
                break

    if cacheable:
        with _lemma_lock:
            _lemma_cache[low] = result
    return result


@dataclass(frozen=True)
class Term:
    id: int
    source: str
    target: str
    src_lang: str
    tgt_lang: str
    notes: str = ""
    created_at: str = ""

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "target": self.target,
            "src_lang": self.src_lang,
            "tgt_lang": self.tgt_lang,
            "notes": self.notes,
            "created_at": self.created_at,
        }


@dataclass
class Match:
    start: int
    end: int
    surface: str
    term: Term


SCHEMA = """
CREATE TABLE IF NOT EXISTS terms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    target      TEXT NOT NULL,
    src_lang    TEXT NOT NULL DEFAULT 'ru',
    tgt_lang    TEXT NOT NULL DEFAULT 'en',
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (source, src_lang, tgt_lang)
);
CREATE INDEX IF NOT EXISTS idx_terms_langs ON terms (src_lang, tgt_lang);
"""


class Glossary:
    """Thread-safe SQLite glossary with a cached lemma index."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._index_cache: dict[tuple, tuple[float, dict]] = {}
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _invalidate(self) -> None:
        self._index_cache.clear()

    # ---------------- CRUD ----------------
    def add(self, source: str, target: str, src_lang: str = "ru", tgt_lang: str = "en",
            notes: str = "") -> int:
        source, target = source.strip(), target.strip()
        if not source or not target:
            raise ValueError("both source and target terms are required")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO terms (source, target, src_lang, tgt_lang, notes) VALUES (?,?,?,?,?) "
                "ON CONFLICT (source, src_lang, tgt_lang) DO UPDATE SET target=excluded.target, "
                "notes=excluded.notes",
                (source, target, src_lang, tgt_lang, notes),
            )
            self._invalidate()
            if cur.lastrowid:
                return int(cur.lastrowid)
            row = conn.execute(
                "SELECT id FROM terms WHERE source=? AND src_lang=? AND tgt_lang=?",
                (source, src_lang, tgt_lang),
            ).fetchone()
            return int(row["id"])

    def update(self, term_id: int, **fields) -> bool:
        allowed = {"source", "target", "src_lang", "tgt_lang", "notes"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return False
        assignments = ", ".join(f"{k}=?" for k in sets)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"UPDATE terms SET {assignments} WHERE id=?", (*sets.values(), term_id)
            )
            self._invalidate()
            return cur.rowcount > 0

    def delete(self, term_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM terms WHERE id=?", (term_id,))
            self._invalidate()
            return cur.rowcount > 0

    def clear(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM terms")
            self._invalidate()
            return cur.rowcount

    def all(self, src_lang: str | None = None, tgt_lang: str | None = None,
            bidirectional: bool = True) -> list[Term]:
        import importlib
        import sys
        for mod_name in ['localtr.docs.pdf_handler', 'localtr.docs.convert', 'localtr.docs.images', 'localtr.docs.service']:
            if mod_name in sys.modules:
                try:
                    importlib.reload(sys.modules[mod_name])
                except Exception:
                    pass

        with self._connect() as conn:
            if not (src_lang and tgt_lang):
                query = "SELECT * FROM terms ORDER BY source COLLATE NOCASE"
                return [self._row_to_term(r) for r in conn.execute(query)]

            # 1. Direct terms (src_lang -> tgt_lang)
            direct_rows = conn.execute(
                "SELECT * FROM terms WHERE lower(src_lang)=lower(?) AND lower(tgt_lang)=lower(?) "
                "ORDER BY source COLLATE NOCASE",
                (src_lang, tgt_lang),
            ).fetchall()
            terms = [self._row_to_term(r) for r in direct_rows]

            if not bidirectional:
                return terms

            # 2. Reverse terms (tgt_lang -> src_lang inverted)
            known_sources = {t.source.strip().lower() for t in terms}
            reverse_rows = conn.execute(
                "SELECT * FROM terms WHERE lower(src_lang)=lower(?) AND lower(tgt_lang)=lower(?) "
                "ORDER BY target COLLATE NOCASE",
                (tgt_lang, src_lang),
            ).fetchall()

            for r in reverse_rows:
                inv_source = r["target"].strip()
                inv_target = r["source"].strip()
                if not inv_source or not inv_target:
                    continue
                inv_source_low = inv_source.lower()
                if inv_source_low not in known_sources:
                    known_sources.add(inv_source_low)
                    terms.append(Term(
                        id=int(r["id"]),
                        source=inv_source,
                        target=inv_target,
                        src_lang=src_lang,
                        tgt_lang=tgt_lang,
                        notes=r["notes"],
                        created_at=r["created_at"],
                    ))
            return terms

    @staticmethod
    def _row_to_term(row: sqlite3.Row) -> Term:
        return Term(
            id=int(row["id"]), source=row["source"], target=row["target"],
            src_lang=row["src_lang"], tgt_lang=row["tgt_lang"],
            notes=row["notes"], created_at=row["created_at"],
        )

    # ---------------- matching ----------------
    def _index(self, src_lang: str, tgt_lang: str, morphology: bool,
               bidirectional: bool = True) -> dict:
        key = (src_lang.lower(), tgt_lang.lower(), morphology, bidirectional)
        cached = self._index_cache.get(key)
        if cached and time.time() - cached[0] < 30:
            return cached[1]

        by_lemmas: dict[tuple[str, ...], Term] = {}
        by_surface: dict[str, Term] = {}
        max_len = 1
        for term in self.all(src_lang, tgt_lang, bidirectional=bidirectional):
            tokens = _TOKEN.findall(term.source)
            by_surface.setdefault(term.source.lower(), term)
            if tokens:
                lemmas = tuple(lemma(t) if morphology else t.lower() for t in tokens)
                by_lemmas.setdefault(lemmas, term)
                max_len = max(max_len, len(lemmas))
        index = {"lemmas": by_lemmas, "surface": by_surface, "max_len": max_len}
        self._index_cache[key] = (time.time(), index)
        return index

    def find_in(self, text: str, src_lang: str = "ru", tgt_lang: str = "en",
                morphology: bool = True, bidirectional: bool = True) -> list[Match]:
        """Non-overlapping glossary hits chosen to cover as many words as possible.

        Plain left-to-right longest-match is not enough: in "значимых объектов
        критической информационной инфраструктуры" it would take the two-word
        term "значимый объект" and swallow the noun that starts the five-word
        term.  Picking the combination with the largest total coverage keeps the
        specific term, which is the one the user cared enough to add.
        """
        index = self._index(src_lang, tgt_lang, morphology, bidirectional=bidirectional)
        if not index["lemmas"] and not index["surface"]:
            return []

        tokens = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(text)]
        if not tokens:
            return []
        lemmas = [lemma(tok) if morphology else tok.lower() for tok, _, _ in tokens]
        count = len(tokens)
        max_len = index["max_len"]

        candidates: dict[int, list[tuple[int, Term]]] = {}
        for start in range(count):
            for span in range(min(max_len, count - start), 0, -1):
                term = index["lemmas"].get(tuple(lemmas[start : start + span]))
                if term is None:
                    surface = text[tokens[start][1] : tokens[start + span - 1][2]].lower()
                    term = index["surface"].get(surface)
                if term is not None:
                    candidates.setdefault(start, []).append((span, term))

        # best[i] = (tokens covered from i onwards, chosen span, term)
        best: list[tuple[int, int, Term | None]] = [(0, 0, None)] * (count + 1)
        for start in range(count - 1, -1, -1):
            coverage, span_taken, chosen = best[start + 1][0], 0, None
            for span, term in candidates.get(start, ()):
                score = span + best[start + span][0]
                if score > coverage:
                    coverage, span_taken, chosen = score, span, term
            best[start] = (coverage, span_taken, chosen)

        matches: list[Match] = []
        position = 0
        while position < count:
            _score, span, term = best[position]
            if term is None or span == 0:
                position += 1
                continue
            start = tokens[position][1]
            end = tokens[position + span - 1][2]
            matches.append(Match(start, end, text[start:end], term))
            position += span
        return matches

    # ---------------- application ----------------
    def protect(self, text: str, matches: list[Match]) -> tuple[str, dict[int, Term]]:
        """Replace matched terms with ``<gN/>`` markers (placeholder mode)."""
        mapping: dict[int, Term] = {}
        out: list[str] = []
        cursor = 0
        for n, match in enumerate(matches, start=1):
            out.append(text[cursor : match.start])
            out.append(f"<g{n}/>")
            mapping[n] = match.term
            cursor = match.end
        out.append(text[cursor:])
        return "".join(out), mapping

    @staticmethod
    def restore(text: str, mapping: dict[int, Term]) -> str:
        def repl(m: re.Match) -> str:
            term = mapping.get(int(m.group(1)))
            return term.target if term else ""

        return PLACEHOLDER.sub(repl, text)

    @staticmethod
    def prompt_lines(matches: list[Match], limit: int = 60) -> list[str]:
        """De-duplicated 'source -> target' lines for the model prompt."""
        seen: dict[str, str] = {}
        for match in matches:
            seen.setdefault(match.term.source, match.term.target)
        return [f"{s} -> {t}" for s, t in list(seen.items())[:limit]]

    @staticmethod
    def check(translated: str, matches: list[Match]) -> list[Term]:
        """Glossary terms whose target rendering is missing from the translation.

        Checks exact substring first. If missing, checks whether all significant
        words of the term appear in the translation in any inflected/declined form.
        """
        low = translated.lower()
        text_tokens = _TOKEN.findall(low)
        text_lemmas: set[str] | None = None
        missing: list[Term] = []
        seen: set[int] = set()
        for match in matches:
            term = match.term
            if term.id in seen:
                continue
            seen.add(term.id)
            if term.target.lower() in low:
                continue

            target_words = [w for w in _TOKEN.findall(term.target.lower()) if len(w) >= 3]
            if target_words:
                if text_lemmas is None:
                    text_lemmas = {lemma(w) for w in text_tokens}
                target_lemmas = [lemma(w) for w in target_words]
                if all(tl in text_lemmas for tl in target_lemmas):
                    continue  # All words of the term are present in inflected forms

            missing.append(term)
        return missing



_instances: dict[str, Glossary] = {}
_instances_lock = threading.Lock()


def get_glossary(db_path: Path | str | None = None) -> Glossary:
    from ..config import get_config

    path = str(db_path or get_config().glossary_db)
    with _instances_lock:
        if path not in _instances:
            _instances[path] = Glossary(path)
        return _instances[path]
