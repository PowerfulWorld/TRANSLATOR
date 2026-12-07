"""Document tests - the formatting-fidelity gate.

The DOCX and PDF cases translate a real document and then assert that its
formatting fingerprint (everything except the characters) is unchanged.  A
regression in run mapping, table handling, headers, footnotes or hyperlink
relationships fails here rather than in front of a user.
"""
from __future__ import annotations

import time

import pytest

from localtr.docs.service import translate_document
from tests.fidelity import diff_fingerprints, docx_fingerprint, pdf_fingerprint


# ====================================================================== DOCX
class TestDocxFidelity:
    @pytest.fixture
    def translated(self, rich_docx, translator, config, tmp_path):
        out = tmp_path / "out.docx"
        translate_document(rich_docx, translator, "ru", "en",
                           out_path=out, config=config, use_glossary=False)
        return out

    def test_formatting_is_identical(self, rich_docx, translated):
        differences = diff_fingerprints(docx_fingerprint(rich_docx),
                                        docx_fingerprint(translated))
        assert differences == [], "formatting changed:\n" + "\n".join(differences[:25])

    def test_text_actually_changed(self, rich_docx, translated):
        import docx

        before = "\n".join(p.text for p in docx.Document(str(rich_docx)).paragraphs)
        after = "\n".join(p.text for p in docx.Document(str(translated)).paragraphs)
        assert before != after
        assert "категорирования" not in after

    def test_hyperlink_target_survives(self, translated):
        import docx

        document = docx.Document(str(translated))
        targets = [r.target_ref for r in document.part.rels.values() if r.is_external]
        assert "http://ivo.garant.ru/document/redirect/71876120/0" in targets

    def test_footnotes_are_translated(self, translated):
        from lxml import etree

        import docx

        document = docx.Document(str(translated))
        for part in document.part.package.parts:
            if str(getattr(part, "partname", "")) == "/word/footnotes.xml":
                text = etree.tostring(etree.fromstring(part._blob), encoding="unicode")
                assert "Prekrashchenie" in text or "Narushenie" in text
                assert "Прекращение функционирования" not in text
                return
        pytest.fail("the footnotes part disappeared")

    def test_table_geometry_and_merges_survive(self, rich_docx, translated):
        before = docx_fingerprint(rich_docx)["tables"]
        after = docx_fingerprint(translated)["tables"]
        assert before == after

    def test_headers_and_page_fields_survive(self, rich_docx, translated):
        before = docx_fingerprint(rich_docx)["headers"]
        after = docx_fingerprint(translated)["headers"]
        assert before == after

    def test_sections_and_orientation_survive(self, rich_docx, translated):
        assert docx_fingerprint(rich_docx)["sections"] == \
            docx_fingerprint(translated)["sections"]

    def test_output_lands_next_to_the_source(self, rich_docx, translator, config, tmp_path):
        import shutil

        working = tmp_path / "decree.docx"
        shutil.copy2(rich_docx, working)
        result = translate_document(working, translator, "ru", "en", config=config)
        assert result.output.parent == tmp_path        # beside the source, not Downloads
        assert result.output.name.startswith("decree_")
        assert result.output.name.endswith("_eng.docx")   # direction, not "_translated"
        assert result.output.exists()


