"""Build the rich DOCX fixture used by the formatting-fidelity tests.

It deliberately contains every feature the specification calls out, modelled on
the Russian government decree sample: large bold headings, justified body text
with first-line indents and 1.5 spacing, small-print notes, bulleted and
numbered lists, coloured/bold/italic fragments inside one paragraph, real
hyperlinks, real Word footnotes, a three-column table with merged cells and
explicit column widths, and headers/footers carrying PAGE/NUMPAGES fields.
"""
from __future__ import annotations

import sys
from pathlib import Path

import docx
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

FOOTNOTES_CT = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"
)

FOOTNOTES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:footnote w:type="separator" w:id="-1"><w:p><w:pPr><w:spacing w:after="0" w:line="240" \
w:lineRule="auto"/></w:pPr><w:r><w:separator/></w:r></w:p></w:footnote>
  <w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:pPr><w:spacing w:after="0" \
w:line="240" w:lineRule="auto"/></w:pPr><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>
  <w:footnote w:id="1">
    <w:p>
      <w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>
      <w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>
      <w:r><w:rPr><w:sz w:val="16"/></w:rPr><w:t xml:space="preserve"> Прекращение \
функционирования означает полную остановку процесса.</w:t></w:r>
    </w:p>
  </w:footnote>
  <w:footnote w:id="2">
    <w:p>
      <w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>
      <w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>
      <w:r><w:rPr><w:sz w:val="16"/></w:rPr><w:t xml:space="preserve"> Нарушение \
функционирования означает частичную деградацию сервиса.</w:t></w:r>
    </w:p>
  </w:footnote>
