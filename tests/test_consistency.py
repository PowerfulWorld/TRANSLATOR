"""One source term must come out the same way everywhere in a document.

The regression: a single pledge notice rendered "зав. №" as "factory number",
"manufacturer No.", "manufacturer's number" and "serial number", and
"двигатель №" as both "engine number" and "engine No.".

MockBackend is deterministic, so it cannot reproduce that on its own - it
would be consistent by accident.  The integration tests here use a backend
that deliberately answers differently each time, which is the only honest way
to show the mechanism is doing the work.
"""
from __future__ import annotations

import itertools

import pytest

from localtr.engine import consistency
from localtr.engine.backends.base import Backend
from localtr.engine.glossary import Term

ROWS = [
    "Агрегат сварочный самоходный гусеничный зав. №TSM 1890 гос. номер 77 МН9452",
    "Агрегат сварочный самоходный гусеничный зав. №TSM 1891 гос. номер 77 МН9453",
    "Агрегат сварочный самоходный гусеничный зав. №TSM 1892 гос. номер 77 МН9454",
    "Самоходный гусеничный сварочный агрегат DEPING двигатель № 93131810",
    "Самоходный гусеничный сварочный агрегат DEPING двигатель № 93111380",
]


class DriftingBackend(Backend):
    """Answers a different way every time - the failure mode under test."""

    def __init__(self, variants: list[str]):
        self._variants = itertools.cycle(variants)
        self.calls = 0

    def load(self, **kwargs):            # pragma: no cover - never loaded
        pass

    def unload(self):                    # pragma: no cover
        pass

    @property
    def is_loaded(self) -> bool:
        return True

    def info(self) -> dict:              # pragma: no cover
        return {"backend": "drifting"}

    def complete(self, messages, params=None) -> str:
        self.calls += 1
        return next(self._variants)


class TestHarvest:
    def test_repeated_phrases_are_found(self):
        found = {c.text for c in consistency.harvest(ROWS)}
        assert "агрегат сварочный самоходный гусеничный" in found

    def test_a_phrase_said_once_is_ignored(self):
        """Something mentioned once cannot be inconsistent with itself."""
        found = {c.text for c in consistency.harvest(["уникальная неповторимая фраза здесь"])}
        assert found == set()

    def test_phrases_do_not_cross_punctuation(self):
        """"зав. №TSM 1890 гос. номер" must not yield "зав tsm гос номер"."""
        found = {c.text for c in consistency.harvest(ROWS)}
        assert not any("гос номер" in text and "tsm" in text for text in found)

    def test_codes_are_not_vocabulary(self):
        found = {c.text for c in consistency.harvest(ROWS)}
        for text in found:
            assert "tsm1890" not in text and "мн9452" not in text

    def test_a_short_phrase_inside_a_longer_one_is_dropped(self):
        texts = ["объект критической информационной инфраструктуры"] * 3
        found = {c.text for c in consistency.harvest(texts)}
        assert "объект критической информационной инфраструктуры" in found
        assert "критической информационной" not in found

    def test_the_limit_is_respected(self):
        assert len(consistency.harvest(ROWS, limit=2)) == 2

    def test_single_common_words_are_not_harvested(self):
        texts = [
            "Start saving money today.",
            "Great saving for the company.",
            "Our annual spend is large.",
            "Reduce the spend this year.",
        ]
        found = {c.text for c in consistency.harvest(texts)}
        assert "saving" not in found
        assert "spend" not in found



class TestDocumentGlossary:
    def test_harvested_terms_are_matchable(self, glossary):
        extra = [Term(-1, "сварочный агрегат", "welding unit", "ru", "en")]
        doc = consistency.DocumentGlossary(glossary, extra)
        hits = doc.find_in("Самоходный сварочный агрегат жёлтого цвета.")
        assert [h.term.target for h in hits] == ["welding unit"]

    def test_the_users_wording_wins(self, glossary):
        """An explicit decision beats an inferred one."""
        glossary.add("сварочный агрегат", "welding machine")
        doc = consistency.DocumentGlossary(
            glossary, [Term(-1, "сварочный агрегат", "welding unit", "ru", "en")])
        hits = doc.find_in("Самоходный сварочный агрегат.")
        assert [h.term.target for h in hits] == ["welding machine"]

    def test_it_never_writes_back(self, glossary):
        doc = consistency.DocumentGlossary(glossary)
        with pytest.raises(NotImplementedError):
            doc.add("договор", "agreement")

    def test_each_term_is_translated_once(self, glossary):
        seen: list[str] = []

        def translate(term: str) -> str:
            seen.append(term)
            return f"[{term}]"

        doc, used = consistency.build_document_glossary(ROWS, translate, glossary)
        assert len(seen) == len(set(seen))          # no term asked for twice
        assert used and len(doc.all("ru", "en")) >= len(used)

    def test_one_bad_term_does_not_sink_the_document(self, glossary):
        def translate(term: str) -> str:
            if "агрегат" in term:
                raise RuntimeError("model hiccup")
            return f"[{term}]"

        doc, used = consistency.build_document_glossary(ROWS, translate, glossary)
        assert all("агрегат" not in c.text for c in used)


class TestAudit:
    def test_divergence_is_reported(self):
        pairs = [("зав. № 1", "factory number 1"), ("зав. № 2", "manufacturer No. 2")]
        found = consistency.audit_terms(
            pairs, [consistency.Candidate("зав", 2, 1)],
            lambda src, out, term: out.rsplit(" ", 1)[0])
        assert len(found) == 1
        assert set(found[0].renderings) == {"factory number", "manufacturer no."}

    def test_agreement_is_silent(self):
        pairs = [("зав. № 1", "factory number 1"), ("зав. № 2", "factory number 2")]
        found = consistency.audit_terms(
            pairs, [consistency.Candidate("зав", 2, 1)],
            lambda src, out, term: out.rsplit(" ", 1)[0])
        assert found == []

    def test_the_dominant_rendering_is_the_most_common(self):
        div = consistency.Divergence("зав", {"factory number": 3, "serial number": 1})
        assert div.dominant == "factory number"


class TestEndToEnd:
    """The point of the whole module."""

    def _translator(self, config, glossary, variants):
        from localtr.engine.pipeline import Translator

        config.set("translation.cache_translations", False)   # force the drift through
        return Translator(DriftingBackend(variants), config, glossary)

    def test_without_harvesting_the_wording_drifts(self, config, glossary):
        translator = self._translator(
            config, glossary, ["welding unit", "welding machine", "welding aggregate"])
        outs = [translator.translate_text("сварочный агрегат жёлтый", "ru", "en",
                                          use_glossary=False) for _ in range(3)]
        assert len(set(outs)) > 1, "the drifting backend should drift"

    def test_harvesting_pins_the_wording(self, config, glossary):
        translator = self._translator(
            config, glossary, ["welding unit", "welding machine", "welding aggregate"])
        doc, used = consistency.build_document_glossary(
            ["сварочный агрегат один", "сварочный агрегат два", "сварочный агрегат три"],
            lambda term: translator.translate_text(term, "ru", "en", use_glossary=False),
            glossary,
        )
        assert used, "nothing was harvested"
        # Whatever the first answer was, every later lookup returns that one.
        targets = {t.target for t in doc.all("ru", "en") if t.id < 0}
        assert len(targets) == len(used)
        for term in doc.all("ru", "en"):
            if term.id < 0:
                assert doc.find_in(f"{term.source} здесь")[0].term.target == term.target
