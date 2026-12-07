"""Quick end-to-end check of the translation engine with the mock backend."""
import sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from localtr.engine import inline, chunker
from localtr.engine.glossary import Glossary
from localtr.engine.pipeline import Translator, TextItem
from localtr.engine.backends.mock import MockBackend
from localtr.config import Config

print("=== sentence splitting ===")
sample = (
    "В соответствии с пунктом 1 части 2 статьи 6 Федерального закона "
    "\"О безопасности критической информационной инфраструктуры Российской Федерации\" "
    "Правительство Российской Федерации постановляет:\n"
    "1. Утвердить прилагаемые Правила категорирования объектов. "
    "Председатель Правительства Д. Медведев подписал документ 8 февраля 2018 г. "
    "Изменения внесены постановлением от 13 апреля 2019 г. N 452, см. п. 3 и др."
)
sents = chunker.split_sentences(sample)
for s in sents:
    print(f"  [{s.strip()[:78]}]")
assert "".join(sents) == sample, "sentence split is lossy!"
print(f"  lossless: OK ({len(sents)} sentences)")

print("\n=== chunking ===")
long_text = sample * 12
chunks = chunker.build_chunks(long_text, target_tokens=200, max_tokens=400, context_sentences=2)
print(f"  {len(chunks)} chunks, tokens: {[c.tokens for c in chunks][:8]}")
assert "".join(c.text for c in chunks) == long_text, "chunking is lossy!"
print("  lossless: OK; context on chunk 1:", repr(chunks[1].context[:60]))

print("\n=== inline tags ===")
runs = [
    inline.Run("Правила ", "normal"),
    inline.Run("категорирования", "bold"),
    inline.Run(" объектов ", "normal"),
    inline.Run("", "field", atomic=True, payload="PAGE"),
    inline.Run(" критической инфраструктуры", "normal"),
]
packed = inline.pack(runs)
print("  packed:", packed.text)
back = inline.unpack(packed.text, packed)
print("  unpacked:", [(r.text, r.style, r.atomic) for r in back])
assert inline.strip_tags(packed.text) == "Правила категорирования объектов  критической инфраструктуры"
broken = packed.text.replace("</t1>", "")
print("  damaged:", broken, "->", inline.describe_mismatch(packed.text, broken))
print("  repaired:", inline.repair(broken, packed))

print("\n=== glossary (morphology) ===")
tmp = Path(tempfile.mkdtemp()) / "g.sqlite3"
g = Glossary(tmp)
g.add("объект критической информационной инфраструктуры", "critical information infrastructure facility")
g.add("договор", "agreement")
g.add("постановление", "resolution")
hits = g.find_in("Категорирование объектов критической информационной инфраструктуры "
                 "выполняется по договору, утверждённому постановлением.")
for h in hits:
    print(f"  {h.surface!r} -> {h.term.target!r}")
assert len(hits) == 3, f"expected 3 matches, got {len(hits)}"
print("  inflected forms matched: OK")

print("\n=== pipeline (mock backend) ===")
cfg = Config(path=Path(tempfile.mkdtemp()) / "settings.json")
backend = MockBackend(); backend.load()
tr = Translator(backend, cfg, g)
out = tr.translate_text("Правила категорирования объектов", "ru", "en")
print("  text:", out)
tagged = tr.translate_text(packed.text, "ru", "en")
print("  tagged:", tagged)
print("  tags preserved:", inline.tags_match(packed.text, tagged))
items = [TextItem("Показатель", "table_cell"), TextItem("500", "table_cell"),
         TextItem("   ", "body"), TextItem("II категория", "table_cell")]
res = tr.translate_items(items, "ru", "en")
print("  items:", res)
print("  stats:", tr.stats.as_dict())
assert res[1] == "500" and res[2] == "   ", "non-translatable items must pass through"
print("\nALL ENGINE CHECKS PASSED")