# ====================================================================== PDF
class TestPdfFidelity:
    @staticmethod
    @pytest.fixture(scope="class")
    def translated_pdf(sample_pdf, tmp_path_factory):
        from localtr.config import Config
        from localtr.engine.backends.mock import MockBackend
        from localtr.engine.pipeline import Translator

        directory = tmp_path_factory.mktemp("pdf")
        cfg = Config(path=directory / "settings.json")
        backend = MockBackend()
        backend.load()
        out = directory / "out.pdf"
        translate_document(sample_pdf, Translator(backend, cfg), "ru", "en",
                           out_path=out, config=cfg, use_glossary=False)
        return out

    def test_page_count_and_geometry(self, sample_pdf, translated_pdf):
        before, after = pdf_fingerprint(sample_pdf), pdf_fingerprint(translated_pdf)
        assert before["page_count"] == after["page_count"]
        assert [p["size"] for p in before["pages"]] == [p["size"] for p in after["pages"]]
        assert [p["rotation"] for p in before["pages"]] == \
            [p["rotation"] for p in after["pages"]]

    def test_vector_art_survives(self, sample_pdf, translated_pdf):
        """Table rules and shaded boxes are line art - redaction must spare them."""
        before, after = pdf_fingerprint(sample_pdf), pdf_fingerprint(translated_pdf)
        assert [p["drawings"] for p in before["pages"]] == \
            [p["drawings"] for p in after["pages"]]

    def test_every_hyperlink_target_survives(self, sample_pdf, translated_pdf):
        before = set(pdf_fingerprint(sample_pdf)["links"])
        after = set(pdf_fingerprint(translated_pdf)["links"])
        assert before - after == set(), f"lost links: {sorted(before - after)[:5]}"

    def test_text_was_replaced(self, sample_pdf, translated_pdf):
        import pymupdf

        doc = pymupdf.open(str(translated_pdf))
        text = "".join(page.get_text() for page in doc)
        doc.close()
        assert "категорирования" not in text
        assert "kategorirovaniya" in text

    def test_no_text_is_lost(self, sample_pdf, translated_pdf):
        """Every page that had words still has a comparable amount of them."""
        import pymupdf

        source, target = pymupdf.open(str(sample_pdf)), pymupdf.open(str(translated_pdf))
        for index in range(source.page_count):
            before = len(source[index].get_text().split())
            after = len(target[index].get_text().split())
            if before > 30:
                assert after > before * 0.55, f"page {index + 1}: {before} -> {after} words"
        source.close()
        target.close()


# ====================================================================== other formats
class TestHtml:
    @pytest.fixture
    def source(self, tmp_path):
        path = tmp_path / "doc.html"
        path.write_text(
            '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
            "<title>Постановление</title>"
            '<style>body{color:#222}</style></head><body>'
            '<h1 class="title">Правила категорирования</h1>'
            '<p id="lead">Текст с <a href="http://ivo.garant.ru/1">ссылкой</a> и '
            "<b>жирным</b> фрагментом.</p>"
            '<img src="x.png" alt="Схема"><script>var a = "Не переводить";</script>'
            "</body></html>", encoding="utf-8")
        return path

    def test_structure_and_attributes_survive(self, source, translator, config, tmp_path):
        out = tmp_path / "out.html"
        translate_document(source, translator, "ru", "en", out_path=out, config=config)
        html = out.read_text(encoding="utf-8")
        assert 'href="http://ivo.garant.ru/1"' in html
        assert 'class="title"' in html and 'id="lead"' in html
        assert "<b>" in html and "<style>body{color:#222}</style>" in html
        assert "Правила категорирования" not in html

    def test_scripts_are_not_translated(self, source, translator, config, tmp_path):
        out = tmp_path / "out.html"
        translate_document(source, translator, "ru", "en", out_path=out, config=config)
        assert 'var a = "Не переводить"' in out.read_text(encoding="utf-8")

    def test_alt_text_is_translated(self, source, translator, config, tmp_path):
        out = tmp_path / "out.html"
        translate_document(source, translator, "ru", "en", out_path=out, config=config)
        assert 'alt="Skhema"' in out.read_text(encoding="utf-8")


class TestPlainText:
    def test_paragraphs_and_line_endings_survive(self, translator, config, tmp_path):
        source = tmp_path / "doc.txt"
        with open(source, "w", encoding="utf-8", newline="") as fh:
            fh.write("Первый абзац.\r\n\r\nВторой абзац.\r\n")
        out = tmp_path / "out.txt"
        translate_document(source, translator, "ru", "en", out_path=out, config=config)
        raw = out.read_bytes()
        assert raw.count(b"\r\n") == 3          # exactly as many as the source had
        assert "Первый" not in raw.decode("utf-8")

    def test_encoding_is_preserved(self, translator, config, tmp_path):
        source = tmp_path / "doc.txt"
        source.write_bytes("Правила категорирования.".encode("cp1251"))
        out = tmp_path / "out.txt"
        translate_document(source, translator, "ru", "en", out_path=out, config=config)
        assert out.read_bytes().decode("cp1251")


