"""Translate the real government-decree PDF with the mock backend and check fidelity."""
import sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from localtr.config import Config
from localtr.docs.pdf_handler import PdfHandler
from localtr.engine.backends.mock import MockBackend
from localtr.engine.pipeline import Translator, TextItem

src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
    "C:/Users/345/Desktop/Postanovlenie-Pravitelstva-RF-ot-8-fevralya-2018-g.pdf")
if not src.exists():
    import pymupdf
    sample_pdf_path = ROOT / "tests" / "_out" / "sample_test.pdf"
    sample_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 60), "Постановление Правительства РФ N 127", fontsize=14)
    page.insert_text((50, 120), "1. Утвердить прилагаемые Правила категорирования объектов.", fontsize=11)
    page.insert_text((50, 150), "2. Настоящее постановление вступает в силу со дня опубликования.", fontsize=11)
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(50, 180, 250, 205), "uri": "https://pravo.gov.ru"})
    page.insert_text((50, 195), "Официальный сайт: https://pravo.gov.ru", fontsize=10)
    doc.save(str(sample_pdf_path))
    doc.close()
    src = sample_pdf_path
out = ROOT / "tests" / "_out" / (src.stem + "_translated.pdf")
out.parent.mkdir(parents=True, exist_ok=True)

cfg = Config(path=Path(tempfile.mkdtemp()) / "settings.json")
handler = PdfHandler(src, cfg)
handler.load()
t0 = time.time()
segments = handler.extract()
print(f"=== {len(segments)} segments in {time.time()-t0:.1f}s ===")
kinds = {}
for s in segments:
    kinds[s.kind] = kinds.get(s.kind, 0) + 1
print("kinds:", kinds)
for s in segments[:14]:
    print(f"  [{s.kind:7s}] p{s.ref.page_no} {s.text[:92]!r}")

backend = MockBackend(); backend.load()
tr = Translator(backend, cfg)
items = [TextItem(s.text, s.kind, s.context, s.key) for s in segments]
t0 = time.time()
translations = tr.translate_items(items, "ru", "en", use_glossary=False)
print(f"translated in {time.time()-t0:.1f}s; stats {tr.stats.as_dict()}")

handler.apply(translations)
handler.save(out)
handler.close()
print("saved:", out)
print(f"warnings ({len(handler.warnings)}):")
for w in handler.warnings[:12]:
    print("   ", w)

from tests.fidelity import pdf_fingerprint, diff_fingerprints
a, b = pdf_fingerprint(src), pdf_fingerprint(out)
print("\n--- fidelity ---")
print("pages:", a["page_count"], "->", b["page_count"])
print("links:", len(a["links"]), "->", len(b["links"]))
missing = set(a["links"]) - set(b["links"])
print("lost link targets:", len(missing))
d = diff_fingerprints({"page_count": a["page_count"],
                       "sizes": [p["size"] for p in a["pages"]],
                       "rotation": [p["rotation"] for p in a["pages"]],
                       "drawings": [p["drawings"] for p in a["pages"]]},
                      {"page_count": b["page_count"],
                       "sizes": [p["size"] for p in b["pages"]],
                       "rotation": [p["rotation"] for p in b["pages"]],
                       "drawings": [p["drawings"] for p in b["pages"]]})
print("geometry/vector differences:", len(d))
for line in d[:15]:
    print("   ", line)
