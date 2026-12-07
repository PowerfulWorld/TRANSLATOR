"""Round-trip the rich DOCX fixture through the handler with the mock backend."""
import sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from localtr.config import Config
from localtr.docs.docx_handler import DocxHandler
from localtr.engine.backends.mock import MockBackend
from localtr.engine.pipeline import Translator, TextItem

src = ROOT / "tests" / "fixtures" / "rich_sample.docx"
out = ROOT / "tests" / "_out" / "rich_sample_translated.docx"
out.parent.mkdir(parents=True, exist_ok=True)

cfg = Config(path=Path(tempfile.mkdtemp()) / "settings.json")
handler = DocxHandler(src, cfg)
handler.load()
segments = handler.extract()

print(f"=== {len(segments)} segments ===")
kinds = {}
for s in segments:
    kinds[s.kind] = kinds.get(s.kind, 0) + 1
    print(f"  [{s.kind:11s}] {s.text[:88]!r}")
print("kinds:", kinds)

backend = MockBackend(); backend.load()
tr = Translator(backend, cfg)
items = [TextItem(s.text, s.kind, s.context, s.key) for s in segments]
translations = tr.translate_items(items, "ru", "en", use_glossary=False)
handler.apply(translations)
handler.save(out)
print("\nsaved:", out)
print("warnings:", handler.warnings)
print("stats:", tr.stats.as_dict())
