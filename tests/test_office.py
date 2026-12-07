"""XLSX and PPTX: the words change, nothing else does.

The user's requirement for these formats was blunt - "главное чтобы всё
соблюдалось форматирование" - so these tests are mostly about what must NOT
move: merged ranges, column widths, number formats, formulas, charts, run
fonts and colours, table geometry, bullet levels.

The XLSX handler rewrites the package's string parts and copies the rest of
the zip byte for byte, so the strongest assertion available is exactly that:
every non-string part of the output is identical to the input.
"""
from __future__ import annotations

import zipfile
import pytest

from localtr.docs.service import translate_document
from tests.make_fixture_office import make_pptx, make_xlsx

pytest.importorskip("openpyxl")
pytest.importorskip("pptx")


@pytest.fixture
def workbook(tmp_path):
    return make_xlsx(tmp_path / "workbook.xlsx")


@pytest.fixture
def deck(tmp_path):
    return make_pptx(tmp_path / "deck.pptx")


def translated(source, translator, config):
    return translate_document(source, translator, "ru", "en", config=config).output


# ======================================================================= XLSX
class TestXlsx:
    def test_the_words_are_translated(self, workbook, translator, config):
        from openpyxl import load_workbook

        out = load_workbook(translated(workbook, translator, config))
        joined = " ".join(str(c.value) for row in out["Реестр"].iter_rows()
                          for c in row if c.value)
        assert "Сведения" not in joined
        assert "Svedeniya" in joined or "Agregat" in joined

    def test_every_non_string_part_is_untouched(self, workbook, translator, config):
        """The promise of the zip-level approach, stated as an assertion."""
        result = translated(workbook, translator, config)
        with zipfile.ZipFile(workbook) as before, zipfile.ZipFile(result) as after:
            assert set(before.namelist()) == set(after.namelist())
            for name in before.namelist():
                if name == "xl/sharedStrings.xml" or name.startswith("xl/worksheets/"):
                    continue
                assert before.read(name) == after.read(name), f"{name} changed"

    def test_the_chart_survives(self, workbook, translator, config):
        result = translated(workbook, translator, config)
        with zipfile.ZipFile(result) as zf:
            assert any(n.startswith("xl/charts/") for n in zf.namelist())

    def test_formulas_are_not_translated(self, workbook, translator, config):
        from openpyxl import load_workbook

        out = load_workbook(translated(workbook, translator, config))
        assert out["Реестр"]["C6"].value == "=SUM(C3:C5)"

    def test_layout_attributes_survive(self, workbook, translator, config):
        from openpyxl import load_workbook

        before = load_workbook(workbook)["Реестр"]
        after = load_workbook(translated(workbook, translator, config))["Реестр"]
        assert [str(r) for r in after.merged_cells.ranges] == \
               [str(r) for r in before.merged_cells.ranges]
        assert after.column_dimensions["A"].width == before.column_dimensions["A"].width
        assert after.freeze_panes == before.freeze_panes
        assert after["C3"].number_format == before["C3"].number_format

    def test_fonts_and_fills_survive(self, workbook, translator, config):
        from openpyxl import load_workbook

        before = load_workbook(workbook)["Реестр"]["A1"]
        after = load_workbook(translated(workbook, translator, config))["Реестр"]["A1"]
        assert (after.font.name, after.font.size, after.font.bold) == \
               (before.font.name, before.font.size, before.font.bold)
        assert after.alignment.horizontal == before.alignment.horizontal

    def test_sheet_names_are_left_alone(self, workbook, translator, config):
        """Renaming a sheet breaks every formula and chart that references it."""
        from openpyxl import load_workbook

        out = load_workbook(translated(workbook, translator, config))
        assert out.sheetnames == ["Реестр", "Примечания"]

    def test_the_output_is_a_workbook(self, workbook, translator, config):
        assert translated(workbook, translator, config).suffix == ".xlsx"

    def test_a_spreadsheet_is_never_converted_away(self, workbook, translator, config):
        """Asking for PDF must not silently produce a rebuilt document."""
        result = translate_document(workbook, translator, "ru", "en",
                                    out_format="pdf", config=config)
        assert result.output.suffix == ".xlsx"

    def test_xlsx_image_blobs_and_replacement(self, workbook, tmp_path):
        import io
        import zipfile
        from PIL import Image
        from localtr.docs.xlsx_handler import XlsxHandler

        img_buf = io.BytesIO()
        Image.new("RGB", (60, 30), color="blue").save(img_buf, format="PNG")
        img_bytes = img_buf.getvalue()

        pkg_path = tmp_path / "sheet_with_img.xlsx"
        with zipfile.ZipFile(workbook) as src, zipfile.ZipFile(pkg_path, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
            dst.writestr("xl/media/image1.png", img_bytes)

        handler = XlsxHandler(pkg_path)
        handler.load()
        blobs = list(handler.image_blobs())
        assert len(blobs) == 1
        part_name, data = blobs[0]
        assert part_name == "xl/media/image1.png"
        assert data == img_bytes

        new_img_buf = io.BytesIO()
        Image.new("RGB", (60, 30), color="red").save(new_img_buf, format="PNG")
        new_bytes = new_img_buf.getvalue()
        handler.replace_image(part_name, new_bytes)

        out_path = tmp_path / "sheet_saved.xlsx"
        handler.save(out_path)
        with zipfile.ZipFile(out_path) as zf:
            assert zf.read("xl/media/image1.png") == new_bytes

    def test_xlsx_translate_images_in_dispatches(self, workbook, tmp_path, translator, config):
        import io
        import zipfile
        from PIL import Image
        from localtr.docs.xlsx_handler import XlsxHandler
        from localtr.docs.images import translate_images_in

        img_buf = io.BytesIO()
        Image.new("RGB", (60, 30), color="white").save(img_buf, format="PNG")
        pkg_path = tmp_path / "sheet_for_img_tr.xlsx"
        with zipfile.ZipFile(workbook) as src, zipfile.ZipFile(pkg_path, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
            dst.writestr("xl/media/image1.png", img_buf.getvalue())

        handler = XlsxHandler(pkg_path)
        handler.load()
        count = translate_images_in(handler, translator, "ru", "en", config)
        assert count >= 0



# ======================================================================= PPTX
class TestPptx:
    def test_the_words_are_translated(self, deck, translator, config):
        from pptx import Presentation

        out = Presentation(str(translated(deck, translator, config)))
        title = out.slides[0].shapes.title.text
        assert "Отчёт" not in title and title.strip()

    def test_slide_and_shape_counts_are_unchanged(self, deck, translator, config):
        from pptx import Presentation

        before, after = Presentation(str(deck)), Presentation(
            str(translated(deck, translator, config)))
        assert len(after.slides) == len(before.slides)
        for a, b in zip(after.slides, before.slides):
            assert len(a.shapes) == len(b.shapes)

    def test_run_formatting_survives(self, deck, translator, config):
        from pptx import Presentation
        from pptx.util import Pt

        out = Presentation(str(translated(deck, translator, config)))
        box = [s for s in out.slides[1].shapes
               if s.has_text_frame and not s.has_table
               and s != out.slides[1].shapes.title][0]
        runs = [r for r in box.text_frame.paragraphs[0].runs if r.text.strip()]
        assert runs[0].font.bold is True
        assert runs[0].font.size == Pt(18)
        assert str(runs[0].font.color.rgb) == "B8674A"

    def test_bullet_levels_survive(self, deck, translator, config):
        from pptx import Presentation

        before = Presentation(str(deck)).slides[0].placeholders[1].text_frame
        after = Presentation(str(translated(deck, translator, config))) \
            .slides[0].placeholders[1].text_frame
        assert [p.level for p in after.paragraphs] == [p.level for p in before.paragraphs]

    def test_table_geometry_survives(self, deck, translator, config):
        from pptx import Presentation

        def table_of(prs):
            return [s for s in prs.slides[1].shapes if s.has_table][0].table

        before = table_of(Presentation(str(deck)))
        after = table_of(Presentation(str(translated(deck, translator, config))))
        assert (len(after.rows), len(after.columns)) == \
               (len(before.rows), len(before.columns))
        assert [c.width for c in after.columns] == [c.width for c in before.columns]
        assert after.cell(1, 1).text == before.cell(1, 1).text      # "3" is a number

    def test_table_text_is_translated(self, deck, translator, config):
        from pptx import Presentation

        table = [s for s in Presentation(
            str(translated(deck, translator, config))).slides[1].shapes
            if s.has_table][0].table
        assert "Наименование" not in table.cell(0, 0).text

    def test_speaker_notes_are_translated(self, deck, translator, config):
        from pptx import Presentation

        out = Presentation(str(translated(deck, translator, config)))
        notes = out.slides[0].notes_slide.notes_text_frame.text
        assert notes.strip() and "Заметки" not in notes

    def test_notes_can_be_switched_off(self, deck, translator, config):
        from pptx import Presentation

        config.set("documents.translate_notes", False)
        out = Presentation(str(translated(deck, translator, config)))
        assert "Заметки" in out.slides[0].notes_slide.notes_text_frame.text

    def test_the_output_is_a_deck(self, deck, translator, config):
        assert translated(deck, translator, config).suffix == ".pptx"

    def test_image_blobs_extracted_and_replaced(self, tmp_path):
        import io
        from PIL import Image
        from pptx import Presentation
        from pptx.util import Inches
        from localtr.docs.pptx_handler import PptxHandler

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        buf = io.BytesIO()
        Image.new("RGB", (60, 40), color="red").save(buf, format="PNG")
        buf.seek(0)
        slide.shapes.add_picture(buf, Inches(1), Inches(1), Inches(2), Inches(2))
        pptx_path = tmp_path / "img_test.pptx"
        prs.save(str(pptx_path))

        handler = PptxHandler(pptx_path)
        handler.load()
        blobs = list(handler.image_blobs())
        assert len(blobs) >= 1
        part, data = blobs[0]
        assert len(data) > 0

        new_buf = io.BytesIO()
        Image.new("RGB", (60, 40), color="blue").save(new_buf, format="PNG")
        handler.replace_image(part, new_buf.getvalue())
        out_path = tmp_path / "img_test_out.pptx"
        handler.save(out_path)

        out_handler = PptxHandler(out_path)
        out_handler.load()
        out_blobs = list(out_handler.image_blobs())
        assert out_blobs[0][1] == new_buf.getvalue()

    def test_translate_images_in_pptx_dispatches(self, tmp_path, translator, config):
        import io
        from PIL import Image
        from pptx import Presentation
        from pptx.util import Inches
        from localtr.docs.pptx_handler import PptxHandler
        from localtr.docs.images import translate_images_in

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        buf = io.BytesIO()
        Image.new("RGB", (80, 40), color="white").save(buf, format="PNG")
        buf.seek(0)
        slide.shapes.add_picture(buf, Inches(1), Inches(1), Inches(2), Inches(2))
        pptx_path = tmp_path / "deck_img.pptx"
        prs.save(str(pptx_path))

        handler = PptxHandler(pptx_path)
        handler.load()
        count = translate_images_in(handler, translator, "ru", "en", config)
        assert count >= 0


class TestLegacyFormats:
    """DOC/XLS/PPT need LibreOffice; without it the message must be clear."""

    @pytest.mark.parametrize("extension", [".doc", ".xls", ".ppt"])
    def test_they_are_accepted_as_input(self, extension):
        from localtr.docs.service import SUPPORTED_INPUT

        assert extension in SUPPORTED_INPUT

    @pytest.mark.parametrize("extension", [".doc", ".xls", ".ppt"])
    def test_a_missing_converter_is_reported_clearly(self, extension, tmp_path,
                                                     translator, config):
        from localtr.docs.convert import converter_available

        if converter_available():
            pytest.skip("LibreOffice is installed; nothing to report")
        source = tmp_path / f"legacy{extension}"
        source.write_bytes(b"\xd0\xcf\x11\xe0")          # OLE2 magic
        with pytest.raises(Exception) as excinfo:
            translate_document(source, translator, "ru", "en", config=config)
        assert "LibreOffice" in str(excinfo.value) or "converter" in str(excinfo.value)
