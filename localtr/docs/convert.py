"""Format conversion for the cases where output format != input format.

By default a translated document is written back in its own format, which is
the only way to keep the original layout.  When the user asks for a different
container these builders produce the closest faithful equivalent:

* DOCX -> PDF   through Microsoft Word if present, else LibreOffice
* PDF  -> DOCX  paragraphs with their fonts and alignment, plus real Word
                tables - ruled ones from pdfplumber, borderless ones rebuilt
                from the column layout the PDF handler detected
* any  -> HTML  a styled document that keeps headings, paragraphs and lists
* any  -> TXT   plain text, paragraph structure preserved
"""
from __future__ import annotations

import html as html_module
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger("docs.convert")


class ConversionError(RuntimeError):
    pass


# ----------------------------------------------------------------------
def docx_to_pdf(source: Path, target: Path) -> Path:
    """Word first (best fidelity), LibreOffice second."""
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            return _powershell_word_export(source, target)
        except Exception as exc:
            log.warning("Word export failed (%s), trying LibreOffice", exc)
    return _office_convert(source, target, "pdf")


def _powershell_word_export(source: Path, target: Path) -> Path:
    """Drive Word through PowerShell COM - no pywin32 dependency needed."""
    script = (
        "$w = New-Object -ComObject Word.Application; $w.Visible = $false; "
        "$w.DisplayAlerts = 0; "
        f"$d = $w.Documents.Open('{source}', $false, $true); "
        f"$d.SaveAs2('{target}', 17); $d.Close($false); $w.Quit()"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=300,
    )
    if not target.exists():
        raise ConversionError(f"Word could not export the PDF: {result.stderr[:400]}")
    return target


