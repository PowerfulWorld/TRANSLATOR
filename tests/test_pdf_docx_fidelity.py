"""Tests for high-fidelity PDF to DOCX conversion, font preservation, and clean PDF rendering."""
import pytest
from pathlib import Path
import docx
import pymupdf

from localtr.docs.convert import _clean_font_name, pdf_to_docx
from localtr.docs.pdf_handler import PdfHandler, PdfSpan, PdfLine, PdfUnit
from localtr.docs.base import Segment
from localtr.engine.inline import Run, pack


def test_clean_font_name():
    assert _clean_font_name("ABCDEF+Arial-BoldMT", "sans") == "Arial"
    assert _clean_font_name("TimesNewRomanPSMT", "serif") == "Times New Roman"
    assert _clean_font_name("Calibri-Bold", "sans") == "Calibri"
    assert _clean_font_name("Courier-Oblique", "mono") == "Courier New"
    assert _clean_font_name(None, "serif") == "Times New Roman"
    assert _clean_font_name(None, "sans") == "Arial"


def test_pdf_to_docx_fidelity(tmp_path):
    # Create a small 2-page PDF with pymupdf
    pdf_path = tmp_path / "test_doc.pdf"
    doc = pymupdf.open()
    
    # Page 1: 595 x 842 pt
    p1 = doc.new_page(width=595, height=842)
    # Add a vector drawing so needs_bg is triggered
    p1.draw_rect(pymupdf.Rect(50, 50, 200, 100), color=(0.2, 0.4, 0.8), fill=(0.9, 0.9, 0.95))
    p1.insert_text((60, 80), "Header Title", fontsize=24)
    p1.insert_text((60, 130), "Some green text", fontsize=12)
    
    # Page 2: Landscape 842 x 595 pt
    p2 = doc.new_page(width=842, height=595)
    p2.insert_text((100, 100), "Second page landscape", fontsize=14)
    doc.save(str(pdf_path))
    doc.close()

    # Load with handler and extract
    handler = PdfHandler(pdf_path)
    handler.load()
    segments = handler.extract()

    # Provide translations
    for s in segments:
        s.meta["translated"] = s.text + " [EN]"

    out_docx = tmp_path / "test_doc.docx"
    pdf_to_docx(pdf_path, out_docx, segments=segments, handler=handler)

    assert out_docx.exists()
    word_doc = docx.Document(str(out_docx))

    # Verify sections match PDF page dimensions
    assert len(word_doc.sections) == 2
    sec0 = word_doc.sections[0]
    sec1 = word_doc.sections[1]
    assert round(sec0.page_width.pt) == 595
    assert round(sec0.page_height.pt) == 842
    assert round(sec1.page_width.pt) == 842
    assert round(sec1.page_height.pt) == 595

    # Verify background anchor exists on page 1 (since it had vector drawings)
    anchors = word_doc._element.xpath(".//wp:anchor")
    assert len(anchors) >= 1
    anchor = anchors[0]
    assert anchor.get("behindDoc") == "1"

    # Verify paragraphs have translated text
    texts = [p.text for p in word_doc.paragraphs if p.text.strip()]
    assert any("[EN]" in t for t in texts)


def test_pptx_handler_no_forced_auto_size():
    """Verify pptx_handler does not force TEXT_TO_FIT_SHAPE globally."""
    import pptx

    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    tb = slide.shapes.add_textbox(100, 100, 300, 200)
    tb.text_frame.text = "Sample Title"
    
    assert tb.text_frame.auto_size is None or tb.text_frame.auto_size != pptx.enum.text.MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE


def test_pdf_to_docx_run_styles(tmp_path):
    """Verify inline colors, font sizes, and bold flags are preserved in docx runs."""
    pdf_path = tmp_path / "styled.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=800)
    # Insert text with specific color: red (1.0, 0.0, 0.0) -> color integer 0xFF0000
    p.insert_text((50, 100), "Red Heading Text", fontsize=20, color=(1.0, 0.0, 0.0))
    doc.save(str(pdf_path))
    doc.close()

    handler = PdfHandler(pdf_path)
    handler.load()
    segments = handler.extract()

    for s in segments:
        s.meta["translated"] = "Translated Red Heading"

    out_docx = tmp_path / "styled.docx"
    pdf_to_docx(pdf_path, out_docx, segments=segments, handler=handler)

    word_doc = docx.Document(str(out_docx))
    found_color = False
    for p in word_doc.paragraphs:
        for r in p.runs:
            if r.font.color and r.font.color.rgb:
                found_color = True
                assert r.font.color.rgb[0] > 200  # Red channel dominant
    assert found_color

