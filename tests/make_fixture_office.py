"""Build the XLSX and PPTX fixtures used by tests/test_office.py.

Each fixture carries the things a translator is most likely to destroy: merged
cells, column widths, number formats, a formula, a chart, rich text inside one
cell, and on the slide side a table, a bulleted list, mixed run formatting and
speaker notes.  If any of those come back changed, the fidelity test fails.
"""
from __future__ import annotations

from pathlib import Path


def make_xlsx(target: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "Реестр"

    ws["A1"] = "Сведения о залогодателе"
    ws["A1"].font = Font(name="Times New Roman", size=14, bold=True, color="FF1F3864")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.merge_cells("A1:D1")

    headers = ["Наименование", "Количество", "Стоимость", "Примечание"]
    thin = Side(style="thin", color="FF999999")
    for column, title in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=column, value=title)
        cell.font = Font(bold=True, size=11)
        cell.fill = PatternFill("solid", fgColor="FFDCE6F1")
        cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        cell.alignment = Alignment(horizontal="center", wrap_text=True)

    rows = [
        ("Агрегат сварочный самоходный", 3, 1250000.5, "в наличии"),
        ("Бульдозер гусеничный", 1, 4800000.0, "передан в залог"),
        ("Комплект запасных частей", 12, 75300.25, "при наличии"),
    ]
    for index, row in enumerate(rows, start=3):
        for column, value in enumerate(row, start=1):
            cell = ws.cell(row=index, column=column, value=value)
            cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
            if column == 3:
                cell.number_format = '#,##0.00\\ "руб."'

    ws["A6"] = "Итого"
    ws["A6"].font = Font(bold=True)
    ws["C6"] = "=SUM(C3:C5)"                    # must survive verbatim
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["D"].width = 22
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A3"

    chart = BarChart()
    chart.title = "Стоимость имущества"
    chart.add_data(Reference(ws, min_col=3, min_row=2, max_row=5), titles_from_data=True)
    ws.add_chart(chart, "F3")

    second = wb.create_sheet("Примечания")
    second["A1"] = "Документ составлен в двух экземплярах"
    second["A2"] = "Ответственный: отдел материально-технического снабжения"

    target.parent.mkdir(parents=True, exist_ok=True)
    wb.save(target)
    return target


def make_pptx(target: Path) -> Path:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    prs = Presentation()

    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Отчёт о состоянии залога"
    body = slide.placeholders[1].text_frame
    body.text = "Первый пункт повестки"
    for text, level in (("Второй пункт повестки", 1), ("Третий пункт", 2)):
        paragraph = body.add_paragraph()
        paragraph.text = text
        paragraph.level = level
    slide.notes_slide.notes_text_frame.text = "Заметки докладчика для первого слайда"

    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = "Перечень имущества"
    table = slide2.shapes.add_table(
        3, 3, Inches(0.5), Inches(1.8), Inches(9), Inches(2)).table
    data = [
        ("Наименование", "Количество", "Состояние"),
        ("Агрегат сварочный", "3", "исправен"),
        ("Бульдозер гусеничный", "1", "в ремонте"),
    ]
    for r, row in enumerate(data):
        for c, value in enumerate(row):
            table.cell(r, c).text = value

    box = slide2.shapes.add_textbox(Inches(0.5), Inches(4.2), Inches(9), Inches(1))
    frame = box.text_frame
    paragraph = frame.paragraphs[0]
    run_a = paragraph.add_run()
    run_a.text = "Важно: "
    run_a.font.bold = True
    run_a.font.size = Pt(18)
    run_a.font.color.rgb = RGBColor(0xB8, 0x67, 0x4A)
    run_b = paragraph.add_run()
    run_b.text = "сведения подлежат проверке"
    run_b.font.italic = True
    run_b.font.size = Pt(14)

    target.parent.mkdir(parents=True, exist_ok=True)
    prs.save(target)
    return target


if __name__ == "__main__":
    here = Path(__file__).resolve().parent / "_fixtures"
    print(make_xlsx(here / "workbook.xlsx"))
    print(make_pptx(here / "deck.pptx"))
