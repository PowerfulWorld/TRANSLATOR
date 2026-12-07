"""Terminology regression.

The glossary exists so that legal and technical terms come out the same way
every time.  The deterministic half of this file proves the mechanism forces a
term through end to end, in plain text and inside every document format.

The quality half needs a real model: point ``LOCALTR_MODEL`` at a .gguf file
and it will translate the phrase set and report which terms the model got
right.  Without it those tests skip, so the suite still runs on a machine with
no GPU.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

# Domain terminology this tool is expected to get right, drawn from the
# regulatory and IT-infrastructure vocabulary of the sample decree.
GLOSSARY = [
    ("объект критической информационной инфраструктуры",
     "critical information infrastructure facility"),
    ("категорирование", "categorisation"),
    ("постановление", "resolution"),
    ("значимый объект", "significant facility"),
    ("субъект критической информационной инфраструктуры",
     "critical information infrastructure entity"),
    ("показатель критерия значимости", "significance criterion indicator"),
    ("сеть электросвязи", "telecommunications network"),
    ("автоматизированная система управления", "industrial control system"),
    ("федеральный орган исполнительной власти", "federal executive authority"),
    ("уполномоченное лицо", "authorised person"),
]

PHRASES = [
    ("Категорированию подлежат объекты критической информационной инфраструктуры.",
     ["categorisation", "critical information infrastructure facilit"]),
    ("Настоящее постановление вступает в силу со дня его официального опубликования.",
     ["resolution"]),
    ("Субъект критической информационной инфраструктуры направляет сведения "
     "в федеральный орган исполнительной власти.",
     ["critical information infrastructure entity", "federal executive authority"]),
    ("Значимый объект подлежит категорированию по показателям критериев значимости.",
     ["significant facility", "categorisation"]),
    ("Нарушение функционирования сети электросвязи оценивается отдельно.",
     ["telecommunications network"]),
]

MODEL_PATH = os.environ.get("LOCALTR_MODEL", "")
needs_model = pytest.mark.skipif(
    not (MODEL_PATH and Path(MODEL_PATH).exists()),
    reason="set LOCALTR_MODEL to a .gguf file to run the model-quality checks",
)


@pytest.fixture
def loaded_glossary(glossary):
    for source, target in GLOSSARY:
        glossary.add(source, target, "ru", "en")
    return glossary


# ---------------------------------------------------------------- mechanism
class TestGlossaryIsEnforced:
    def test_term_reaches_plain_text_output(self, translator, loaded_glossary):
        translator.config.set("glossary.mode", "placeholder")
        result = translator.translate_text(
            "Настоящее постановление устанавливает порядок категорирования.",
            "ru", "en", use_glossary=True)
        assert "resolution" in result
        assert "categorisation" in result

    def test_inflected_form_is_matched(self, translator, loaded_glossary):
        translator.config.set("glossary.mode", "placeholder")
        result = translator.translate_text(
            "Изменения внесены постановлением Правительства.", "ru", "en", use_glossary=True)
        assert "resolution" in result

    def test_multiword_term_wins_over_its_parts(self, translator, loaded_glossary):
        hits = loaded_glossary.find_in(
            "Реестр значимых объектов критической информационной инфраструктуры.")
        sources = {h.term.source for h in hits}
        assert "объект критической информационной инфраструктуры" in sources

    def test_glossary_can_be_switched_off(self, translator, loaded_glossary):
        translator.config.set("glossary.mode", "placeholder")
        with_glossary = translator.translate_text(
            "Настоящее постановление.", "ru", "en", use_glossary=True)
        without = translator.translate_text(
            "Настоящее постановление.", "ru", "en", use_glossary=False)
        assert "resolution" in with_glossary
        assert "resolution" not in without

    @pytest.mark.parametrize("suffix", [".txt", ".html", ".docx"])
    def test_term_reaches_every_document_format(self, translator, loaded_glossary,
                                                config, tmp_path, suffix):
        from localtr.docs.service import translate_document

        sentence = "Настоящее постановление устанавливает порядок категорирования."
        source = tmp_path / f"doc{suffix}"
        if suffix == ".txt":
            source.write_text(sentence, encoding="utf-8")
        elif suffix == ".html":
            source.write_text(f"<html><body><p>{sentence}</p></body></html>",
                              encoding="utf-8")
        else:
            import docx

            document = docx.Document()
            document.add_paragraph(sentence)
            document.save(str(source))

        config.set("glossary.mode", "placeholder")
        out = tmp_path / f"out{suffix}"
        translate_document(source, translator, "ru", "en", out_path=out,
                           use_glossary=True, config=config)

        if suffix == ".docx":
            import docx

            text = "\n".join(p.text for p in docx.Document(str(out)).paragraphs)
        else:
            text = out.read_text(encoding="utf-8")
        assert "resolution" in text
        assert "categorisation" in text

    def test_bidirectional_matching_reverse_direction(self, loaded_glossary):
        hits = loaded_glossary.find_in("The resolution was adopted.", src_lang="en", tgt_lang="ru")
        assert len(hits) == 1
        assert hits[0].surface == "resolution"
        assert hits[0].term.source == "resolution"
        assert hits[0].term.target == "постановление"

    def test_bidirectional_inflected_reverse(self, loaded_glossary):
        hits = loaded_glossary.find_in(
            "All industrial control systems must be inspected.",
            src_lang="en", tgt_lang="ru",
        )
        assert len(hits) == 1
        assert hits[0].surface == "industrial control systems"
        assert hits[0].term.target == "автоматизированная система управления"

    def test_bidirectional_translation_en_to_ru(self, translator, loaded_glossary):
        translator.config.set("glossary.mode", "placeholder")
        result = translator.translate_text(
            "The resolution was adopted.", "en", "ru", use_glossary=True)
        assert "постановление" in result

    def test_bidirectional_direct_override(self, glossary):
        glossary.add("договор", "contract", "ru", "en")
        glossary.add("contract", "соглашение", "en", "ru")
        hits_en = glossary.find_in("The contract is signed.", src_lang="en", tgt_lang="ru")
        assert len(hits_en) == 1
        assert hits_en[0].term.target == "соглашение"

    def test_bidirectional_all_listing_no_duplicates(self, glossary):
        glossary.add("постановление", "resolution", "ru", "en")
        stored = glossary.all()
        assert len(stored) == 1
        assert stored[0].source == "постановление"
        assert stored[0].target == "resolution"
        bidi = glossary.all("en", "ru", bidirectional=True)
        assert len(bidi) == 1
        assert bidi[0].source == "resolution"
        assert bidi[0].target == "постановление"
        unidi = glossary.all("en", "ru", bidirectional=False)
        assert len(unidi) == 0

    def test_bidirectional_can_be_disabled_via_config(self, translator, loaded_glossary):
        translator.config.set("glossary.mode", "placeholder")
        translator.config.set("glossary.bidirectional", False)
        result = translator.translate_text(
            "The resolution was adopted.", "en", "ru", use_glossary=True)
        assert "постановление" not in result



# ---------------------------------------------------------------- quality
@needs_model
class TestModelQuality:
    """Runs only with a real GGUF model - reports how the model actually does."""

    @staticmethod
    @pytest.fixture(scope="class")
    def live_translator(tmp_path_factory):
        from localtr.config import Config
        from localtr.engine.backends.llama import LlamaBackend
        from localtr.engine.glossary import Glossary
        from localtr.engine.pipeline import Translator

        directory = tmp_path_factory.mktemp("live")
        cfg = Config(path=directory / "settings.json")
        cfg.set("model.path", MODEL_PATH)
        backend = LlamaBackend()
        backend.load(path=MODEL_PATH)
        glossary = Glossary(directory / "glossary.sqlite3")
        for source, target in GLOSSARY:
            glossary.add(source, target, "ru", "en")
        return Translator(backend, cfg, glossary)

    @pytest.mark.parametrize("sentence,expected", PHRASES)
    def test_terminology_is_honoured(self, live_translator, sentence, expected):
        result = live_translator.translate_text(sentence, "ru", "en", use_glossary=True)
        low = result.lower()
        missing = [term for term in expected if term.lower() not in low]
        assert not missing, f"{missing} missing from: {result}"

    def test_translation_is_not_a_copy_of_the_source(self, live_translator):
        sentence = PHRASES[0][0]
        result = live_translator.translate_text(sentence, "ru", "en")
        assert result.strip() != sentence.strip()
        assert not any("Ѐ" <= ch <= "ӿ" for ch in result)

    def test_numbers_and_references_survive(self, live_translator):
        sentence = ("В соответствии с пунктом 1 части 2 статьи 6 Федерального закона "
                    "N 187-ФЗ от 26 июля 2017 г. категорированию подлежат 500 объектов.")
        result = live_translator.translate_text(sentence, "ru", "en")
        for token in ("1", "2", "6", "187", "2017", "500"):
            assert token in result, f"lost {token} in: {result}"

    def test_round_trip_keeps_the_meaning(self, live_translator):
        source = "Категорированию подлежат объекты критической информационной инфраструктуры."
        english = live_translator.translate_text(source, "ru", "en")
        back = live_translator.translate_text(english, "en", "ru")
        assert "категор" in back.lower()
        assert "инфраструктур" in back.lower()
