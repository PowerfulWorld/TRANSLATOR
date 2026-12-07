"""Codes, VINs and plate numbers must survive a translation byte for byte.

The regression these tests exist for: a pledge notice came back with the
registry id "БП-002151" rendered as "BP-002151", the plate "МН9452" as
"MN9452" and the engine number "Р0733062" as "P0733062" - twenty reqisites
silently rewritten by the model.  In a document of legal record that is not a
typo, it is a different identifier.

MockBackend transliterates every Cyrillic letter it sees, which makes it the
perfect adversary here: if a code reaches the model at all, these tests fail.
"""
from __future__ import annotations

import pytest

from localtr.engine import literals

# Verbatim from 2025-011-177243-480.pdf, the document that regressed.
PLEDGE_ROW = (
    "Самоходный гусеничный сварочный агрегат DEPING MPS-H100-3 "
    "LB9MP1000P0DPM006, Зав.H.MPSH100A23006 гос. номер 77 МН 0558, "
    "VIN: MPSH100A23006 (LB9MP1000P0DPM006) двигатель № 93111378, цвет: желтый"
)
CORRUPTED = {
    "БП-002151": "BP-002151", "МН9452": "MN9452", "Р0733062": "P0733062",
    "МРБН100А23007": "MRBN100A23007", "9МР1001P0DPM007": "9MR1001P0DPM007",
    "MPSH100А23005": "MPSH100A23005",
}


class TestDetection:
    @pytest.mark.parametrize("code", [
        "БП-002151", "МН9452", "Р0733062", "TSM1890", "MPSH100A23006",
        "LB9MP1000P0DPM006", "KMTOD114ТМА083677", "D65EX", "2025-011-177243-480",
        "93131810", "7112825/0169Д",
    ])
    def test_codes_are_found(self, code):
        found = literals.find(f"позиция {code} в реестре")
        assert [lit.text for lit in found] == [code]

    @pytest.mark.parametrize("text", [
        "второй раздел", "в 2018 году", "статья 5", "1-й экземпляр",
        "приложение 2", "цвет: желтый", "стр. 12",
    ])
    def test_ordinary_language_is_left_alone(self, text):
        """Over-protection is a real cost: a protected word is a word that
        never gets translated."""
        assert literals.find(text) == []

    def test_a_whole_registry_row(self):
        codes = {lit.text for lit in literals.find(PLEDGE_ROW)}
        assert "LB9MP1000P0DPM006" in codes
        assert "MPSH100A23006" in codes
        assert "93111378" in codes
        assert "MPS-H100-3" in codes

    def test_inline_markup_is_never_mistaken_for_a_code(self):
        found = literals.find("<t1>Договор</t1> <x2/> БП-002151")
        assert [lit.text for lit in found] == ["БП-002151"]


class TestProtection:
    def test_round_trip_is_byte_exact(self):
        payload, mapping = literals.protect(PLEDGE_ROW)
        assert literals.restore(payload, mapping) == PLEDGE_ROW

    def test_the_model_never_sees_a_code(self):
        payload, mapping = literals.protect(PLEDGE_ROW)
        for code in mapping.values():
            assert code not in payload

    def test_text_without_codes_is_untouched(self):
        payload, mapping = literals.protect("Сведения о залогодателе")
        assert payload == "Сведения о залогодателе" and mapping == {}

    def test_a_dropped_marker_is_recovered(self):
        """A lost VIN is worse than an ugly sentence."""
        payload, mapping = literals.protect("двигатель № 93111378")
        mangled = "engine number"                      # the model ate the marker
        dropped = literals.missing(mangled, mapping)
        assert dropped == [1]
        assert "93111378" in literals.append_missing(mangled, mapping, dropped)

    def test_markers_survive_reordering(self):
        """Word order changes between RU and EN; the mapping is positional-free."""
        payload, mapping = literals.protect("гос. номер 77 МН9452 VIN: TSM1890")
        swapped = payload.replace("<c1/>", "@@").replace("<c2/>", "<c1/>").replace("@@", "<c2/>")
        restored = literals.restore(swapped, mapping)
        assert "МН9452" in restored and "TSM1890" in restored


