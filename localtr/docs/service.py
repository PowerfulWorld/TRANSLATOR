"""Document translation service: pick a handler, run the pipeline, write the file."""
from __future__ import annotations

import logging
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..engine.consistency import build_document_glossary
from ..engine.pipeline import TextItem, Translator
from .base import (DocumentError, DocumentHandler, output_path_for,
                   output_suffix_for)
from .docx_handler import DocHandler, DocxHandler
from .html_handler import HtmlHandler
from .image_handler import ImageHandler
from .odt_handler import OdtHandler
from .pptx_handler import PptHandler, PptxHandler
from .pdf_handler import PdfHandler
from .text_handler import TextHandler
from .xlsx_handler import XlsHandler, XlsxHandler

log = logging.getLogger("docs.service")

HANDLERS: tuple[type[DocumentHandler], ...] = (
    DocxHandler, PdfHandler, HtmlHandler, OdtHandler, TextHandler,
    XlsxHandler, PptxHandler, ImageHandler,
    # Legacy binary formats last: they only match their own extension and need
    # LibreOffice, so a modern file never falls into them by accident.
    DocHandler, XlsHandler, PptHandler,
)
SUPPORTED_INPUT = sorted({ext for h in HANDLERS for ext in h.extensions})

# The output format is no longer a choice: a document comes back as what it
# was.  Converting XLSX to PDF or PPTX to DOCX means rebuilding it, which is
# exactly the formatting loss this project exists to avoid.  "same" is the only
# value the interfaces offer; the rest stay for the API's older callers.
SUPPORTED_OUTPUT = ("same", "docx", "pdf", "html", "txt")
SAME_ONLY = (".xlsx", ".xlsm", ".xls", ".pptx", ".pptm", ".potx", ".ppt",
             ".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp")

ProgressCb = Callable[[float, str], None]


@dataclass
class DocumentResult:
    source: Path
    output: Path
    segments: int = 0
    seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    images_translated: int = 0
    # Things a human should look at: codes that changed, and mixed-alphabet
    # spellings already present in the source.  Reported, never repaired.
    anomalies: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "source": str(self.source), "output": str(self.output),
            "segments": self.segments, "seconds": round(self.seconds, 1),
            "warnings": self.warnings, "stats": self.stats,
            "images_translated": self.images_translated,
            "anomalies": self.anomalies,
        }


def handler_for(path: str | Path, config=None) -> DocumentHandler:
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        import importlib
        from . import pdf_handler, convert
        importlib.reload(pdf_handler)
        importlib.reload(convert)
        return pdf_handler.PdfHandler(path, config)
    for handler_class in HANDLERS:
        if suffix in handler_class.extensions:
            return handler_class(path, config)
    raise DocumentError(
        f"unsupported file type '{suffix}'. Supported: {', '.join(SUPPORTED_INPUT)}"
    )


