"""Round-trip every supported input format through the document service."""
import sys, tempfile, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from localtr.config import Config
from localtr.docs.service import translate_document, SUPPORTED_INPUT
from localtr.engine.backends.mock import MockBackend
from localtr.engine.pipeline import Translator

OUT = ROOT / "tests" / "_out" / "formats"
if OUT.exists():
    shutil.rmtree(OUT)
OUT.mkdir(parents=True)

cfg = Config(path=Path(tempfile.mkdtemp()) / "settings.json")
backend = MockBackend(); backend.load()

# --- build the small fixtures ---
(OUT / "sample.txt").write_text(
    "Постановление Правительства РФ от 8 февраля 2018 г. N 127\n\n"
    "В соответствии с пунктом 1 части 2 статьи 6 Федерального закона "
    "Правительство Российской Федерации постановляет:\n\n"
    "1. Утвердить прилагаемые Правила категорирования объектов.\n",
    encoding="utf-8")

(OUT / "sample.html").write_text(
    '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
    '<title>Постановление N 127</title>'
    '<meta name="description" content="Правила категорирования объектов">'
    '<style>body{color:#222}</style></head><body>'
    '<h1>Правила категорирования</h1>'
    '<p class="lead">В соответствии с <a href="http://ivo.garant.ru/1" title="закон">'
    'пунктом 1 части 2</a> статьи 6 <b>Федерального закона</b> Правительство '
    'Российской Федерации <i>постановляет</i>:</p>'
    '<ul><li>объекты информационных систем;</li><li>объекты сетей связи.</li></ul>'
    '<table><tr><th>Показатель</th><th>Значение</th></tr>'
    '<tr><td>Ущерб здоровью</td><td>более 50</td></tr></table>'
    '<img src="x.png" alt="Схема категорирования"><script>var x="Не переводить";</script>'
    '</body></html>', encoding="utf-8")

# ODT via odfpy
from odf.opendocument import OpenDocumentText
from odf.style import Style, TextProperties
from odf.text import H, P, Span
odt = OpenDocumentText()
bold = Style(name="Bold", family="text")
bold.addElement(TextProperties(fontweight="bold"))
odt.automaticstyles.addElement(bold)
odt.text.addElement(H(outlinelevel=1, text="Правила категорирования объектов"))
p = P()
p.addText("В соответствии с пунктом 1 части 2 статьи 6 ")
s = Span(stylename=bold); s.addText("Федерального закона"); p.addElement(s)
p.addText(" Правительство Российской Федерации постановляет.")
odt.text.addElement(p)
odt.save(str(OUT / "sample.odt"))

fixtures = [
    ROOT / "tests" / "fixtures" / "rich_sample.docx",
    Path("C:/Users/345/Desktop/Postanovlenie-Pravitelstva-RF-ot-8-fevralya-2018-g.pdf"),
    OUT / "sample.html",
    OUT / "sample.txt",
    OUT / "sample.odt",
]

print("supported inputs:", SUPPORTED_INPUT)
for source in fixtures:
    if not source.exists():
        print(f"SKIP {source.name}: missing"); continue
    work = OUT / source.name
    if work != source:
        shutil.copy2(source, work)
    tr = Translator(backend, cfg)
    try:
        result = translate_document(work, tr, "ru", "en", out_format="same", config=cfg)
        print(f"OK  {source.name:52s} -> {result.output.name:56s} "
              f"segs={result.segments:4d} warn={len(result.warnings)}")
        for w in result.warnings[:3]:
            print("      !", w)
    except Exception as exc:
        print(f"FAIL {source.name}: {type(exc).__name__}: {exc}")

print("\n--- cross-format conversion ---")
for fmt in ("txt", "html", "docx", "pdf"):
    tr = Translator(backend, cfg)
    src = OUT / "sample.html"
    try:
        result = translate_document(src, tr, "ru", "en", out_format=fmt, config=cfg,
                                    out_path=OUT / f"converted.{fmt}")
        size = result.output.stat().st_size if result.output.exists() else 0
        print(f"OK  html -> {fmt:5s} {result.output.name:22s} {size:8d} bytes")
    except Exception as exc:
        print(f"FAIL html -> {fmt}: {type(exc).__name__}: {exc}")

print("\n--- pdf -> docx (tables via pdfplumber) ---")
tr = Translator(backend, cfg)
src = OUT / "Postanovlenie-Pravitelstva-RF-ot-8-fevralya-2018-g.pdf"
if src.exists():
    try:
        result = translate_document(src, tr, "ru", "en", out_format="docx", config=cfg,
                                    out_path=OUT / "decree.docx")
        import docx
        d = docx.Document(str(result.output))
        print(f"OK  paragraphs={len(d.paragraphs)} tables={len(d.tables)} "
              f"size={result.output.stat().st_size} bytes")
    except Exception as exc:
        print(f"FAIL pdf -> docx: {type(exc).__name__}: {exc}")