class TestAudit:
    @pytest.mark.parametrize("original,corrupted", list(CORRUPTED.items()))
    def test_every_known_corruption_is_caught(self, original, corrupted):
        found = literals.audit(f"код {original} здесь", f"code {corrupted} here")
        altered = [a for a in found if a.kind == "altered"]
        assert len(altered) == 1
        assert altered[0].text == original
        assert corrupted in altered[0].variants

    def test_a_faithful_translation_raises_nothing(self):
        found = literals.audit("гос. номер 77 МН9452", "state number 77 МН9452")
        assert [a for a in found if a.kind == "altered"] == []

    def test_a_code_found_via_its_russian_label_is_not_a_false_alarm(self):
        """'зав. №TSM 1890' -> 'factory No. TSM 1890': the label changes, the
        code does not.  Re-running the detector on English would not find it,
        so the audit must compare bytes, not detections."""
        found = literals.audit("зав. №TSM 1890", "factory No. TSM 1890")
        assert [a for a in found if a.kind == "altered"] == []

    def test_source_damage_is_reported_not_repaired(self):
        """"Зав.H.MPБH100A23007" and a VIN spelled "VTN" are in the source.
        Fixing them would be forging a reqisite; we surface them instead."""
        found = literals.audit("зав.H.MPБH100A23007", "factory H.MPБH100A23007")
        mixed = [a for a in found if a.kind == "mixed_script"]
        assert mixed and "MPБH100A23007" in mixed[0].text

    def test_one_code_in_two_alphabets_is_reported(self):
        found = literals.audit("МН9452 и MH9452", "МН9452 and MH9452")
        assert any(a.kind == "inconsistent_script" for a in found)


class TestThroughTheTranslator:
    def test_the_pipeline_protects_codes_from_a_transliterating_model(self, translator):
        """MockBackend transliterates everything - exactly how the real model
        corrupted this document."""
        out = translator.translate_text(PLEDGE_ROW, "ru", "en", use_glossary=False)
        for code in ("LB9MP1000P0DPM006", "MPSH100A23006", "93111378"):
            assert code in out, f"{code} was altered"
        assert literals.audit(PLEDGE_ROW, out) == [] or not [
            a for a in literals.audit(PLEDGE_ROW, out) if a.kind == "altered"
        ]

    def test_a_cell_holding_only_a_code_never_reaches_the_model(self, translator):
        before = translator.stats.requests
        assert translator.translate_text("БП-002151", "ru", "en") == "БП-002151"
        assert translator.stats.requests == before

    def test_protection_can_be_switched_off(self, translator, config):
        config.set("translation.protect_literals", False)
        out = translator.translate_text("номер БП-002151", "ru", "en", use_glossary=False)
        assert "БП-002151" not in out          # the mock transliterates it


class TestMutatedMarkers:
    def test_slash_style_markers_are_restored(self):
        text = "Through letters dated c3/ c4/ and c5/ c6/ The General Contractor notified"
        mapping = {3: "26.12.2025", 4: "№2286-МРС-2025", 5: "16.04.2026", 6: "203-МРС-2026"}
        restored = literals.restore(text, mapping)
        assert "c3/" not in restored
        assert "c4/" not in restored
        assert "c5/" not in restored
        assert "c6/" not in restored
        assert "26.12.2025 №2286-МРС-2025 and 16.04.2026 203-МРС-2026" in restored

    def test_cyrillic_markers_are_restored(self):
        # Cyrillic 'с' (U+0441)
        text = "письмо от \u04411/ номер \u04412/"
        mapping = {1: "15.01.2026", 2: "АБ-1234"}
        restored = literals.restore(text, mapping)
        assert "\u04411" not in restored
        assert "\u04412" not in restored
        assert "15.01.2026" in restored
        assert "АБ-1234" in restored

    def test_unclosed_and_bracketed_markers_are_restored(self):
        text = "items <c1> and [c2] and (c3)"
        mapping = {1: "VIN123", 2: "PIN456", 3: "PTS789"}
        restored = literals.restore(text, mapping)
        assert "<c1" not in restored
        assert "[c2]" not in restored
        assert "(c3)" not in restored
        assert "items VIN123 and PIN456 and PTS789" == restored

    def test_bare_markers_are_restored(self):
        text = "Contract dated c1 to c2"
        mapping = {1: "01.01.2025", 2: "31.12.2025"}
        restored = literals.restore(text, mapping)
        assert "c1" not in restored
        assert "c2" not in restored
        assert "Contract dated 01.01.2025 to 31.12.2025" == restored

    def test_missing_recognizes_mutated_markers(self):
        text = "dated c1/ and c2"
        mapping = {1: "01.01.2025", 2: "31.12.2025", 3: "EXTRA999"}
        dropped = literals.missing(text, mapping)
        # 1 and 2 are present in mutated forms, only 3 is missing
        assert dropped == [3]

    def test_orphan_markers_are_cleaned_up(self):
        text = "valid text <c99/> and stray c88/ marker"
        mapping = {}
        restored = literals.restore(text, mapping)
        assert "<c99" not in restored
        assert "c88/" not in restored
        assert "valid text  and stray  marker" == restored