def _office_convert(source: Path, target: Path, fmt: str) -> Path:
    binary = _find_soffice()
    if not binary:
        if os.name == "nt" and fmt == "pdf" and source.suffix.lower() in (".docx", ".doc"):
            return _powershell_word_export(source, target)
        raise ConversionError(
            "no converter available: install Microsoft Word or LibreOffice "
            "(see docs/INSTALL.md)"
        )
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            [binary, "--headless", "--norestore", "--convert-to", fmt,
             "--outdir", tmp, str(source)],
            capture_output=True, timeout=600, check=False,
        )
        produced = Path(tmp) / (source.stem + "." + fmt)
        if not produced.exists():
            raise ConversionError(f"LibreOffice produced no {fmt} for {source.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(produced, target)
    return target


def office_convert(source: Path, fmt: str, out_dir: Path | None = None) -> Path:
    """Convert a file to ``fmt`` with LibreOffice, returning the new path.

    Used for the legacy binary formats - DOC, XLS, PPT - which have no
    in-place story at all.  Public wrapper over the private helper so the
    handlers do not reach into a private name.
    """
    source = Path(source)
    out_dir = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="localtr_conv_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{source.stem}.{fmt}"
    return _office_convert(source, target, fmt)


def converter_available() -> bool:
    """True when LibreOffice is installed - legacy formats need it."""
    return _find_soffice() is not None


def _find_soffice() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice", "/usr/local/bin/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def _clean_font_name(raw_font: str | None, family: str = "sans") -> str:
    """Map raw PDF font name to a universally supported clean Word font family."""
    import re
    if not raw_font:
        return "Times New Roman" if family == "serif" else ("Courier New" if family == "mono" else "Arial")
    name = re.sub(r"^[A-Z]{6}\+", "", raw_font).strip()
    low = name.lower()
    if "times" in low or "roman" in low:
        return "Times New Roman"
    if "calibri" in low:
        return "Calibri"
    if "aptos" in low:
        return "Aptos"
    if "arial" in low or "helvetica" in low:
        return "Arial"
    if "segoe" in low:
        return "Segoe UI"
    if "tahoma" in low:
        return "Tahoma"
    if "verdana" in low:
        return "Verdana"
    if "roboto" in low:
        return "Roboto"
    if "georgia" in low:
        return "Georgia"
    if "garamond" in low:
        return "Garamond"
    if "courier" in low:
        return "Courier New"
    if "consolas" in low or "consol" in low:
        return "Consolas"
    if "gothic" in low:
        return "Century Gothic"
    if "cambria" in low:
        return "Cambria"
    if family == "serif":
        return "Times New Roman"
    if family == "mono":
        return "Courier New"
    return "Arial"


def _embed_background(paragraph, img_path: Path, width_pt: float, height_pt: float, page_idx: int) -> None:
    """Embed page background image behind document text using Word DrawingML anchor."""
    from docx.oxml import parse_xml
    from docx.shared import Pt

    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.line_spacing = 1.0
    run = paragraph.add_run()
    run.add_picture(str(img_path), width=Pt(width_pt), height=Pt(height_pt))

    inline = run._r.xpath(".//wp:inline")
    if not inline:
        return
    inline_elem = inline[0]
    graphic = inline_elem.find("{http://schemas.openxmlformats.org/drawingml/2006/main}graphic")
    extent = inline_elem.find("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent")
    cx = extent.get("cx") if extent is not None else str(int(width_pt * 12700))
    cy = extent.get("cy") if extent is not None else str(int(height_pt * 12700))

    anchor_xml = f"""
    <wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
               xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
               distT="0" distB="0" distL="0" distR="0" allowOverlap="1" layoutInCell="1" locked="0" behindDoc="1" simplePos="0" relativeHeight="251658240">
      <wp:simplePos x="0" y="0"/>
      <wp:positionH relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionH>
      <wp:positionV relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionV>
      <wp:extent cx="{cx}" cy="{cy}"/>
      <wp:effectExtent l="0" t="0" r="0" b="0"/>
      <wp:wrapNone/>
      <wp:docPr id="{page_idx + 1}" name="PageBg_{page_idx + 1}"/>
      <wp:cNvGraphicFramePr>
        <a:graphicFrameLocks noChangeAspect="1"/>
      </wp:cNvGraphicFramePr>
    </wp:anchor>
    """
    anchor = parse_xml(anchor_xml)
    if graphic is not None:
        anchor.append(graphic)
    drawing = inline_elem.getparent()
    drawing.remove(inline_elem)
    drawing.append(anchor)


# ----------------------------------------------------------------------
def _escape_xml(text: str) -> str:
    """Escape text for inclusion in OpenXML."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', '&quot;')


def _build_textbox_xml(
    shape_id: int, x_emu: int, y_emu: int, w_emu: int, h_emu: int,
    jc_val: str, runs_xml: str,
) -> str:
    """Build a WordprocessingShape textbox XML element."""
    return f"""
    <w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
         xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
         xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
         xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
      <w:drawing>
        <wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="{251658240 + shape_id}"
                   behindDoc="0" locked="0" layoutInCell="0" allowOverlap="1">
          <wp:simplePos x="0" y="0"/>
          <wp:positionH relativeFrom="page">
            <wp:posOffset>{x_emu}</wp:posOffset>
          </wp:positionH>
          <wp:positionV relativeFrom="page">
            <wp:posOffset>{y_emu}</wp:posOffset>
          </wp:positionV>
          <wp:extent cx="{w_emu}" cy="{h_emu}"/>
          <wp:effectExtent l="0" t="0" r="0" b="0"/>
          <wp:wrapNone/>
          <wp:docPr id="{shape_id}" name="TextBox {shape_id}"/>
          <wp:cNvGraphicFramePr>
            <a:graphicFrameLocks noChangeAspect="1"/>
          </wp:cNvGraphicFramePr>
          <a:graphic>
            <a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
              <wps:wsp>
                <wps:cNvSpPr txBox="1"/>
                <wps:spPr>
                  <a:xfrm>
                    <a:off x="{x_emu}" y="{y_emu}"/>
                    <a:ext cx="{w_emu}" cy="{h_emu}"/>
                  </a:xfrm>
                  <a:prstGeom prst="rect">
                    <a:avLst/>
                  </a:prstGeom>
                  <a:noFill/>
                  <a:ln><a:noFill/></a:ln>
                </wps:spPr>
                <wps:txbx>
                  <w:txbxContent>
                    <w:p>
                      <w:pPr>
                        <w:spacing w:line="240" w:lineRule="auto" w:before="0" w:after="0"/>
                        <w:jc w:val="{jc_val}"/>
                      </w:pPr>
                      {runs_xml}
                    </w:p>
                  </w:txbxContent>
                </wps:txbx>
                <wps:bodyPr wrap="square" lIns="25400" tIns="12700" rIns="25400" bIns="12700">
                  <a:spAutoFit/>
                </wps:bodyPr>
              </wps:wsp>
            </a:graphicData>
          </a:graphic>
        </wp:anchor>
      </w:drawing>
    </w:r>
    """


def _build_run_xml(text: str, font: str, sz_half_pt: int,
                   color_val: str, bold: bool = False, italic: bool = False,
                   shd_fill: str | None = None, underline: bool = False) -> str:
    """Build a single <w:r> XML element."""
    r_b = "<w:b/><w:bCs/>" if bold else ""
    r_i = "<w:i/><w:iCs/>" if italic else ""
    r_u = '<w:u w:val="single"/>' if underline else ""
    r_shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{shd_fill}"/>' if shd_fill else ""
    # Handle newlines inside text
    lines = text.split("\n")
    t_parts = []
    for li, line_str in enumerate(lines):
        if li > 0:
            t_parts.append("<w:br/>")
        if line_str:
            t_parts.append(f'<w:t xml:space="preserve">{_escape_xml(line_str)}</w:t>')
    return f"""
    <w:r>
      <w:rPr>
        <w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}"/>
        <w:sz w:val="{sz_half_pt}"/>
        {r_b}
        {r_i}
        {r_u}
        {r_shd}
        <w:color w:val="{color_val}"/>
      </w:rPr>
      {''.join(t_parts)}
    </w:r>
    """


def _color_hex(c: int, is_dark_page: bool) -> str:
    """Convert an integer color value to a 6-char hex string."""
    if c == 0xFFFFFF:
        return "FFFFFF"
    if c and (c & 0xFFFFFF) != 0:
        return f"{(c & 0xFFFFFF):06X}"
    return "FFFFFF" if is_dark_page else "000000"


def pdf_to_docx(source_pdf: Path, target: Path, segments=None,
                column_starts: dict[int, list[float]] | None = None,
                handler=None) -> Path:
    """Rebuild a translated PDF as a high-fidelity Word document.

    Uses two strategies depending on page content:

    1. **Visual pages** (OCR scans, brochures, slides with background artwork):
       Embeds a clean background image (text erased) and places translated text
       in absolutely-positioned floating WordprocessingShape textboxes (wps:wsp)
       at exact PDF coordinates.  This preserves 1-in-1 layout fidelity.

    2. **Text-only pages** (contracts, letters without background images):
       Uses flowable Word paragraphs with left/right indents and space-before
       matching the original PDF geometry.

    Preserves:
    - Section dimensions and margins matching the original PDF pages
    - Background artwork/graphics/drawings/stamps embedded cleanly behind text
    - True font families (Arial, Calibri, Segoe UI, Times New Roman, etc.)
    - Exact font size and text color (RGBColor) per run
    - Paragraph alignment, vertical spacing, and first-line indent
    - Real Word tables and borderless layout grids
    """
    import docx
    import pdfplumber
    import pymupdf
    import statistics
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    from ..engine.inline import Run, strip_tags
    from .pdf_handler import _alignment, _h_overlap

    alignment_map = {
        "left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
    }
    jc_map = {"left": "left", "center": "center", "right": "right", "justify": "both"}
    document = docx.Document()
    source_pdf, target = Path(source_pdf), Path(target)
    segments = list(segments or [])

    by_page: dict[int, list] = {}
    for segment in segments:
        unit = getattr(segment, "ref", None)
        if unit is not None and hasattr(unit, "page_no"):
            by_page.setdefault(unit.page_no, []).append(segment)

    # Calculate dominant font family and base body size
    family_counts = {"sans": 0, "serif": 0, "mono": 0}
    raw_sizes = []
    for s in segments:
        u = getattr(s, "ref", None)
        if u is not None:
            if hasattr(u, "dominant_size") and 6.0 <= u.dominant_size <= 30.0:
                raw_sizes.append(round(u.dominant_size, 1))
            if u.lines and u.lines[0].spans:
                fam = getattr(u.lines[0].spans[0], "family", "sans")
                family_counts[fam] = family_counts.get(fam, 0) + 1

    dominant_family = max(family_counts, key=family_counts.get) if any(family_counts.values()) else "sans"
    dominant_font_name = _clean_font_name(None, dominant_family)

    if raw_sizes:
        sorted_sizes = sorted(raw_sizes)
        low_idx = int(len(sorted_sizes) * 0.1)
        high_idx = max(1, int(len(sorted_sizes) * 0.9))
        mid = sorted_sizes[low_idx:high_idx] if high_idx > low_idx else sorted_sizes
        base_body_size = float(statistics.median(mid))
    else:
        base_body_size = 10.5

    # Base styling
    style = document.styles["Normal"]
    style.font.name = dominant_font_name
    style.font.size = Pt(base_body_size)

    try:
        pdf_doc = pymupdf.open(str(source_pdf))
    except Exception as exc:
        log.warning("pymupdf open failed (%s)", exc)
        pdf_doc = None

    try:
        plumber_pdf = pdfplumber.open(str(source_pdf))
    except Exception as exc:
        log.warning("pdfplumber open failed (%s)", exc)
        plumber_pdf = None

    num_pages = len(pdf_doc) if pdf_doc else (len(plumber_pdf.pages) if plumber_pdf else 1)

    with tempfile.TemporaryDirectory(prefix="localtr_pdf2docx_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        shape_id_counter = 1000

        for page_number in range(num_pages):
            mupdf_page = pdf_doc[page_number] if pdf_doc and page_number < len(pdf_doc) else None
            plumber_page = plumber_pdf.pages[page_number] if plumber_pdf and page_number < len(plumber_pdf.pages) else None

            pw = float(mupdf_page.rect.width) if mupdf_page else (float(plumber_page.width) if plumber_page else 595.3)
            ph = float(mupdf_page.rect.height) if mupdf_page else (float(plumber_page.height) if plumber_page else 841.9)

            if page_number == 0:
                section = document.sections[0]
            else:
                section = document.add_section()

            section.page_width = Pt(pw)
            section.page_height = Pt(ph)

            page_segments = sorted(by_page.get(page_number, []),
                                   key=lambda s: (round(s.ref.rect[1], 1), s.ref.rect[0]))

            # Check if page has visual background artwork / OCR scan
            is_ocr = page_number in getattr(handler, "_ocr_pages", ()) if handler else False
            has_text_blocks = len(mupdf_page.get_text("blocks")) > 0 if mupdf_page else True
            has_images = len(mupdf_page.get_images()) > 0 if mupdf_page else False
            has_drawings = len(mupdf_page.get_drawings()) > 0 if mupdf_page else False
            needs_bg = (is_ocr or has_images or has_drawings or not has_text_blocks) and mupdf_page is not None

            # Collect text highlight rects (small filled vector rects behind text)
            highlight_rects = []
            if mupdf_page:
                for d in mupdf_page.get_drawings():
                    fill = d.get("fill")
                    if fill and len(fill) >= 3 and d.get("color") is None:
                        d_rect = pymupdf.Rect(d["rect"])
                        if 4.0 <= d_rect.height <= 35.0 and (d_rect.width * d_rect.height) < 0.05 * (pw * ph):
                            r_byte = int(round(fill[0] * 255))
                            g_byte = int(round(fill[1] * 255))
                            b_byte = int(round(fill[2] * 255))
                            if (r_byte, g_byte, b_byte) != (255, 255, 255):
                                hex_fill = f"{r_byte:02X}{g_byte:02X}{b_byte:02X}"
                                highlight_rects.append((d_rect, hex_fill))

            if needs_bg:
                # ── ABSOLUTE-POSITIONING STRATEGY ──
                # Zero margins, background image + floating textboxes
                section.left_margin = Pt(0)
                section.right_margin = Pt(0)
                section.top_margin = Pt(0)
                section.bottom_margin = Pt(0)



                # Generate clean background image with text erased
                bg_file = tmp_path / f"bg_{page_number}.png"
                try:
                    clean_doc = pymupdf.open(str(source_pdf))
                    page_copy = clean_doc[page_number]
                    has_page_drawings = bool(page_copy.get_drawings())

                    if is_ocr and not has_text_blocks and has_page_drawings:
                        from .pdf_handler import strip_vector_glyphs
                        strip_vector_glyphs(page_copy)

                    for b in page_copy.get_text("blocks"):
                        page_copy.add_redact_annot(b[:4])
                    page_copy.apply_redactions(
                        images=pymupdf.PDF_REDACT_IMAGE_NONE,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                    )

                    if handler and hasattr(handler, "_mask_text_highlights"):
                        handler._mask_text_highlights(page_copy, page_segments)

                    # Seamlessly inpaint raster text areas instead of drawing crude colored rectangles
                    pix = page_copy.get_pixmap(dpi=150)
                    try:
                        import cv2
                        import numpy as np

                        img_bgr = cv2.imdecode(np.frombuffer(pix.tobytes("png"), np.uint8), cv2.IMREAD_COLOR)
                        if img_bgr is not None:
                            h_img, w_img = img_bgr.shape[:2]
                            scale_img = 150.0 / 72.0
                            mask = np.zeros((h_img, w_img), dtype=np.uint8)
                            has_mask = False

                            raster_images = []
                            for info in page_copy.get_image_info():
                                ib = pymupdf.Rect(info["bbox"])
                                if ib.width < page_copy.rect.width * 0.95 and ib.height < page_copy.rect.height * 0.95:
                                    raster_images.append(ib)

                            if raster_images:
                                target_lines = [
                                    line for segment in page_segments
                                    for line in getattr(segment.ref, "lines", [])
                                    if any(ib.contains(pymupdf.Point((line.bbox[0] + line.bbox[2]) / 2.0, (line.bbox[1] + line.bbox[3]) / 2.0)) for ib in raster_images)
                                ]
                            elif is_ocr or not has_text_blocks:
                                target_lines = [line for segment in page_segments for line in getattr(segment.ref, "lines", [])]
                            else:
                                target_lines = []

                            for line in target_lines:
                                b = line.bbox
                                bx0 = max(0, int(b[0] * scale_img) - 3)
                                by0 = max(0, int(b[1] * scale_img) - 3)
                                bx1 = min(w_img, int(b[2] * scale_img) + 3)
                                by1 = min(h_img, int(b[3] * scale_img) + 3)
                                if bx1 > bx0 and by1 > by0:
                                    cv2.rectangle(mask, (bx0, by0), (bx1, by1), 255, -1)
                                    has_mask = True

                            if has_mask:
                                clean_bgr = cv2.inpaint(img_bgr, mask, 3, cv2.INPAINT_TELEA)
                                cv2.imwrite(str(bg_file), clean_bgr)
                            else:
                                pix.save(str(bg_file))
                        else:
                            pix.save(str(bg_file))
                    except Exception as exc:
                        log.debug("OpenCV inpaint skipped for bg_%s: %s", page_number, exc)
                        pix.save(str(bg_file))

                    clean_doc.close()
                except Exception as exc:
                    log.warning("Vector page bg render failed (%s)", exc)
                    bg_file = None

                # Embed background image
                if bg_file and bg_file.exists():
                    bg_p = document.add_paragraph()
                    _embed_background(bg_p, bg_file, pw, ph, page_number)

                # Host paragraph for floating textboxes on this page
                host_p = document.add_paragraph()
                host_p.paragraph_format.space_before = Pt(0)
                host_p.paragraph_format.space_after = Pt(0)
                host_p.paragraph_format.line_spacing = 1.0
                # Determine if this is truly a dark page (dark background image or majority white text)
                is_dark_page = False
                if bg_file and bg_file.exists():
                    try:
                        import cv2
                        import numpy as np
                        bg_img = cv2.imread(str(bg_file), cv2.IMREAD_GRAYSCALE)
                        if bg_img is not None and bg_img.size > 0:
                            is_dark_page = bool(float(np.mean(bg_img)) < 110.0)
                    except Exception:
                        pass
                if not is_dark_page:
                    white_chars = 0
                    dark_chars = 0
                    for s in page_segments:
                        u = s.ref
                        for line in getattr(u, "lines", []):
                            for sp in getattr(line, "spans", []):
                                c = getattr(sp, "color", 0)
                                n = len(sp.text.strip())
                                if c == 0xFFFFFF:
                                    white_chars += n
                                elif c == 0:
                                    dark_chars += n
                                else:
                                    r_c = (c >> 16) & 0xFF
                                    g_c = (c >> 8) & 0xFF
                                    b_c = c & 0xFF
                                    if (r_c + g_c + b_c) > 500:
                                        white_chars += n
                                    elif (r_c + g_c + b_c) < 300:
                                        dark_chars += n
                    if (white_chars + dark_chars) > 0 and white_chars > dark_chars * 1.5:
                        is_dark_page = True

                for segment in page_segments:
                    text = _segment_text(segment, strip_tags)
                    if not text:
                        continue

                    unit = segment.ref
                    x0, y0, x1, y1 = unit.rect
                    align, indent = _alignment(unit)

                    if getattr(unit, "align_bullet", None):
                        bx0, by0, bx1, by1 = unit.align_bullet
                        x0 = bx1 + 8.0

                    # Determine right limit: avoid crossing into adjacent columns or cards
                    right_limit = pw - 15.0
                    for other in page_segments:
                        if other is segment:
                            continue
                        ox0, oy0, ox1, oy1 = other.ref.rect
                        if ox0 >= x1 - 5.0:
                            v_overlap = max(0.0, min(y1, oy1) - max(y0, oy0))
                            if v_overlap > 2.0 or (oy0 <= y1 + 10.0 and oy1 >= y0 - 10.0):
                                right_limit = min(right_limit, ox0 - 5.0)

                    # Ensure right limit is never narrower than the original segment width
                    right_limit = max(right_limit, x1 + 10.0)

                    if align == "center":
                        col_x0 = unit.column[0] if (unit.column and unit.column[1] > unit.column[0] + 50) else x0
                        w_pt = max(40.0, min(right_limit - x0, max((x1 - x0) * 1.20, right_limit - col_x0)))
                    else:
                        w_pt = max(25.0, right_limit - x0)

                    # Compute available vertical space before next segment directly below
                    vert_gap = ph - y1
                    for other in page_segments:
                        if other is segment:
                            continue
                        ox0, oy0, ox1, oy1 = other.ref.rect
                        if oy0 >= y0 + 2.0:
                            h_overlap = max(0.0, min(x0 + w_pt, ox1) - max(x0, ox0))
                            h_overlap_col = _h_overlap(unit.column[0], unit.column[1], ox0, ox1) > 0.1 if (unit.column and unit.column[1] > unit.column[0]) else False
                            if h_overlap > 5.0 or h_overlap_col:
                                vert_gap = min(vert_gap, max(0.0, oy0 - y1))

                    extra_h = max(0.0, min(12.0, vert_gap - 1.5))
                    h_pt = max(8.0, min(max(8.0, (y1 - y0) + extra_h), (y1 - y0) + max(0.0, vert_gap - 1.0)))

                    # Scale font size down slightly if translated text expanded significantly
                    orig_len = max(1, len(segment.text.strip()))
                    trans_len = max(1, len(text.strip()))
                    font_scale = 1.0
                    if trans_len > orig_len * 1.25:
                        font_scale = max(0.80, (orig_len / trans_len) ** 0.50)

                    x_emu = int(x0 * 12700)
                    y_emu = int(max(0.0, y0 - 1.0) * 12700)
                    w_emu = int(w_pt * 12700)
                    h_emu = int(h_pt * 12700)

                    shape_id_counter += 1
                    jc_val = jc_map.get(align, "left")

                    # Check if this segment intersects any highlight rect
                    u_rect = pymupdf.Rect(unit.rect)
                    seg_shd_fill = None
                    for h_rect, h_fill in highlight_rects:
                        if h_rect.intersects(u_rect):
                            seg_shd_fill = h_fill
                            break

                    # Build runs XML
                    runs = []
                    if handler and getattr(segment, "inline", None) and segment.inline.has_markup:
                        translated = (segment.meta or {}).get("translated") or segment.text
                        runs = handler.unpack(segment, translated)

                    runs_xml_parts = []
                    if not runs:
                        first_span = unit.lines[0].spans[0] if (unit.lines and unit.lines[0].spans) else None
                        raw_f = getattr(first_span, "font", None)
                        fam = getattr(first_span, "family", "sans")
                        r_font = _clean_font_name(raw_f, fam)
                        r_sz = int(round(unit.dominant_size * font_scale * 2))
                        c = getattr(first_span, "color", 0) if first_span else 0
                        r_col = _color_hex(c, is_dark_page)
                        r_b = bool(first_span and first_span.bold_italic[0])
                        r_i = bool(first_span and first_span.bold_italic[1])
                        runs_xml_parts.append(_build_run_xml(text, r_font, r_sz, r_col, r_b, r_i, shd_fill=seg_shd_fill, underline=False))
                    else:
                        for run in runs:
                            if not run.text:
                                continue
                            rs = run.style if isinstance(run.style, tuple) and len(run.style) >= 5 else None
                            raw_f = None
                            if run.payload and hasattr(run.payload, "font"):
                                raw_f = run.payload.font
                            elif unit.lines and unit.lines[0].spans:
                                raw_f = unit.lines[0].spans[0].font
                            r_fam = rs[0] if rs else dominant_family
                            r_font = _clean_font_name(raw_f, r_fam)
                            r_sz = int(round((rs[3] if rs else unit.dominant_size) * font_scale * 2))
                            c = rs[4] if rs else 0
                            r_col = _color_hex(c, is_dark_page)
                            r_b = bool(rs and rs[1])
                            r_i = bool(rs and rs[2])
                            r_u = bool(len(rs) >= 6 and rs[5])
                            runs_xml_parts.append(_build_run_xml(run.text, r_font, r_sz, r_col, r_b, r_i, shd_fill=seg_shd_fill, underline=r_u))

                    inner_runs_xml = "".join(runs_xml_parts)
                    wsp_xml = _build_textbox_xml(
                        shape_id_counter, x_emu, y_emu, w_emu, h_emu,
                        jc_val, inner_runs_xml,
                    )
                    from docx.oxml import parse_xml
                    r_elem = parse_xml(wsp_xml)
                    host_p._element.append(r_elem)

            else:
                # ── FLOWABLE-PARAGRAPH STRATEGY for text-only pages ──
                if page_segments:
                    min_x = min(s.ref.rect[0] for s in page_segments)
                    min_y = min(s.ref.rect[1] for s in page_segments)
                    max_x = max(s.ref.rect[2] for s in page_segments)
                    max_y = max(s.ref.rect[3] for s in page_segments)
                    section.left_margin = Pt(max(18.0, min(54.0, min_x)))
                    section.right_margin = Pt(max(18.0, min(54.0, pw - max_x)))
                    section.top_margin = Pt(max(18.0, min(54.0, min_y)))
                    section.bottom_margin = Pt(max(18.0, min(54.0, ph - max_y)))
                else:
                    section.left_margin = Pt(36.0)
                    section.right_margin = Pt(36.0)
                    section.top_margin = Pt(36.0)
                    section.bottom_margin = Pt(36.0)

                margin_left = section.left_margin.pt

                tables = plumber_page.find_tables() if plumber_page else []
                starts = (column_starts or {}).get(page_number, [])
                if not tables and len(starts) >= 2 and page_segments:
                    grid = _borderless_grid(page_segments, starts,
                                            _PageBox(0.0, float(pw)))
                    if grid:
                        _emit_grid(document, grid, font_name=dominant_font_name)
                        continue

                claimed: set[int] = set()
                table_content: list[tuple[object, dict]] = []
                for table in tables:
                    cells: dict[tuple[int, int], list[str]] = {}
                    for row_index, row in enumerate(table.rows):
                        for column_index, cell in enumerate(row.cells):
                            if cell is None:
                                continue
                            for index, segment in enumerate(page_segments):
                                if index in claimed:
                                    continue
                                if _inside(segment.ref.rect, cell, tolerance=3.0):
                                    claimed.add(index)
                                    cells.setdefault((row_index, column_index), []).append(
                                        _segment_text(segment, strip_tags))
                    if any(cells.values()):
                        table_content.append((table, cells))

                emitted_tables = 0
                prev_bottom = None
                for index, segment in enumerate(page_segments):
                    if index in claimed:
                        while (emitted_tables < len(table_content)
                               and table_content[emitted_tables][0].bbox[1] <= segment.ref.rect[1]):
                            _emit_table(document, *table_content[emitted_tables], font_name=dominant_font_name)
                            emitted_tables += 1
                        continue
                    text = _segment_text(segment, strip_tags)
                    if not text:
                        continue

                    unit = segment.ref
                    paragraph = document.add_paragraph()
                    align, indent = _alignment(unit)
                    paragraph.alignment = alignment_map.get(align, WD_ALIGN_PARAGRAPH.LEFT)

                    # Exact spacing from PDF geometry
                    dy = max(0.0, unit.rect[1] - prev_bottom) if prev_bottom is not None else 2.0
                    p_before = Pt(min(36.0, max(0.0, dy * 0.4)))
                    paragraph.paragraph_format.space_before = p_before
                    paragraph.paragraph_format.space_after = Pt(2.0)
                    paragraph.paragraph_format.line_spacing = 1.15

                    # Set left/right indents matching PDF text position
                    x0 = unit.rect[0]
                    x1 = unit.rect[2]
                    left_indent_pt = max(0.0, x0 - margin_left)
                    right_indent_pt = max(0.0, pw - section.right_margin.pt - x1)
                    if align in ("left", "justify"):
                        if left_indent_pt > 4.0:
                            paragraph.paragraph_format.left_indent = Pt(left_indent_pt)
                        if len(unit.lines) > 1 and right_indent_pt > 20.0:
                            paragraph.paragraph_format.right_indent = Pt(right_indent_pt)
                        if indent > 1.0:
                            paragraph.paragraph_format.first_line_indent = Pt(indent)
                    prev_bottom = unit.rect[3]

                    u_rect = pymupdf.Rect(unit.rect)
                    seg_shd_fill = None
                    for h_rect, h_fill in highlight_rects:
                        if h_rect.intersects(u_rect):
                            seg_shd_fill = h_fill
                            break

                    runs = []
                    if handler and getattr(segment, "inline", None) and segment.inline.has_markup:
                        translated = (segment.meta or {}).get("translated") or segment.text
                        runs = handler.unpack(segment, translated)
                    if not runs:
                        first_span = unit.lines[0].spans[0] if (unit.lines and unit.lines[0].spans) else None
                        span_style = (
                            getattr(first_span, "family", dominant_family),
                            first_span.bold_italic[0] if first_span else False,
                            first_span.bold_italic[1] if first_span else False,
                            first_span.size if first_span else getattr(unit, "dominant_size", base_body_size),
                            getattr(first_span, "color", 0) if first_span else 0,
                            None,
                            False,
                        )
                        runs = [Run(text, style=span_style, payload=first_span)]

                    for run in runs:
                        if not run.text:
                            continue
                        r = paragraph.add_run(run.text)
                        rs = run.style if isinstance(run.style, tuple) and len(run.style) >= 5 else None

                        raw_font = None
                        if run.payload and hasattr(run.payload, "font"):
                            raw_font = run.payload.font
                        elif unit.lines and unit.lines[0].spans:
                            raw_font = unit.lines[0].spans[0].font

                        r_family = rs[0] if rs else dominant_family
                        r.font.name = _clean_font_name(raw_font, r_family)
                        r_size = rs[3] if rs else getattr(unit, "dominant_size", base_body_size)
                        r.font.size = Pt(max(5.0, min(72.0, r_size)))

                        if seg_shd_fill:
                            rPr = r._r.get_or_add_rPr()
                            shd = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{seg_shd_fill}"/>')
                            rPr.append(shd)

                        if rs:
                            r.bold = bool(rs[1])
                            r.italic = bool(rs[2])
                            if len(rs) >= 7 and rs[6]:
                                r.font.superscript = True
                            if len(rs) >= 6 and rs[5]:
                                r.font.underline = True
                            c = rs[4]
                            if c == 0xFFFFFF:
                                r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                            elif c and (c & 0xFFFFFF) != 0:
                                cr = (c >> 16) & 0xFF
                                cg = (c >> 8) & 0xFF
                                cb = c & 0xFF
                                if cr > 15 or cg > 15 or cb > 15:
                                    r.font.color.rgb = RGBColor(cr, cg, cb)
                            elif len(rs) >= 6 and rs[5]:
                                r.font.color.rgb = RGBColor(0x05, 0x63, 0xC1)

                while emitted_tables < len(table_content):
                    _emit_table(document, *table_content[emitted_tables], font_name=dominant_font_name)
                    emitted_tables += 1

    if pdf_doc:
        pdf_doc.close()
    if plumber_pdf:
        plumber_pdf.close()

    target.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(target))
    return target


def _segment_text(segment, strip_tags) -> str:
    translated = (segment.meta or {}).get("translated") or segment.text
    return strip_tags(translated).strip()


def _borderless_grid(segments, column_starts: list[float], page_rect) -> list[list[list[str]]]:
    """Reconstruct a table that has no drawn rules, from the layout we detected.

    pdfplumber cannot see such a table: its ``lines`` strategy finds nothing,
    and its ``text`` strategy also "finds" one on every page of justified prose.
    The PDF handler already knows where the real column boundaries are - the x
    positions where text starts while other text sits to its left, repeated
    across rows - so the grid is rebuilt from that instead.
    """
    from ..engine.inline import strip_tags

    if len(column_starts) < 2:
        return []

    edges = [page_rect.x0] + list(column_starts) + [page_rect.x1]
    bands = [(edges[i], edges[i + 1]) for i in range(len(edges) - 1)]

    placed: list[tuple[float, int, str, bool]] = []
    for segment in segments:
        text = _segment_text(segment, strip_tags)
        if not text:
            continue
        rect = segment.ref.rect
        spans_all = (rect[2] - rect[0]) > (page_rect.x1 - page_rect.x0) * 0.7
        centre = (rect[0] + rect[2]) / 2
        column = 0
        for index, (left, right) in enumerate(bands):
            if left - 1 <= centre <= right + 1:
                column = index
                break
        placed.append((rect[1], column, text, spans_all))
    if not placed:
        return []

    placed.sort(key=lambda item: (item[0], item[1]))
    rows: list[list[list[str]]] = []
    row_tops: list[float] = []
    for top, column, text, spans_all in placed:
        if not rows or top - row_tops[-1] > 4.0:
            rows.append([[] for _ in bands])
            row_tops.append(top)
        if spans_all:
            rows[-1][0].append(text)
        else:
            rows[-1][column].append(text)

    # drop bands nothing ever landed in
    used = [index for index in range(len(bands))
            if any(row[index] for row in rows)]
    if len(used) < 2:
        return []
    return [[row[index] for index in used] for row in rows]


def _emit_grid(document, grid: list[list[list[str]]], font_name: str = "Arial") -> None:
    """Write a reconstructed borderless table."""
    from docx.shared import Pt

    rows, columns = len(grid), len(grid[0])
    word_table = document.add_table(rows=rows, cols=columns)
    word_table.style = "Table Grid"
    for row_index, row in enumerate(grid):
        for column_index, pieces in enumerate(row):
            cell = word_table.cell(row_index, column_index)
            cell.text = " ".join(pieces).strip()
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.font.name = font_name
                    run.font.size = Pt(9.5)
    document.add_paragraph()


def _emit_table(document, table, cells: dict, font_name: str = "Arial") -> None:
    """Write one pdfplumber table into the document with its translated cells."""
    from docx.shared import Emu, Pt

    rows = len(table.rows)
    columns = max((len(r.cells) for r in table.rows), default=0)
    if not rows or not columns:
        return

    word_table = document.add_table(rows=rows, cols=columns)
    word_table.style = "Table Grid"
    for (row_index, column_index), pieces in cells.items():
        if row_index >= rows or column_index >= columns:
            continue
        cell = word_table.cell(row_index, column_index)
        cell.text = " ".join(pieces).strip()
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.font.name = font_name
                run.font.size = Pt(9.5)

    # column widths in the original proportions (1 pt = 12700 EMU)
    first_row = table.rows[0]
    for column_index, box in enumerate(first_row.cells):
        if box is None or column_index >= columns:
            continue
        width = Emu(int((box[2] - box[0]) * 12700))
        for row in word_table.rows:
            row.cells[column_index].width = width
    document.add_paragraph()


class _PageBox:
    """Minimal stand-in for a page rectangle."""

    def __init__(self, x0: float, x1: float):
        self.x0, self.x1 = x0, x1


def _inside(rect, box, tolerance: float = 2.0) -> bool:
    """A block belongs to a cell when its centre is in it.

    Full containment is too strict: our blocks routinely stick a point or two
    past a drawn rule, and a translated line can be a little wider than the
    original.
    """
    centre_x = (rect[0] + rect[2]) / 2
    centre_y = (rect[1] + rect[3]) / 2
    return (box[0] - tolerance <= centre_x <= box[2] + tolerance
            and box[1] - tolerance <= centre_y <= box[3] + tolerance)


# ----------------------------------------------------------------------
def blocks_to_docx(blocks: list[tuple[str, str]], target: Path) -> Path:
    """(kind, text) pairs -> a plain but properly styled Word document."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    document = docx.Document()
    for kind, text in blocks:
        if kind == "heading":
            document.add_heading(text, level=2)
        elif kind == "list_item":
            document.add_paragraph(text, style="List Bullet")
        else:
            paragraph = document.add_paragraph(text)
            paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(target))
    return target


