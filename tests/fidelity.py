"""Formatting fingerprints used to prove that translation preserved layout.

A fingerprint is everything about a document *except* the characters: section
setup, paragraph properties, the sequence of run formats inside each paragraph,
list numbering, table geometry and merges, hyperlink targets, field codes,
footnotes.  Translating must leave the fingerprint bit-identical; the test
suite diffs source against output and fails on the first difference.

Run *counts* are deliberately not compared - the handler splits and clones runs
as the translated wording requires - so the comparison collapses runs of equal
formatting into a sequence of formatting states.
"""
from __future__ import annotations

from pathlib import Path

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def q(tag: str) -> str:
    prefix, _, local = tag.partition(":")
    return f"{{{W}}}{local}" if prefix == "w" else f"{{{R}}}{local}"


def _val(element, tag: str, attr: str = "w:val"):
    child = element.find(q(tag)) if element is not None else None
    return child.get(q(attr)) if child is not None else None


def _run_format(run: etree._Element) -> tuple:
    """Formatting state of a run, ignoring its text."""
    r_pr = run.find(q("w:rPr"))
    if r_pr is None:
        return ()
    keep = ("w:rStyle", "w:rFonts", "w:b", "w:bCs", "w:i", "w:iCs", "w:u", "w:strike",
            "w:color", "w:sz", "w:szCs", "w:highlight", "w:vertAlign", "w:spacing",
            "w:caps", "w:smallCaps", "w:shd", "w:lang")
    state = []
    for tag in keep:
        child = r_pr.find(q(tag))
        if child is None:
            continue
        attrs = {k.split("}")[-1]: v for k, v in sorted(child.attrib.items())}
        state.append((tag, tuple(sorted(attrs.items()))))
    return tuple(state)


def _paragraph_format(paragraph: etree._Element) -> dict:
    p_pr = paragraph.find(q("w:pPr"))
    data: dict = {
        "style": _val(p_pr, "w:pStyle"),
        "jc": _val(p_pr, "w:jc"),
        "outline": _val(p_pr, "w:outlineLvl"),
    }
    if p_pr is not None:
        ind = p_pr.find(q("w:ind"))
        if ind is not None:
            data["ind"] = tuple(sorted(
                (k.split("}")[-1], v) for k, v in ind.attrib.items()))
        spacing = p_pr.find(q("w:spacing"))
        if spacing is not None:
            data["spacing"] = tuple(sorted(
                (k.split("}")[-1], v) for k, v in spacing.attrib.items()))
        num_pr = p_pr.find(q("w:numPr"))
        if num_pr is not None:
            data["num"] = (_val(num_pr, "w:numId"), _val(num_pr, "w:ilvl"))
        borders = p_pr.find(q("w:pBdr"))
        if borders is not None:
            data["pBdr"] = etree.tostring(borders, encoding="unicode")
        shd = p_pr.find(q("w:shd"))
        if shd is not None:
            data["shd"] = tuple(sorted(
                (k.split("}")[-1], v) for k, v in shd.attrib.items()))
    return data


def _run_sequence(paragraph: etree._Element) -> list:
    """Collapsed sequence of run formats, plus the field/footnote markers."""
    states: list = []
    for node in paragraph.iter():
        if node.tag == q("w:r"):
            has_text = any(
                child.tag in (q("w:t"), q("w:tab"), q("w:br"), q("w:cr")) for child in node
            )
            marks = []
            for child in node:
                local = child.tag.split("}")[-1]
                if local in ("fldChar", "instrText", "footnoteReference",
                             "endnoteReference", "drawing", "pict", "object", "sym"):
                    marks.append(local + ":" + (child.get(q("w:id")) or
                                                child.get(q("w:fldCharType")) or ""))
            if not has_text and not marks:
                continue
            state = (_run_format(node), tuple(marks))
            if not states or states[-1] != state:
                states.append(state)
    return states


def _hyperlinks(root: etree._Element) -> list:
    return [h.get(q("r:id")) for h in root.iter(q("w:hyperlink"))]


def _table_geometry(table: etree._Element) -> dict:
    grid = [c.get(q("w:w")) for c in table.iter(q("w:gridCol"))]
    rows = []
    for tr in table.findall(q("w:tr")):
        cells = []
        for tc in tr.findall(q("w:tc")):
            tc_pr = tc.find(q("w:tcPr"))
            cells.append({
                "w": _val(tc_pr, "w:tcW", "w:w"),
                "span": _val(tc_pr, "w:gridSpan"),
                "vmerge": (tc_pr.find(q("w:vMerge")) is not None
                           and (_val(tc_pr, "w:vMerge") or "continue")) if tc_pr is not None else None,
                "valign": _val(tc_pr, "w:vAlign"),
                "borders": etree.tostring(tc_pr.find(q("w:tcBorders")), encoding="unicode")
                if tc_pr is not None and tc_pr.find(q("w:tcBorders")) is not None else None,
            })
        rows.append(cells)
    return {"grid": grid, "rows": rows,
            "style": _val(table.find(q("w:tblPr")), "w:tblStyle")}


