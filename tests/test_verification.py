"""Unit tests for the multi-stage translation verification and auto-healing pipeline."""
import pytest
from localtr.engine import verification as v_mod


class TestUntranslatedTagHealing:
    def test_heal_untranslated_ru_to_en_tag_in_sentence(self):
        source = (
            " Пункт 6 изменен с 24 апреля 2019 г. - <t1>Постановление</t1> "
            "Правительства России от 13 апреля 2019 г. N 452  <t2>См. предыдущую редакцию</t2> "
        )
        target = (
            " Paragraph 6 was amended as of April 24, 2019, in accordance with Resolution No. 452 "
            "dated April 13, 2019, issued by the Government of Russia <t1>Постановление</t1>; "
            "<t2>See the previous version</t2>. "
        )
        healed = v_mod.heal_untranslated_tags(source, target, "ru", "en")
        assert "<t1>Постановление</t1>" not in healed
        assert "Постановление" not in healed
        assert "<t1>Resolution</t1>" in healed
        assert "<t2>See the previous version</t2>" in healed
        assert "; <t2>" in healed or ";<t2>" in healed

    def test_recover_dropped_tag(self):
        source = (
            "Пункт 16 изменен - <t1>Постановление</t1> Правительства РФ N 452 <t2>См. предыдущую редакцию</t2>"
        )
        target = (
            "Paragraph 16 was amended - pursuant to Decree of the Government of Russia No. 452; see the previous version."
        )
        healed = v_mod.heal_untranslated_tags(source, target, "ru", "en")
        assert "<t1>Decree</t1>" in healed
        assert "<t2>see the previous version</t2>" in healed

    def test_heal_en_to_ru_tag(self):
        source = "Clause 6 was amended by <t1>Decree</t1> of the Government <t2>See prior version</t2>"
        target = "Пункт 6 изменен Постановлением Правительства <t1>Decree</t1> <t2>См. предыдущую редакцию</t2>"
        healed = v_mod.heal_untranslated_tags(source, target, "en", "ru")
        assert "<t1>Decree</t1>" not in healed
        assert "<t1>Постановлением</t1>" in healed


class TestArtifactAndSyntaxCleanup:
    def test_clean_thinking_and_preambles(self):
        raw = (
            "<think>Thinking process: I should translate this carefully.</think>\n"
            "Here is the translation:\n"
            "Paragraph 6 has been amended."
        )
        cleaned = v_mod.clean_artifacts_and_syntax(raw)
        assert "<think>" not in cleaned
        assert "Here is the translation" not in cleaned
        assert cleaned.strip() == "Paragraph 6 has been amended."

    def test_clean_punctuation_collisions(self):
        raw = "Government of Russia;, <t2>See version</t2>."
        cleaned = v_mod.clean_artifacts_and_syntax(raw)
        assert ";," not in cleaned
        assert "Russia; <t2>" in cleaned


class TestInlineTypography:
    def test_snap_spaces_and_punctuation(self):
        raw = "Issued by <t1> Resolution; </t1> and <t2> other, </t2> text."
        sanitized = v_mod.sanitize_inline_typography(raw)
        assert "<t1>Resolution</t1>;" in sanitized
        assert "<t2>other</t2>," in sanitized


class TestCompletenessAndEntities:
    def test_numeric_parity_warning(self):
        source = "Постановление от 13 апреля 2019 г. N 452"
        target = "Resolution dated April 13, 2019"  # Missing 452
        warnings = v_mod.verify_completeness_and_entities(source, target)
        assert any("missing numeric" in w for w in warnings)

    def test_repetition_loop_detection(self):
        source = "Краткий текст"
        target = "Word word test phrase Word word test phrase Word word test phrase Word word test phrase"
        warnings = v_mod.verify_completeness_and_entities(source, target)
        assert any("repetition loop" in w for w in warnings)


class TestFullPipeline:
    def test_full_pipeline_verification(self):
        source = (
            " Пункт 6 изменен с 24 апреля 2019 г. - <t1>Постановление</t1> "
            "Правительства России от 13 апреля 2019 г. N 452  <t2>См. предыдущую редакцию</t2> "
        )
        target = (
            " Paragraph 6 was amended as of April 24, 2019, in accordance with Resolution No. 452 "
            "dated April 13, 2019, issued by the Government of Russia <t1>Постановление</t1>; "
            "<t2>See the previous version</t2>. "
        )
        healed, warnings = v_mod.verify_and_heal_pipeline(source, target, "ru", "en")
        assert "<t1>Resolution</t1>" in healed
        assert "Постановление" not in healed
        assert "<t2>See the previous version</t2>" in healed
        assert len(warnings) == 0
