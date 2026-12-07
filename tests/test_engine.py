"""Engine tests: sentence splitting, chunking, inline markers, glossary, pipeline."""
from __future__ import annotations

import pytest

from localtr.engine import inline, prompt
from localtr.engine.chunker import build_chunks, estimate_tokens, split_sentences
from localtr.engine.glossary import lemma
from localtr.engine.pipeline import TextItem

DECREE = (
    "В соответствии с пунктом 1 части 2 статьи 6 Федерального закона "
    '"О безопасности критической информационной инфраструктуры Российской Федерации" '
    "Правительство Российской Федерации постановляет:\n"
    "1. Утвердить прилагаемые Правила категорирования объектов. "
    "Документ подписал Д. Медведев 8 февраля 2018 г. "
    "Изменения внесены постановлением от 13 апреля 2019 г. N 452, см. п. 3 и др."
)


# ---------------------------------------------------------------- chunking
class TestSentenceSplitting:
    def test_is_lossless(self):
        assert "".join(split_sentences(DECREE)) == DECREE

    def test_does_not_split_on_abbreviations(self):
        sentences = split_sentences("Смотри п. 3 настоящих Правил. Далее по тексту.")
        assert len(sentences) == 2

    def test_does_not_split_on_initials(self):
        sentences = split_sentences("Документ подписал Д. Медведев в феврале.")
        assert len(sentences) == 1

    def test_splits_a_year_followed_by_a_new_sentence(self):
        sentences = split_sentences("Подписан 8 февраля 2018 г. Изменения внесены позже.")
        assert len(sentences) == 2

    def test_keeps_a_year_inside_a_citation(self):
        sentences = split_sentences("постановление от 13 апреля 2019 г. N 452 применяется")
        assert len(sentences) == 1

    def test_english_abbreviations(self):
        sentences = split_sentences("See Art. 5 of the Law. It applies to all facilities.")
        assert len(sentences) == 2

    def test_empty_input(self):
        assert split_sentences("") == []


class TestChunking:
    def test_is_lossless(self):
        text = DECREE * 10
        chunks = build_chunks(text, target_tokens=150, max_tokens=300)
        assert "".join(c.text for c in chunks) == text

    def test_respects_the_target_size(self):
        chunks = build_chunks(DECREE * 20, target_tokens=200, max_tokens=400)
        assert all(c.tokens <= 400 for c in chunks)
        assert len(chunks) > 1

    def test_context_comes_from_the_previous_chunk_only(self):
        chunks = build_chunks(DECREE * 6, target_tokens=120, max_tokens=250,
                              context_sentences=2)
        assert chunks[0].context == ""
        assert chunks[1].context
        # the context must NOT be duplicated into the translated payload
        assert chunks[1].context not in chunks[1].text

    def test_splits_a_single_oversized_sentence(self):
        monster = "слово " * 3000
        chunks = build_chunks(monster, target_tokens=200, max_tokens=300)
        assert len(chunks) > 1
        assert "".join(c.text for c in chunks) == monster

    def test_token_estimate_scales_with_script(self):
        assert estimate_tokens("привет мир") > 0
        assert estimate_tokens("a" * 400) == pytest.approx(101, abs=2)


# ---------------------------------------------------------------- inline markers
class TestInlineMarkers:
    def build(self):
        return [
            inline.Run("Правила ", "normal"),
            inline.Run("категорирования", "bold"),
            inline.Run(" объектов", "normal"),
            inline.Run("", "field", atomic=True, payload="PAGE"),
        ]

    def test_round_trip(self):
        packed = inline.pack(self.build())
        runs = inline.unpack(packed.text, packed)
        assert "".join(r.text for r in runs) == "Правила категорирования объектов"
        assert [r.style for r in runs if not r.atomic] == ["normal", "bold", "normal"]

    def test_dominant_style_is_untagged(self):
        packed = inline.pack(self.build())
        assert packed.default_style == "normal"
        assert packed.text.count("<t") == 1

    def test_detects_a_lost_tag(self):
        packed = inline.pack(self.build())
        damaged = packed.text.replace("</t1>", "")
        assert not inline.tags_match(packed.text, damaged)
        assert "missing" in inline.describe_mismatch(packed.text, damaged)

    def test_repairs_a_lost_tag(self):
        packed = inline.pack(self.build())
        damaged = packed.text.replace("</t1>", "").replace("<x1/>", "")
        repaired = inline.repair(damaged, packed)
        assert inline.tags_match(packed.text, repaired)

    def test_atomic_content_is_never_translated(self):
        runs = [inline.Run("текст", "n"),
                inline.Run("PAGE", "f", atomic=True, payload="field")]
        packed = inline.pack(runs)
        assert "PAGE" not in packed.text
        back = inline.unpack(packed.text, packed)
        assert any(r.atomic and r.text == "PAGE" for r in back)

    def test_strip_tags(self):
        packed = inline.pack(self.build())
        assert inline.strip_tags(packed.text) == "Правила категорирования объектов"