class TestOdt:
    @pytest.fixture
    def source(self, tmp_path):
        from odf.opendocument import OpenDocumentText
        from odf.style import Style, TextProperties
        from odf.text import H, P, Span

        document = OpenDocumentText()
        bold = Style(name="Bold", family="text")
        bold.addElement(TextProperties(fontweight="bold"))
        document.automaticstyles.addElement(bold)
        document.text.addElement(H(outlinelevel=1, text="Правила категорирования"))
        paragraph = P()
        paragraph.addText("Текст с ")
        span = Span(stylename=bold)
        span.addText("жирным фрагментом")
        paragraph.addElement(span)
        paragraph.addText(" внутри.")
        document.text.addElement(paragraph)
        path = tmp_path / "doc.odt"
        document.save(str(path))
        return path

    def test_styles_and_spans_survive(self, source, translator, config, tmp_path):
        from odf import text as odf_text
        from odf import teletype
        from odf.opendocument import load

        out = tmp_path / "out.odt"
        translate_document(source, translator, "ru", "en", out_path=out, config=config)
        document = load(str(out))
        headings = document.getElementsByType(odf_text.H)
        paragraphs = document.getElementsByType(odf_text.P)
        spans = document.getElementsByType(odf_text.Span)
        assert headings and paragraphs and spans
        assert "категорирования" not in teletype.extractText(headings[0])
        assert teletype.extractText(spans[0]).strip()


# ====================================================================== routing
class TestFormatRouting:
    def test_unsupported_extension_is_rejected(self, translator, config, tmp_path):
        from localtr.docs.base import DocumentError
        from localtr.docs.service import handler_for

        path = tmp_path / "drawing.dwg"     # xlsx is supported now
        path.write_bytes(b"x")
        with pytest.raises(DocumentError):
            handler_for(path, config)

    @pytest.mark.parametrize("fmt,suffix", [("txt", ".txt"), ("html", ".html"),
                                            ("docx", ".docx")])
    def test_cross_format_output(self, translator, config, tmp_path, fmt, suffix):
        source = tmp_path / "doc.txt"
        source.write_text("Правила категорирования объектов.", encoding="utf-8")
        result = translate_document(source, translator, "ru", "en",
                                    out_format=fmt, config=config)
        assert result.output.suffix == suffix
        assert result.output.exists() and result.output.stat().st_size > 0

    def test_same_format_is_the_default(self, translator, config, tmp_path):
        source = tmp_path / "doc.txt"
        source.write_text("Текст документа.", encoding="utf-8")
        result = translate_document(source, translator, "ru", "en", config=config)
        assert result.output.suffix == ".txt"

    def test_pdf_to_docx_rebuilds_tables(self, sample_pdf, translator, config, tmp_path):
        """The decree's multi-column table must survive as a real Word table."""
        import docx

        out = tmp_path / "decree.docx"
        translate_document(sample_pdf, translator, "ru", "en", out_format="docx",
                           out_path=out, config=config, use_glossary=False)
        document = docx.Document(str(out))

        assert len(document.tables) > 5
        wide = [t for t in document.tables if len(t.columns) >= 3]
        assert wide, "the significance-criteria table was not reconstructed"

        filled = sum(1 for t in document.tables for row in t.rows
                     for cell in row.cells if cell.text.strip())
        assert filled > 50, f"only {filled} cells carry text"

        text = "\n".join(p.text for p in document.paragraphs)
        assert "категорирования" not in text
        assert len(text) > 2000