def _sections(body: etree._Element) -> list:
    out = []
    for sect in body.iter(q("w:sectPr")):
        size = sect.find(q("w:pgSz"))
        margins = sect.find(q("w:pgMar"))
        out.append({
            "size": tuple(sorted((k.split("}")[-1], v) for k, v in size.attrib.items()))
            if size is not None else None,
            "margins": tuple(sorted((k.split("}")[-1], v) for k, v in margins.attrib.items()))
            if margins is not None else None,
            "cols": _val(sect, "w:cols", "w:num"),
        })
    return out


def docx_fingerprint(path: str | Path) -> dict:
    """Everything about the document except its characters."""
    import docx

    document = docx.Document(str(path))
    body = document.element.body

    paragraphs = []
    for paragraph in body.iter(q("w:p")):
        paragraphs.append({
            "fmt": _paragraph_format(paragraph),
            "runs": _run_sequence(paragraph),
            "in_table": _in_table(paragraph),
        })

    parts: dict = {}
    for part in document.part.package.parts:
        name = str(getattr(part, "partname", ""))
        if name in ("/word/footnotes.xml", "/word/endnotes.xml"):
            root = etree.fromstring(part._blob)
            parts[name] = [
                {"id": note.get(q("w:id")), "type": note.get(q("w:type")),
                 "paragraphs": [_paragraph_format(p) for p in note.iter(q("w:p"))]}
                for note in root
            ]

    headers = []
    for section in document.sections:
        for attr in ("header", "footer", "even_page_header", "even_page_footer",
                     "first_page_header", "first_page_footer"):
            try:
                container = getattr(section, attr)
            except Exception:
                continue
            element = getattr(container, "_element", None)
            if element is None:
                continue
            headers.append({
                "which": attr,
                "paragraphs": [
                    {"fmt": _paragraph_format(p), "runs": _run_sequence(p)}
                    for p in element.iter(q("w:p"))
                ],
            })

    external = sorted(
        rel.target_ref for rel in document.part.rels.values() if rel.is_external
    )

    return {
        "sections": _sections(body),
        "paragraphs": paragraphs,
        "tables": [_table_geometry(t) for t in body.iter(q("w:tbl"))],
        "hyperlink_rels": _hyperlinks(body),
        "external_targets": external,
        "notes": parts,
        "headers": headers,
        "styles_count": len(document.styles),
    }


def _in_table(paragraph: etree._Element) -> bool:
    parent = paragraph.getparent()
    while parent is not None:
        if parent.tag == q("w:tbl"):
            return True
        parent = parent.getparent()
    return False


def diff_fingerprints(a: dict, b: dict, path: str = "") -> list[str]:
    """Human-readable list of differences (empty means identical)."""
    problems: list[str] = []
    if type(a) is not type(b):
        return [f"{path}: type {type(a).__name__} != {type(b).__name__}"]
    if isinstance(a, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a:
                problems.append(f"{path}.{key}: missing in source")
            elif key not in b:
                problems.append(f"{path}.{key}: missing in output")
            else:
                problems += diff_fingerprints(a[key], b[key], f"{path}.{key}")
    elif isinstance(a, (list, tuple)):
        if len(a) != len(b):
            problems.append(f"{path}: length {len(a)} != {len(b)}")
        for index, (x, y) in enumerate(zip(a, b)):
            problems += diff_fingerprints(x, y, f"{path}[{index}]")
    elif a != b:
        problems.append(f"{path}: {a!r} != {b!r}")
    return problems


# ----------------------------------------------------------------------
def pdf_fingerprint(path: str | Path) -> dict:
    """Geometry, fonts, links and vector art of a PDF - everything but the glyphs."""
    import pymupdf

    doc = pymupdf.open(str(path))
    pages = []
    links: list[str] = []
    for page in doc:
        sizes: dict[str, int] = {}
        for block in page.get_text("dict")["blocks"]:
            if block["type"] != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    key = f"{round(span['size'], 1)}"
                    sizes[key] = sizes.get(key, 0) + len(span["text"].strip())
        links += [l["uri"] for l in page.get_links() if l.get("uri")]
        pages.append({
            "size": (round(page.rect.width, 1), round(page.rect.height, 1)),
            "rotation": page.rotation,
            "drawings": len(page.get_drawings()),
            "images": len(page.get_images(full=True)),
            "font_sizes": sorted(sizes),
        })
    result = {"page_count": doc.page_count, "pages": pages, "links": sorted(links)}
    doc.close()
    return result