# ---------------------------------------------------------------- glossary
class TestGlossary:
    def test_matches_inflected_russian(self, glossary):
        glossary.add("договор", "agreement")
        hits = glossary.find_in("Условия договора и приложения к договору.")
        assert len(hits) == 2
        assert {h.surface for h in hits} == {"договора", "договору"}

    def test_matches_a_multiword_term(self, glossary):
        glossary.add("объект критической информационной инфраструктуры",
                     "critical information infrastructure facility")
        hits = glossary.find_in("Перечень объектов критической информационной инфраструктуры.")
        assert len(hits) == 1
        assert hits[0].term.target.startswith("critical")

    def test_prefers_the_longest_match(self, glossary):
        glossary.add("информационная система", "information system")
        glossary.add("система", "system")
        hits = glossary.find_in("Реестр информационных систем предприятия.")
        assert len(hits) == 1
        assert hits[0].term.source == "информационная система"

    def test_does_not_match_inside_another_word(self, glossary):
        glossary.add("акт", "act")
        assert glossary.find_in("Характеристика фактических значений") == []

    def test_placeholder_protection_round_trip(self, glossary):
        glossary.add("постановление", "resolution")
        text = "Настоящее постановление вступает в силу."
        hits = glossary.find_in(text)
        protected, mapping = glossary.protect(text, hits)
        assert "<g1/>" in protected and "постановление" not in protected
        assert glossary.restore(protected, mapping) == \
            "Настоящее resolution вступает в силу."

    def test_check_reports_ignored_terms(self, glossary):
        glossary.add("договор", "agreement")
        hits = glossary.find_in("Условия договора.")
        assert glossary.check("Terms of the contract.", hits)[0].source == "договор"
        assert glossary.check("Terms of the agreement.", hits) == []

    def test_crud(self, glossary):
        term_id = glossary.add("сеть", "network")
        assert glossary.update(term_id, target="communication network")
        assert glossary.all()[0].target == "communication network"
        assert glossary.delete(term_id)
        assert glossary.all() == []

    def test_lemma_of_russian_and_english(self):
        assert lemma("объектами") == "объект"
        assert lemma("facilities") == lemma("facility")


# ---------------------------------------------------------------- pipeline
class TestPipeline:
    def test_translates_and_caches(self, translator):
        first = translator.translate_text("Правила категорирования", "ru", "en")
        second = translator.translate_text("Правила категорирования", "ru", "en")
        assert first == second
        assert translator.stats.cache_hits == 1

    def test_skips_text_without_letters(self, translator):
        for value in ("500", "   ", "— 12,5 %", ""):
            assert translator.translate_text(value, "ru", "en") == value

    def test_preserves_inline_tags(self, translator):
        source = "Правила <t1>категорирования</t1> объектов<x1/>"
        result = translator.translate_text(source, "ru", "en")
        assert inline.tags_match(source, result)

    def test_keeps_item_order(self, translator):
        items = [TextItem(f"Пункт номер {i} правил", "body") for i in range(12)]
        results = translator.translate_items(items, "ru", "en")
        assert len(results) == 12
        assert all(f"{i}" in results[i] for i in range(12))

    def test_a_failing_segment_keeps_the_source(self, translator, monkeypatch):
        original = translator.backend.complete
        calls = {"n": 0}

        def flaky(messages, params):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("boom")
            return original(messages, params)

        monkeypatch.setattr(translator.backend, "complete", flaky)
        items = [TextItem("Первый абзац", "body"), TextItem("Второй абзац", "body"),
                 TextItem("Третий абзац", "body")]
        results = translator.translate_items(items, "ru", "en")
        assert len(results) == 3
        assert all(r.strip() for r in results)          # nothing was lost
        assert translator.stats.errors == 1

    def test_long_text_is_chunked_and_rejoined(self, translator):
        text = DECREE * 8
        result = translator.translate_text(text, "ru", "en")
        assert len(result) > len(DECREE)
        assert "Правительство" not in result            # everything was translated

    def test_glossary_is_applied_to_plain_text(self, translator, glossary):
        glossary.add("постановление", "resolution")
        translator.config.set("glossary.mode", "placeholder")
        result = translator.translate_text("Настоящее постановление вступает в силу.",
                                           "ru", "en", use_glossary=True)
        assert "resolution" in result

    def test_alternatives_and_refine(self, translator):
        variants = translator.alternatives("Правила категорирования", "Categorisation rules",
                                           "rules", "ru", "en")
        assert variants
        sentence = translator.refine("Правила категорирования", "Categorisation rules",
                                     "rules", "procedures", "ru", "en")
        assert "procedures" in sentence

    def test_doc_kind_propagates_to_backend(self, translator, monkeypatch):
        captured_messages = []
        original_complete = translator.backend.complete

        def record(messages, params):
            captured_messages.append(messages)
            return original_complete(messages, params)

        monkeypatch.setattr(translator.backend, "complete", record)
        items = [TextItem("Краткий пункт слайда", "body", doc_kind="pptx")]
        translator.translate_items(items, "ru", "en")
        assert len(captured_messages) == 1
        sys_prompt = captured_messages[0][0]["content"]
        assert "PRESENTATION / SLIDE RULES" in sys_prompt
        assert "bullet-point brevity" in sys_prompt