</w:footnotes>
"""


def add_field(paragraph, instruction: str) -> None:
    """Insert a Word field (PAGE, NUMPAGES) as a proper fldChar run sequence."""
    run = paragraph.add_run()
    begin = run._r.makeelement(qn("w:fldChar"), {qn("w:fldCharType"): "begin"})
    run._r.append(begin)

    run = paragraph.add_run()
    instr = run._r.makeelement(qn("w:instrText"), {qn("xml:space"): "preserve"})
    instr.text = f" {instruction} "
    run._r.append(instr)

    run = paragraph.add_run()
    sep = run._r.makeelement(qn("w:fldChar"), {qn("w:fldCharType"): "separate"})
    run._r.append(sep)

    run = paragraph.add_run("1")

    run = paragraph.add_run()
    end = run._r.makeelement(qn("w:fldChar"), {qn("w:fldCharType"): "end"})
    run._r.append(end)


def add_hyperlink(paragraph, url: str, text: str):
    part = paragraph.part
    r_id = part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = paragraph._p.makeelement(qn("w:hyperlink"), {qn("r:id"): r_id})
    run = paragraph._p.makeelement(qn("w:r"), {})
    r_pr = paragraph._p.makeelement(qn("w:rPr"), {})
    style = paragraph._p.makeelement(qn("w:rStyle"), {qn("w:val"): "Hyperlink"})
    color = paragraph._p.makeelement(qn("w:color"), {qn("w:val"): "0563C1"})
    underline = paragraph._p.makeelement(qn("w:u"), {qn("w:val"): "single"})
    r_pr.append(style); r_pr.append(color); r_pr.append(underline)
    run.append(r_pr)
    t = paragraph._p.makeelement(qn("w:t"), {})
    t.text = text
    run.append(t)
    link.append(run)
    paragraph._p.append(link)
    return link


def add_footnote_ref(paragraph, footnote_id: int) -> None:
    run = paragraph.add_run()
    r_pr = run._r.makeelement(qn("w:rPr"), {})
    style = run._r.makeelement(qn("w:rStyle"), {qn("w:val"): "FootnoteReference"})
    vert = run._r.makeelement(qn("w:vertAlign"), {qn("w:val"): "superscript"})
    r_pr.append(style); r_pr.append(vert)
    run._r.append(r_pr)
    ref = run._r.makeelement(qn("w:footnoteReference"), {qn("w:id"): str(footnote_id)})
    run._r.append(ref)


def attach_footnotes(document) -> None:
    package = document.part.package
    part = Part(PackURI("/word/footnotes.xml"), FOOTNOTES_CT,
                FOOTNOTES_XML.encode("utf-8"), package)
    document.part.relate_to(part, RT.FOOTNOTES)


def build(out_path: Path) -> Path:
    document = docx.Document()

    section = document.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.0)

    # ---------------- header / footer ----------------
    header_p = section.header.paragraphs[0]
    header_p.text = "Постановление Правительства РФ от 8 февраля 2018 г. N 127"
    header_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    header_run = header_p.runs[0]
    header_run.font.size = Pt(10)
    header_run.font.name = "Times New Roman"
    header_run.italic = True

    footer_p = section.footer.paragraphs[0]
    footer_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = footer_p.add_run("Система ГАРАНТ — страница ")
    run.font.size = Pt(9)
    add_field(footer_p, "PAGE")
    run = footer_p.add_run(" из ")
    run.font.size = Pt(9)
    add_field(footer_p, "NUMPAGES")

    # ---------------- title ----------------
    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_after = Pt(12)
    run = title.add_run(
        "Правила категорирования объектов критической информационной инфраструктуры"
    )
    run.bold = True
    run.font.size = Pt(16)
    run.font.name = "Times New Roman"
    run.font.color.rgb = RGBColor(0x1F, 0x3B, 0x73)

    # ---------------- justified body with mixed runs ----------------
    body = document.add_paragraph()
    body.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    body.paragraph_format.first_line_indent = Cm(1.25)
    body.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    body.paragraph_format.space_after = Pt(6)
    run = body.add_run("В соответствии с пунктом 1 части 2 статьи 6 Федерального закона ")
    run.font.size = Pt(12); run.font.name = "Times New Roman"
    run = body.add_run("«О безопасности критической информационной инфраструктуры»")
    run.italic = True; run.font.size = Pt(12); run.font.name = "Times New Roman"
    run = body.add_run(" Правительство Российской Федерации ")
    run.font.size = Pt(12); run.font.name = "Times New Roman"
    run = body.add_run("постановляет")
    run.bold = True; run.font.size = Pt(12); run.font.name = "Times New Roman"
    run = body.add_run(":")
    run.font.size = Pt(12); run.font.name = "Times New Roman"

    # ---------------- paragraph with footnote refs ----------------
    noted = document.add_paragraph()
    noted.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    run = noted.add_run("Прекращение")
    run.font.size = Pt(12)
    add_footnote_ref(noted, 1)
    run = noted.add_run(" или нарушение")
    run.font.size = Pt(12)
    add_footnote_ref(noted, 2)
    run = noted.add_run(" функционирования объекта влечёт категорирование.")
    run.font.size = Pt(12)

    # ---------------- hyperlink ----------------
    link_p = document.add_paragraph()
    link_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = link_p.add_run("Текст нормативного акта опубликован по адресу: ")
    run.font.size = Pt(12)
    add_hyperlink(link_p, "http://ivo.garant.ru/document/redirect/71876120/0",
                  "официальный портал правовой информации")
    run = link_p.add_run(" (по состоянию на 4 июля 2023 г.).")
    run.font.size = Pt(12)

    # ---------------- lists ----------------
    for text in ("объекты информационных систем;",
                 "объекты информационно-телекоммуникационных сетей;",
                 "объекты автоматизированных систем управления."):
        p = document.add_paragraph(text, style="List Bullet")
        p.runs[0].font.size = Pt(12)
    for text in ("Определить перечень объектов;",
                 "Провести категорирование;",
                 "Направить сведения в федеральный орган."):
        p = document.add_paragraph(text, style="List Number")
        p.runs[0].font.size = Pt(12)

    # ---------------- small print ----------------
    note = document.add_paragraph()
    note.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    note.paragraph_format.left_indent = Cm(1.0)
    run = note.add_run(
        "Информация об изменениях: пункт 3 изменён с 24 апреля 2019 г. — "
        "постановление Правительства России от 13 апреля 2019 г. N 452."
    )
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x60, 0x60, 0x60)

    # ---------------- table with merged cells ----------------
    document.add_paragraph()
    table = document.add_table(rows=4, cols=3)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    widths = (Cm(6.0), Cm(5.5), Cm(5.5))

    headers = ("Показатель", "III категория", "II категория")
    for index, text in enumerate(headers):
        cell = table.cell(0, index)
        cell.text = text
        para = cell.paragraphs[0]
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.runs[0].bold = True
        para.runs[0].font.size = Pt(11)

    rows = [
        ("Причинение ущерба жизни и здоровью людей (человек)",
         "более или равно 1, но менее или равно 50", "более 50, но менее или равно 500"),
        ("Прекращение или нарушение функционирования объектов обеспечения жизнедеятельности",
         "в пределах территории одного муниципального образования",
         "выход за пределы территории одного муниципального образования"),
        ("Отсутствие доступа к государственной услуге", "", ""),
    ]
    for r_index, row in enumerate(rows, start=1):
        for c_index, text in enumerate(row):
            cell = table.cell(r_index, c_index)
            cell.text = text
            if cell.paragraphs[0].runs:
                cell.paragraphs[0].runs[0].font.size = Pt(10)

    # merge the last row's two right-hand cells, and column 1 across rows 2-3
    table.cell(3, 1).merge(table.cell(3, 2))
    table.cell(3, 1).text = "оценивается в максимальном допустимом времени недоступности"
    table.cell(3, 1).paragraphs[0].runs[0].font.size = Pt(10)

    for row in table.rows:
        for index, cell in enumerate(row.cells):
            cell.width = widths[index]

    # ---------------- second section, landscape ----------------
    new_section = document.add_section(WD_SECTION.NEW_PAGE)
    new_section.orientation = 1                      # landscape
    new_section.page_width, new_section.page_height = Cm(29.7), Cm(21.0)
    tail = document.add_paragraph()
    tail.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = tail.add_run("Председатель Правительства Российской Федерации Д. Медведев")
    run.font.size = Pt(12); run.bold = True

    attach_footnotes(document)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(out_path))
    return out_path


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else \
        Path(__file__).resolve().parent / "fixtures" / "rich_sample.docx"
    print("written:", build(target))
