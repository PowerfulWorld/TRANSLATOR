"""Run the acceptance checks on the regression document.

Every criterion the customer wrote down, verified mechanically against the
file that failed.  Kept in the repo rather than in a scratch folder because a
criterion that is only checked once is a criterion that regresses.

    python tools/acceptance.py path/to/2025-011-177243-480.pdf

Uses the mock backend on purpose: it transliterates every Cyrillic letter it
sees, which is exactly how the real model corrupted this document, so it is
the harshest available adversary for the parts these checks care about.  It
says nothing about translation *quality* - only about what must survive it.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def cells(doc):
    import pymupdf

    return [pymupdf.Rect(d["rect"]) for page in doc for d in page.get_drawings()
            if d.get("items") and d["items"][0][0] == "re"
            and d["rect"].width > 4 and d["rect"].height > 4]


def overflowing(doc) -> list[str]:
    """Lines whose text leaves the grid cell it belongs to."""
    import pymupdf

    escaped = []
    for page in doc:
        rects = [pymupdf.Rect(d["rect"]) for d in page.get_drawings()
                 if d.get("items") and d["items"][0][0] == "re"
                 and d["rect"].width > 10 and d["rect"].height > 5]
        if not rects:
            continue
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                box = pymupdf.Rect(line["bbox"])
                cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
                owners = [r for r in rects if r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1]
                if not owners:
                    continue
                cell = min(owners, key=lambda r: r.width * r.height)
                dx = max(0, cell.x0 - box.x0) + max(0, box.x1 - cell.x1)
                dy = max(0, cell.y0 - box.y0) + max(0, box.y1 - cell.y1)
                if dx > 1.0 or dy > 1.0:
                    escaped.append("".join(s["text"] for s in line["spans"])[:40])
    return escaped


def main() -> int:
    source_arg = sys.argv[1] if len(sys.argv) > 1 else \
        r"C:\Users\345\Desktop\2025-011-177243-480.pdf"
    original = Path(source_arg)
    if not original.exists():
        print(f"not found: {original}")
        return 2

    os.environ.setdefault("APPDATA", tempfile.mkdtemp(prefix="localtr_acc_"))
    import pymupdf

    from localtr.config import get_config
    from localtr.docs.service import translate_document
    from localtr.engine import literals
    from localtr.engine.pipeline import build_translator

    cfg = get_config()
    cfg.set("model.backend", "mock")

    work = Path(tempfile.mkdtemp(prefix="acc_"))
    working = work / original.name
    shutil.copy(original, working)

    result = translate_document(working, build_translator(), "ru", "en", config=cfg)

    src, out = pymupdf.open(original), pymupdf.open(result.output)
    src_text = "\n".join(p.get_text() for p in src)
    out_text = "\n".join(p.get_text() for p in out)

    checks: list[tuple[bool, str, str]] = []

    src_cells, out_cells = cells(src), cells(out)
    checks.append((
        len(src_cells) == len(out_cells) and all(
            abs(a.x0 - b.x0) < 0.5 and abs(a.y0 - b.y0) < 0.5
            for a, b in zip(src_cells, out_cells)),
        "table grid preserved",
        f"{len(src_cells)} source cells, {len(out_cells)} output cells"))

    altered = [a for a in literals.audit(src_text, out_text) if a.kind == "altered"]
    checks.append((not altered, "every code byte-exact",
                   "; ".join(f"{a.text}->{a.detail}" for a in altered[:5]) or "none altered"))

    pattern_rows = [c for c in ("MPSH100A23006", "MPSH100A23007",
                                "MPSH100A23008", "MPSH100А23005")
                    if src_text.count(c) != out_text.count(c)]
    checks.append((not pattern_rows, "MPSH100A230XX intact in every row",
                   ", ".join(pattern_rows) or "all four patterns match"))

    escaped = overflowing(out)
    checks.append((not escaped, "no text outside a table cell",
                   "; ".join(escaped[:4]) or "none"))

    checks.append((result.output.suffix == original.suffix,
                   "output format matches the input",
                   f"{original.suffix} -> {result.output.suffix}"))

    name = result.output.name
    checks.append((("_eng" in name or "_rus" in name) and "_translated" not in name
                   and any(ch.isdigit() for ch in name.replace(original.stem, "")),
                   "name carries direction and a timestamp", name))

    checks.append((result.output.parent == working.parent,
                   "saved beside the source", str(result.output.parent)))

    size_mb = result.output.stat().st_size / 2 ** 20
    checks.append((size_mb < 5, "output is not bloated", f"{size_mb:.2f} MB"))

    mixed = [a for a in literals.audit(src_text, out_text) if a.kind == "mixed_script"]
    print(f"\n{original.name}: {src.page_count} pages, {result.segments} segments, "
          f"{result.seconds:.1f}s\n")
    width = max(len(label) for _, label, _ in checks)
    for ok, label, detail in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {label:<{width}}  {detail}")

    if mixed:
        print(f"\n  reported for a human ({len(mixed)} mixed-alphabet codes "
              f"already in the source, reproduced verbatim):")
        for anomaly in mixed[:6]:
            print(f"      {anomaly.text}")

    failed = [label for ok, label, _ in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} criteria met")
    shutil.rmtree(work, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