# ---------------------------------------------------------------- prompt building
class TestPromptBuilding:
    def test_ru_en_system_prompt_selection(self):
        msgs = prompt.build_messages("Привет мир", "ru", "en")
        assert len(msgs) == 2
        sys_content = msgs[0]["content"]
        assert "Russian to English translator" in sys_content
        assert "ИНН → INN" in sys_content

    def test_en_ru_system_prompt_selection(self):
        msgs = prompt.build_messages("Hello world", "en", "ru")
        assert len(msgs) == 2
        sys_content = msgs[0]["content"]
        assert "English to Russian translator" in sys_content
        assert "VAT → НДС" in sys_content
        assert "LLC → ООО" in sys_content

    def test_presentation_slide_rules_when_kind_presentation(self):
        msgs = prompt.build_messages("Title", "en", "ru", kind="presentation")
        sys_content = msgs[0]["content"]
        assert "PRESENTATION / SLIDE RULES" in sys_content
        assert "crisp, punchy and compact" in sys_content

    def test_presentation_slide_rules_when_doc_kind_pptx(self):
        msgs = prompt.build_messages("Title", "ru", "en", kind="heading", doc_kind="pptx")
        sys_content = msgs[0]["content"]
        assert "PRESENTATION / SLIDE RULES" in sys_content
        assert "bullet-point brevity" in sys_content

    def test_table_cell_rule_inclusion(self):
        msgs = prompt.build_messages("Cell text", "ru", "en", kind="table_cell")
        sys_content = msgs[0]["content"]
        assert "table cell" in sys_content


class TestCleanOutputSanitization:
    def test_strip_markdown_asterisks(self):
        assert prompt.clean_output("**сохранено**") == "сохранено"
        assert prompt.clean_output("все данные **сохранено**") == "все данные сохранено"
        assert prompt.clean_output("*курсив* и **жирный**") == "курсив и жирный"
        assert prompt.clean_output("__подчеркнутый__") == "подчеркнутый"

    def test_strip_html_tags(self):
        assert prompt.clean_output("<strong>facility</strong>") == "facility"
        assert prompt.clean_output("one of the <b>categories</b>") == "one of the categories"
        assert prompt.clean_output("text with <span>span</span> and <p>p</p>") == "text with span and p"

    def test_unwrap_stray_angle_brackets(self):
        assert prompt.clean_output("Начните <сохранено> уже через") == "Начните сохранено уже через"
        assert prompt.clean_output("<critical information infrastructure assets>") == "critical information infrastructure assets"

    def test_preserves_inline_tags_when_in_source(self):
        src = "Click <t1>here</t1> to continue"
        raw = "Нажмите <t1>сюда</t1> для продолжения"
        assert prompt.clean_output(raw, source=src) == "Нажмите <t1>сюда</t1> для продолжения"


