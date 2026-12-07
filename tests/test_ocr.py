"""OCR routing tests.

The detector runs against genuinely damaged PDFs built here.  The recognition
itself is exercised through a stubbed Tesseract so that coordinate mapping and
line grouping are covered without the binary; the one true end-to-end test
skips when Tesseract is not installed.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from localtr.docs import ocr


def _make_pdf(tmp_path: Path, text: str, name: str = "doc.pdf") -> Path:
    import pymupdf

    from localtr.docs import fonts

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_font(fontname="lib", fontfile=str(fonts.font_file("serif", False, False)))
    page.insert_text((60, 100), text, fontname="lib", fontsize=12)
    path = tmp_path / name
    document.save(str(path))
    document.close()
    return path


def _open(path: Path):
    import pymupdf

    return pymupdf.open(str(path))


class TestDamageDetection:
    def test_healthy_text_layer_is_left_alone(self, tmp_path):
        path = _make_pdf(tmp_path, "Правила категорирования объектов инфраструктуры")
        document = _open(path)
        health = ocr.text_layer_health(document[0])
        assert health["bad_ratio"] < 0.02
        assert ocr.needs_ocr(document[0]) is False
        document.close()

    def test_private_use_characters_trigger_ocr(self, tmp_path):
        """Subset fonts without a ToUnicode map extract as private-use code points."""
        garbage = "".join(chr(0xE000 + i % 200) for i in range(120))
        path = _make_pdf(tmp_path, garbage, "broken.pdf")
        document = _open(path)
        health = ocr.text_layer_health(document[0])
        assert health["bad_ratio"] > 0.5
        assert ocr.needs_ocr(document[0]) is True
        document.close()

    def test_replacement_characters_trigger_ocr(self, tmp_path):
        path = _make_pdf(tmp_path, "�" * 80 + " текст", "mojibake.pdf")
        document = _open(path)
        assert ocr.needs_ocr(document[0]) is True
        document.close()

    def test_a_scan_with_no_text_layer_triggers_ocr(self, tmp_path, sample_pdf):
        """An image-only page - the classic scanned document."""
        import pymupdf

        source = pymupdf.open(str(sample_pdf))
        pixmap = source[0].get_pixmap(dpi=110)
        source.close()

        scan = pymupdf.open()
        page = scan.new_page(width=595, height=842)
        page.insert_image(page.rect, pixmap=pixmap)
        path = tmp_path / "scan.pdf"
        scan.save(str(path))
        scan.close()

        document = _open(path)
        health = ocr.text_layer_health(document[0])
        assert health["empty"] is True and health["has_images"] is True
        assert ocr.needs_ocr(document[0]) is True
        document.close()

    def test_threshold_is_configurable(self, tmp_path):
        """A page that is mostly readable with a damaged patch in it."""
        import pymupdf

        from localtr.docs import fonts

        document = pymupdf.open()
        page = document.new_page(width=595, height=842)
        page.insert_font(fontname="lib", fontfile=str(fonts.font_file("serif", False, False)))
        page.insert_text((60, 100), "текст " * 12, fontname="lib", fontsize=12)
        page.insert_text((60, 130), "".join(chr(0xE000 + i) for i in range(8)),
                         fontname="lib", fontsize=12)
        path = tmp_path / "mixed.pdf"
        document.save(str(path))
        document.close()

        document = _open(path)
        ratio = ocr.text_layer_health(document[0])["bad_ratio"]
        assert 0.0 < ratio < 0.5, f"unexpected damage ratio {ratio}"
        assert ocr.needs_ocr(document[0], threshold=ratio / 2) is True
        assert ocr.needs_ocr(document[0], threshold=ratio * 2) is False
        document.close()


class TestRecognitionPlumbing:
    """Tesseract is stubbed: what is under test is our own geometry handling."""

    @staticmethod
    def _stub(monkeypatch, words):
        def fake_ocr_data(image, languages="rus+eng", psm=3):
            return words

        monkeypatch.setattr(ocr, "ocr_data", fake_ocr_data)

    def test_words_become_units_in_pdf_coordinates(self, tmp_path, monkeypatch, config):
        # 300 dpi -> 1 pt = 4.1667 px; a word at x=250px sits at 60 pt
        self._stub(monkeypatch, [
            {"text": "Правила", "conf": 92, "left": 250, "top": 400,
             "width": 300, "height": 50, "block": 1, "par": 1, "line": 1},
            {"text": "категорирования", "conf": 90, "left": 570, "top": 400,
             "width": 600, "height": 50, "block": 1, "par": 1, "line": 1},
            {"text": "объектов", "conf": 88, "left": 250, "top": 470,
             "width": 400, "height": 50, "block": 1, "par": 1, "line": 2},
        ])
        path = _make_pdf(tmp_path, "placeholder")
        document = _open(path)
        units = ocr.ocr_page_units(document[0], config)
        document.close()

        assert len(units) == 1
        unit = units[0]
        assert len(unit.lines) == 2
        assert unit.lines[0].text == "Правила категорирования"
        assert unit.lines[1].text == "объектов"
        assert unit.rect[0] == pytest.approx(60.0, abs=1.0)
        assert unit.rect[1] == pytest.approx(96.0, abs=1.0)
        assert unit.kind == "body"

    def test_header_and_footer_zones_are_classified(self, tmp_path, monkeypatch, config):
        self._stub(monkeypatch, [
            {"text": "Колонтитул", "conf": 90, "left": 200, "top": 60,
             "width": 400, "height": 40, "block": 1, "par": 1, "line": 1},
            {"text": "Основной", "conf": 90, "left": 200, "top": 1600,
             "width": 400, "height": 40, "block": 2, "par": 1, "line": 1},
            {"text": "Страница", "conf": 90, "left": 200, "top": 3400,
             "width": 300, "height": 40, "block": 3, "par": 1, "line": 1},
        ])
        path = _make_pdf(tmp_path, "placeholder")
        document = _open(path)
        kinds = [u.kind for u in ocr.ocr_page_units(document[0], config)]
        document.close()
        assert kinds == ["header", "body", "footer"]

    def test_low_confidence_words_are_dropped(self, tmp_path, monkeypatch, config):
        import pytesseract

        def fake_image_to_data(image, lang=None, output_type=None, config=None):
            return {"text": ["хорошо", "мусор"], "conf": ["95", "12"],
                    "left": [100, 300], "top": [400, 400], "width": [200, 200],
                    "height": [50, 50], "block_num": [1, 1], "par_num": [1, 1],
                    "line_num": [1, 1]}

        monkeypatch.setattr(ocr, "configure_tesseract", lambda *a, **k: "stub")
        monkeypatch.setattr(pytesseract, "image_to_data", fake_image_to_data)
        from PIL import Image

        words = ocr.ocr_data(Image.new("RGB", (100, 100)))
        assert [w["text"] for w in words] == ["хорошо"]

    def test_resolve_ocr_languages(self):
        assert ocr.resolve_ocr_languages("ru") == "rus+eng"
        assert ocr.resolve_ocr_languages("en") == "eng+rus"
        assert ocr.resolve_ocr_languages(None, default="rus+eng") == "rus+eng"

    def test_detect_orientation(self, monkeypatch):
        import pytesseract

        monkeypatch.setattr(ocr, "configure_tesseract", lambda *a, **k: "stub")
        monkeypatch.setattr(pytesseract, "image_to_osd", lambda img: "Page: 1\nRotate: 90\nScript: Cyrillic")
        from PIL import Image

        assert ocr.detect_orientation(Image.new("RGB", (100, 100))) == 90

    def test_rotated_boxes_recovery_90_deg(self, monkeypatch):
        import pytesseract

        monkeypatch.setattr(ocr, "configure_tesseract", lambda *a, **k: "stub")
        monkeypatch.setattr(ocr, "detect_orientation", lambda img: 90)

        # In rotated image of 100x200 (width=200, height=100)
        def fake_data(img, **kwargs):
            return {
                "text": ["повернуто"],
                "conf": ["90"],
                "left": [139],
                "top": [10],
                "width": [40],
                "height": [30],
                "block_num": [1],
                "par_num": [1],
                "line_num": [1],
            }

        monkeypatch.setattr(pytesseract, "image_to_data", fake_data)
        from PIL import Image

        words = ocr.ocr_data(Image.new("RGB", (100, 200)), auto_rotate=True)
        assert len(words) == 1
        w = words[0]
        # In original 100x200:
        assert w["left"] == 10
        assert w["top"] == 20
        assert w["width"] == 30
        assert w["height"] == 40

    def test_sample_page_bg(self, tmp_path):
        import pymupdf
        from localtr.docs.pdf_handler import PdfHandler

        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        page.draw_rect(page.rect, color=None, fill=(0.9, 0.9, 0.9))
        p = tmp_path / "bg_test.pdf"
        doc.save(str(p))
        doc.close()

        handler = PdfHandler(p)
        handler.load()
        bg = handler._sample_page_bg(handler.doc[0], pymupdf.Rect(50, 50, 150, 100))
        assert bg[0] == pytest.approx(0.9, abs=0.05)
        handler.close()

    def test_rotated_page_rotation_is_normalized(self, tmp_path):
        import pymupdf
        from localtr.docs.pdf_handler import PdfHandler

        doc = pymupdf.open()
        page = doc.new_page(width=800, height=600)
        page.draw_rect(page.rect, color=None, fill=(1, 1, 1))
        page.set_rotation(90)
        p = tmp_path / "rot_test.pdf"
        doc.save(str(p))
        doc.close()

        handler = PdfHandler(p)
        handler.load()
        assert handler.doc[0].rotation == 0
        assert handler.doc[0].rect.width == 600
        assert handler.doc[0].rect.height == 800
        handler.close()

    def test_salutation_and_signoff_separate_units(self, tmp_path, monkeypatch, config):
        scale = 300 / 72.0
        self._stub(monkeypatch, [
            {"text": "Уважаемый", "conf": 95, "left": int(222 * scale), "top": int(420 * scale),
             "width": int(60 * scale), "height": int(12 * scale), "block": 1, "par": 1, "line": 1},
            {"text": "Иван", "conf": 95, "left": int(285 * scale), "top": int(420 * scale),
             "width": int(55 * scale), "height": int(12 * scale), "block": 1, "par": 1, "line": 1},
            {"text": "Петрович!", "conf": 95, "left": int(343 * scale), "top": int(420 * scale),
             "width": int(90 * scale), "height": int(12 * scale), "block": 1, "par": 1, "line": 1},

            {"text": "В", "conf": 95, "left": int(89 * scale), "top": int(440 * scale),
             "width": int(15 * scale), "height": int(12 * scale), "block": 2, "par": 1, "line": 1},
            {"text": "рамках", "conf": 95, "left": int(108 * scale), "top": int(440 * scale),
             "width": int(50 * scale), "height": int(12 * scale), "block": 2, "par": 1, "line": 1},
            {"text": "работ.", "conf": 95, "left": int(162 * scale), "top": int(440 * scale),
             "width": int(40 * scale), "height": int(12 * scale), "block": 2, "par": 1, "line": 1},

            {"text": "С", "conf": 95, "left": int(66 * scale), "top": int(600 * scale),
             "width": int(15 * scale), "height": int(12 * scale), "block": 3, "par": 1, "line": 1},
            {"text": "уважением,", "conf": 95, "left": int(84 * scale), "top": int(600 * scale),
             "width": int(70 * scale), "height": int(12 * scale), "block": 3, "par": 1, "line": 1},

            {"text": "Директор", "conf": 95, "left": int(66 * scale), "top": int(620 * scale),
             "width": int(70 * scale), "height": int(12 * scale), "block": 4, "par": 1, "line": 1},
        ])
        path = _make_pdf(tmp_path, "placeholder")
        document = _open(path)
        units = ocr.ocr_page_units(document[0], config)
        document.close()

        texts = [" ".join(l.text for l in u.lines) for u in units]
        assert "Уважаемый Иван Петрович!" in texts
        assert "В рамках работ." in texts
        assert "С уважением," in texts
        assert "Директор" in texts




class TestEndToEnd:
    @pytest.mark.skipif(not ocr.tesseract_available(), reason="Tesseract is not installed")
    def test_a_scanned_page_is_translated(self, tmp_path, sample_pdf, translator, config):
        """Full route: scan -> OCR -> translation -> rendered PDF."""
        import pymupdf

        from localtr.docs.service import translate_document

        source = pymupdf.open(str(sample_pdf))
        pixmap = source[0].get_pixmap(dpi=200)
        source.close()
        scan = pymupdf.open()
        page = scan.new_page(width=595, height=842)
        page.insert_image(page.rect, pixmap=pixmap)
        scanned = tmp_path / "scan.pdf"
        scan.save(str(scanned))
        scan.close()

        out = tmp_path / "scan_out.pdf"
        translate_document(scanned, translator, "ru", "en", out_path=out, config=config)
        assert out.exists()

        document = pymupdf.open(str(out))
        text = document[0].get_text()
        document.close()
        assert len(text.split()) > 20
        assert "kategorirovaniya" in text.lower() or "postanovlenie" in text.lower()