class TestOutputNaming:
    """The name must say which way it was translated and never overwrite a
    previous run - "_translated" did neither."""

    def test_direction_is_in_the_name(self):
        from datetime import datetime

        from localtr.docs.base import output_suffix_for

        when = datetime(2026, 5, 21, 14, 30, 22)
        assert output_suffix_for("en", when=when) == "_20260521_143022_eng"
        assert output_suffix_for("ru", when=when) == "_20260521_143022_rus"

    def test_the_timestamp_can_be_switched_off(self):
        from localtr.docs.base import output_suffix_for

        assert output_suffix_for("ru", stamp=False) == "_rus"

    def test_two_runs_do_not_collide(self, tmp_path, translator, config):
        source = tmp_path / "notice.txt"
        source.write_text("Правила категорирования.", encoding="utf-8")
        first = translate_document(source, translator, "ru", "en", config=config)
        time.sleep(1.1)                     # the stamp has one-second resolution
        second = translate_document(source, translator, "ru", "en", config=config)
        assert first.output != second.output
        assert first.output.exists() and second.output.exists()

    def test_the_result_lands_beside_the_source(self, tmp_path, translator, config):
        nested = tmp_path / "some" / "folder"
        nested.mkdir(parents=True)
        source = nested / "notice.txt"
        source.write_text("Правила категорирования.", encoding="utf-8")
        result = translate_document(source, translator, "ru", "en", config=config)
        assert result.output.parent == nested


class TestPdfLayout:
    def test_intervening_line_prevents_merge(self):
        from localtr.docs.pdf_handler import PdfLine, PdfSpan, _group_paragraphs

        line_a = PdfLine([PdfSpan("Line A", 10.0, "font", 0, 0, (40, 100, 200, 113))], (40, 100, 200, 113))
        line_b = PdfLine([PdfSpan("Line B", 10.0, "font", 0, 0, (40, 114, 500, 126))], (40, 114, 500, 126))
        line_c = PdfLine([PdfSpan("Line C", 10.0, "font", 0, 0, (40, 127, 200, 140))], (40, 127, 200, 140))

        paras = _group_paragraphs([line_a, line_c], column=(40, 250), all_lines=[line_a, line_b, line_c])
        assert len(paras) == 2
        assert paras[0] == [line_a]
        assert paras[1] == [line_c]

    def test_spurious_columns_not_detected_in_prose(self):
        import pymupdf
        from localtr.docs.pdf_handler import PdfLine, PdfSpan, _column_starts

        rows = []
        for y in range(100, 300, 20):
            if y in (100, 140, 180):
                r = [
                    PdfLine([PdfSpan("word1", 10.0, "f", 0, 0, (40, y, 240, y + 12))], (40, y, 240, y + 12)),
                    PdfLine([PdfSpan("word2", 10.0, "f", 0, 0, (258, y, 500, y + 12))], (258, y, 500, y + 12)),
                ]
            else:
                r = [
                    PdfLine([PdfSpan("continuous long prose line", 10.0, "f", 0, 0, (40, y, 500, y + 12))], (40, y, 500, y + 12))
                ]
            rows.append(r)
        page_rect = pymupdf.Rect(0, 0, 600, 800)
        starts = _column_starts(rows, min_rows=3, page_rect=page_rect, band=50)
        assert starts == []

    def test_mask_text_highlights_on_page(self):
        import pymupdf
        from localtr.docs.pdf_handler import PdfHandler, PdfLine, PdfSpan, PdfUnit, Segment

        doc = pymupdf.open()
        page = doc.new_page(width=600, height=800)
        highlight_rect = pymupdf.Rect(50, 100, 200, 114)
        page.draw_rect(highlight_rect, color=None, fill=(0.94, 0.94, 0.94))
        line = PdfLine([PdfSpan("Some text", 10.0, "f", 0, 0, (50, 100, 200, 114))], (50, 100, 200, 114))
        unit = PdfUnit(0, [line], "body", (50, 200))
        segment = Segment(key="u0", text="Some text", kind="body", inline=None, ref=unit)

        handler = PdfHandler("dummy.pdf", config={})
        handler.doc = doc
        handler._mask_text_highlights(page, [segment])

        pix = page.get_pixmap(clip=highlight_rect)
        assert pix.pixel(10, 5) == (255, 255, 255)