def translate_document(
    source: str | Path,
    translator: Translator,
    src_lang: str,
    tgt_lang: str,
    out_format: str = "same",
    use_glossary: bool | None = None,
    out_path: str | Path | None = None,
    progress: ProgressCb | None = None,
    cancelled: Callable[[], bool] | None = None,
    config=None,
    style: str | None = None,
    out_dir: str | Path | None = None,
    ui_lang: str = "ru",
) -> DocumentResult:
    """Translate one document end to end and write the result next to the source or to out_dir."""
    from ..config import get_config

    cfg = config or get_config()
    style = (style or cfg.get("translation.style", "legal")).lower().strip()
    source = Path(source)
    if not source.exists():
        raise DocumentError(f"file not found: {source}")

    started = time.time()
    is_en = str(ui_lang).lower().startswith("en")
    msg_open = "Opening file..." if is_en else "Открытие файла..."
    msg_extract = "Extracting text..." if is_en else "Извлечение текста..."
    msg_glossary = "Glossary analysis..." if is_en else "Анализ глоссария..."
    msg_apply = "Applying translation..." if is_en else "Применение перевода..."
    msg_images = "Translating images..." if is_en else "Перевод изображений..."
    msg_saving = "Saving document..." if is_en else "Сохранение документа..."
    msg_convert = "Converting..." if is_en else "Конвертация..."

    # A fixed suffix from config still wins, so an existing deployment that
    # depends on "_translated" keeps working; otherwise the name carries the
    # direction and a timestamp.
    suffix = cfg.get("documents.output_suffix", "") or output_suffix_for(
        tgt_lang, stamp=bool(cfg.get("documents.timestamp_output", True)))
    out_format = (out_format or "same").lower()
    if out_format not in SUPPORTED_OUTPUT:
        raise DocumentError(f"unsupported output format '{out_format}'")
    if out_path:
        explicit_fmt = Path(out_path).suffix.lower().lstrip(".")
        if explicit_fmt in ("pdf", "docx", "html", "txt"):
            out_format = explicit_fmt
    elif out_format == "same" and source.suffix.lower() == ".pdf" and bool(cfg.get("documents.pdf_to_docx", False)):
        out_format = "docx"

    if out_format != "same" and source.suffix.lower() in SAME_ONLY:
        # A spreadsheet or a deck has no meaningful rendering as a text
        # document; asking for one would silently throw the layout away.
        log.info("%s can only be produced as %s; ignoring out_format=%s",
                 source.name, source.suffix.lstrip("."), out_format)
        out_format = "same"

    final_path = Path(out_path) if out_path else output_path_for(source, out_format, suffix, out_dir=out_dir)
    temp_dir = Path(tempfile.mkdtemp(prefix="localtr_"))
    keep_temp = bool(cfg.get("documents.keep_temp_files", False))

    handler = handler_for(source, cfg)
    handler.src_lang = src_lang
    handler.tgt_lang = tgt_lang
    try:
        _report(progress, 0.02, msg_open)
        handler.load()

        _report(progress, 0.05, msg_extract)
        try:
            segments = handler.extract(src_lang=src_lang)
        except TypeError:
            segments = handler.extract()
        if not segments:
            handler.warn("no translatable text was found")

        total_pages = 0
        if hasattr(handler, "doc") and hasattr(handler.doc, "page_count"):
            total_pages = handler.doc.page_count
        elif hasattr(handler, "prs") and hasattr(handler.prs, "slides"):
            total_pages = len(handler.prs.slides)
        elif hasattr(handler, "wb") and hasattr(handler.wb, "sheetnames"):
            total_pages = len(handler.wb.sheetnames)

        if not total_pages:
            max_p = max((s.meta.get("page", 0) for s in segments if getattr(s, "meta", None)), default=0)
            if max_p > 0:
                total_pages = max_p
            else:
                total_pages = max(1, sum(len(s.text) for s in segments) // 1800 + 1)

        doc_kind = getattr(handler, "name", "")
        items = []
        for idx, s in enumerate(segments):
            p = 0
            if getattr(s, "meta", None) and s.meta.get("page"):
                p = s.meta["page"]
            elif getattr(s.ref, "page_no", None) is not None:
                p = s.ref.page_no + 1
            if not p:
                p = min(total_pages, max(1, int((idx / max(1, len(segments))) * total_pages) + 1))
            items.append(TextItem(s.text, s.kind, s.context, s.key, doc_kind=doc_kind, style=style, page=p))

        # Terms repeated across the document are translated once, up front, and
        # ride along as a document-scoped glossary.
        harvested: list = []
        restore_glossary = None
        if cfg.get("translation.harvest_terms", True) and use_glossary is not False:
            _report(progress, 0.07, msg_glossary)
            try:
                doc_glossary, harvested = build_document_glossary(
                    [s.text for s in segments],
                    lambda term: translator.translate_text(
                        term, src_lang, tgt_lang, use_glossary=False, kind="term", style=style),
                    translator.glossary, src_lang, tgt_lang,
                    limit=int(cfg.get("translation.harvest_limit", 80)),
                )
                restore_glossary = translator.glossary
                translator.glossary = doc_glossary
            except Exception as exc:                  # never fail a document for this
                handler.warn(f"term harvesting skipped: {exc}")

        page_items_total = {}
        page_items_done = {}
        for item in items:
            p = getattr(item, "page", 1)
            page_items_total[p] = page_items_total.get(p, 0) + 1
            page_items_done[p] = 0

        def on_progress(done: int, count: int, item_or_kind=None) -> None:
            if isinstance(item_or_kind, TextItem):
                p = getattr(item_or_kind, "page", 1)
                page_items_done[p] = page_items_done.get(p, 0) + 1

            finished_pages = sum(1 for p, tot in page_items_total.items() if page_items_done[p] >= tot)
            current_page = min(total_pages, finished_pages + 1)
            frac = 0.10 + 0.75 * (done / max(1, count))
            stage_msg = f"Pages: {current_page} of {total_pages}" if is_en else f"Страница {current_page} из {total_pages}"
            _report(progress, frac, stage_msg)

        try:
            translations = translator.translate_items(
                items, src_lang, tgt_lang, use_glossary,
                progress=on_progress, cancelled=cancelled, style=style,
            )
        finally:
            if restore_glossary is not None:
                translator.glossary = restore_glossary
        if cancelled and cancelled():
            raise DocumentError("cancelled")

        _report(progress, 0.87, msg_apply)
        handler.apply(translations)

        images_done = 0
        if cfg.get("documents.translate_images", False):
            _report(progress, 0.90, msg_images)
            try:
                from .images import translate_images_in

                images_done = translate_images_in(handler, translator, src_lang, tgt_lang, cfg)
            except Exception as exc:
                handler.warn(f"image translation skipped: {exc}")

        _report(progress, 0.93, msg_saving)
        native_suffix = source.suffix.lower()
        needs_conversion = out_format not in ("same", native_suffix.lstrip("."))
        native_path = final_path if not needs_conversion else (
            temp_dir / f"{source.stem}{suffix}{native_suffix}"
        )
        if not (needs_conversion and out_format == "docx" and native_suffix == ".pdf"):
            handler.save(native_path)

        if needs_conversion:
            _report(progress, 0.96, msg_convert)
            _convert(handler, native_path, final_path, out_format, translations, segments)

        # Quality audit: did any code change, and did any term come out two
        # ways?  Both are reported, never silently repaired - rewriting a
        # reqisite or voting on a wording would be guessing on the user's
        # behalf.
        anomalies: list[dict] = []
        if cfg.get("translation.audit_literals", True):
            try:
                from ..engine import literals as literals_mod

                source_text = "\n".join(s.text for s in segments)
                output_text = "\n".join(translations)
                anomalies = [a.as_dict()
                             for a in literals_mod.audit(source_text, output_text)]
            except Exception as exc:                  # never fail a document
                log.debug("literal audit skipped: %s", exc)
        altered = [a for a in anomalies if a["kind"] == "altered"]
        for anomaly in altered:
            handler.warn(f"code changed: {anomaly['text']} - {anomaly['detail']}")

        result = DocumentResult(
            source=source, output=final_path, segments=len(segments),
            seconds=time.time() - started, warnings=list(handler.warnings),
            stats=translator.stats.as_dict(), images_translated=images_done,
            anomalies=anomalies,
        )
        _report(progress, 1.0, "done")
        log.info(
            "translated %s -> %s (%d segments, %.1fs)",
            source.name, final_path.name, result.segments, result.seconds,
            extra={"fields": {
                "event": "document_translated",
                "document": source.name,
                "format": source.suffix.lower(),
                "segments": result.segments,
                "seconds": round(result.seconds, 2),
                "terms_harvested": len(harvested),
                "literals_protected": result.stats.get("literals_protected", 0),
                "literals_recovered": result.stats.get("literals_recovered", 0),
                "literals_altered": len(altered),
                "needs_review": [a["text"] for a in anomalies
                                 if a["kind"] in ("altered", "mixed_script")][:50],
                "ocr_pages": len(getattr(handler, "_ocr_pages", ()) or ()),
                "ocr_fallback": bool(getattr(handler, "ocr_fallback_used", False)),
                "warnings": len(result.warnings),
            }},
        )
        return result
    finally:
        handler.close()
        if not keep_temp:
            shutil.rmtree(temp_dir, ignore_errors=True)
        else:
            log.info("temporary files kept in %s", temp_dir)


def _convert(handler, native_path: Path, final_path: Path, out_format: str,
             translations, segments) -> None:
    from . import convert

    native_suffix = native_path.suffix.lower()
    if out_format == "pdf" and native_suffix in (".docx", ".docm", ".odt"):
        convert.docx_to_pdf(native_path, final_path)
        return
    if out_format == "docx" and native_suffix == ".pdf":
        # table geometry from the untouched source, content from our own blocks
        convert.pdf_to_docx(handler.path, final_path, segments=segments,
                            column_starts=getattr(handler, "page_columns", None),
                            handler=handler)
        return
    if out_format == "docx" and native_suffix in (".odt", ".html", ".htm"):
        try:
            convert._office_convert(native_path, final_path, "docx")
            return
        except convert.ConversionError:
            pass

    blocks = _blocks(handler, translations, segments)
    if out_format == "docx":
        convert.blocks_to_docx(blocks, final_path)
    elif out_format == "html":
        convert.blocks_to_html(blocks, final_path, title=final_path.stem)
    elif out_format == "txt":
        convert.blocks_to_txt(blocks, final_path)
    elif out_format == "pdf":
        temporary = final_path.with_suffix(".docx")
        convert.blocks_to_docx(blocks, temporary)
        convert.docx_to_pdf(temporary, final_path)
        temporary.unlink(missing_ok=True)


def _blocks(handler, translations, segments) -> list[tuple[str, str]]:
    """(kind, translated text) pairs for the generic builders."""
    out: list[tuple[str, str]] = []
    for segment, translated in zip(segments, translations):
        if segment.kind in ("header", "footer"):
            continue
        from ..engine.inline import strip_tags

        text = strip_tags(translated).strip()
        if text:
            out.append((segment.kind, text))
    return out


def _report(progress: ProgressCb | None, fraction: float, stage: str) -> None:
    if progress:
        try:
            progress(max(0.0, min(1.0, fraction)), stage)
        except Exception:
            pass