def blocks_to_html(blocks: list[tuple[str, str]], target: Path, title: str = "") -> Path:
    parts = [
        "<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
        f"<title>{html_module.escape(title)}</title>",
        "<style>body{font-family:'Times New Roman',serif;font-size:12pt;max-width:46em;"
        "margin:2em auto;line-height:1.4;padding:0 1em}"
        "p{text-align:justify;text-indent:1.25em;margin:.3em 0}"
        "h1,h2,h3{text-align:center}li{margin:.2em 0}</style>",
        "</head>", "<body>",
    ]
    in_list = False
    for kind, text in blocks:
        escaped = html_module.escape(text)
        if kind == "list_item":
            if not in_list:
                parts.append("<ul>")
                in_list = True
            parts.append(f"<li>{escaped}</li>")
            continue
        if in_list:
            parts.append("</ul>")
            in_list = False
        if kind == "heading":
            parts.append(f"<h2>{escaped}</h2>")
        else:
            parts.append(f"<p>{escaped}</p>")
    if in_list:
        parts.append("</ul>")
    parts += ["</body>", "</html>"]

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="") as fh:
        fh.write("\n".join(parts))
    return target


def blocks_to_txt(blocks: list[tuple[str, str]], target: Path) -> Path:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="") as fh:
        fh.write("\n\n".join(text for _kind, text in blocks if text.strip()))
    return target
