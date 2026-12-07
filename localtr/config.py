"""Configuration: layered defaults + user settings persisted between sessions."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

from . import APP_NAME

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def user_config_dir() -> Path:
    """Per-user settings location; falls back to the home dir on odd systems."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / APP_NAME


DEFAULTS: dict[str, Any] = {
    # ================================================================ PATHS
    "paths": {
        "upload_dir": "upload",
        "output_dir": "output",
    },
    # =============================================================== SERVER
    # SETTING: server   <- search for this marker
    #
    # 127.0.0.1 means only this machine can reach the API.  Changing host
    # to "0.0.0.0" publishes it to the whole network, and the API can
    # translate any file path on the server - there is no authentication.
    # Put it behind a reverse proxy with auth before doing that.
    "server": {
        "host": "127.0.0.1",
        "port": 8765,
        "autostart_with_gui": True,
        "shutdown_with_gui": True,
        "request_timeout_s": 900,
    },
    # ================================================================ MODEL
    # SETTING: model   <- search for this marker
    #
    # Target hardware is one RTX 5080, 16 GB.  That is the number every value
    # below is chosen against: a 7B model at Q8_0 is about 8 GB of weights,
    # which leaves room for an 8K context and the KV cache without spilling to
    # system RAM - and a model that spills runs at roughly CPU speed.
    #
    # RECOMMENDED: Hy-MT2-7B-Q8_0.gguf.  It is a translation model rather than
    # a general assistant that also translates, so it does not editorialise,
    # explain, or answer the document.
    # Alternatives, in the order worth trying:
    #   Hy-MT2-7B-Q8_0.gguf        8 GB   best quality/размер for RU<->EN
    #   gemma-3-12b-it-Q4_K_M      6.8 GB stronger on long legal prose, slower
    #   qwen2.5-14b-instruct-Q4_K_M 8.4 GB good fallback, weaker on Russian
    "model": {
        "path": "",                  # absolute path to the .gguf
        "complex_model_path": "",
        "n_ctx": 8192,               # 8192 fits 16 GB comfortably; 16384 works
                                     # with type_k/type_v at q8_0 but halves
                                     # the room for concurrent requests
        "n_gpu_layers": -1,          # -1 = every layer on the GPU. Lower this
                                     # ONLY if the card runs out of memory.
        "n_batch": 512,
        "n_ubatch": 512,
        "n_threads": 0,              # 0 = auto (matters only for CPU layers)
        "offload_kqv": True,         # attention cache on the GPU - keep True
        "use_mmap": True,            # map the file instead of copying it
        "use_mlock": False,          # True pins weights in RAM; needs the
                                     # privilege and gains little with mmap
        "flash_attn": "auto",          # NOTE: llama.cpp only. The GLM-OCR vision
                                     # model must run with flash attention OFF
                                     # (see ocr.vision_flash_attn below).
        "type_k": "q8_0",            # quantised KV cache -> longer context in
        "type_v": "q8_0",            # 16 GB. f16 is slightly better quality
                                     # and roughly doubles the cache size.
        "chat_format": "",           # "" = auto-detect from GGUF metadata
        "autoload_on_server_start": False,   # True costs ~20 s at boot but
                                     # makes the first translation instant
        "backend": "llama",          # llama | server | mock
                                     #
                                     # "llama"   llama-cpp-python in this
                                     #           process. Simplest; one model.
                                     # "server"  talk to a running llama-server
                                     #           over HTTP.  RECOMMENDED when
                                     #           OCR is also needed: router
                                     #           mode keeps the translation and
                                     #           vision models in ONE process,
                                     #           so they share one CUDA context
                                     #           and one 16 GB budget instead
                                     #           of fighting for it.
                                     #           Start it: tools/start_router.ps1
                                     # "mock"    the test double. It
                                     #           transliterates; it is not a
                                     #           model and never translates.
        "server_endpoint": "http://127.0.0.1:8080/v1/chat/completions",
        "server_model": "translator",    # the name llama-server exposes the
                                     # translation model under (--models-dir
                                     # uses the file name without .gguf)
    },
    # ========================================================== TRANSLATION
    # SETTING: translation   <- search for this marker
        # ========================================================== TRANSLATION
    # SETTING: translation   <- search for this marker
    "translation": {
        # --- sampling ------------------------------------------------------
        # Hy-MT2-7B is a translation model, not a general assistant: it does
        # not reason, editorialise or explain.  Sampling therefore only
        # decides WHICH of several equally valid renderings comes back, and
        # for legal / official / technical documents the answer should be the
        # same every time.
        #
        # The model card suggests temperature 0.7 / top_p 0.6 / top_k 20 /
        # repeat_penalty 1.05.  Those values are tuned for general-purpose
        # use; the temperature is DELIBERATELY lowered here to 0.1, which is
        # what keeps "зав. №" from coming back as "factory number",
        # "manufacturer No." and "serial number" in the same table.
        #
        #   0.1  official / legal / technical   <- default, most consistent
        #   0.3  marketing, presentations, correspondence
        #   0.7  the model card's value: use only if output reads too stiff,
        #        and expect terminology to drift between paragraphs
        "temperature": 0.1,
        "top_p": 0.6,                # model-card value for Hy-MT2
        "top_k": 20,                 # model-card value for Hy-MT2
        "repeat_penalty": 1.05,      # model-card value.  Keep this LOW:
                                     # legal text repeats clauses on purpose,
                                     # and a high penalty makes the model
                                     # paraphrase to avoid repeating - which is
                                     # corruption, not style.
        "max_tokens_ratio": 3.0,     # output budget = ratio * input tokens.
                                     # Hy-MT2 does not think: RU->EN grows
                                     # ~15-20%, so 3.0 has comfortable headroom.
        "min_tokens": 256,           # floor for very short inputs ("Привет").

        # --- style ---------------------------------------------------------
        # Governs the system prompt: legal | technical | business | general.
        "style": "legal",

        # --- chunking ------------------------------------------------------
        "chunk_target_tokens": 500,
        "chunk_max_tokens": 900,     # must stay well under model.n_ctx: the
                                     # prompt, context and output share it
        "context_sentences": 3,      # preceding sentences passed as context
                                     # and NOT retranslated.  0 disables it and
                                     # makes chunk boundaries read badly.
        "pipeline_workers": 4,       # threads for glossary/cache/parsing. The
                                     # model call itself is serialised - one
                                     # llama.cpp context is not thread-safe.

        "source_lang": "ru",
        "target_lang": "en",

        # --- output integrity ----------------------------------------------
        "preserve_inline_tags": True,    # <t1>bold</t1> markers must come back
        "retry_on_tag_mismatch": 2,      # re-ask before falling back to repair

        "cache_translations": True,      # identical segments are translated
                                         # once.  Also a consistency mechanism:
                                         # the same sentence cannot come out
                                         # two ways.  Turn off only to measure
                                         # raw model throughput.

        # --- data protection (see localtr/engine/literals.py) ---------------
        # Codes, VINs, plate and engine numbers are cut out before the model
        # sees them and pasted back from the original bytes.  Switching this
        # off reproduces the original defect: "БП-002151" came back as
        # "BP-002151" in a document of legal record.
        "protect_literals": True,
        "audit_literals": True,          # report codes that changed anyway,
                                         # and mixed Cyrillic/Latin spellings
                                         # already present in the source

        # --- terminology consistency (see localtr/engine/consistency.py) ----
        # Disabled by default: out-of-context term harvesting can poison the glossary
        # with literal translations (e.g. 'ключ' -> 'key' instead of 'spring').
        "harvest_terms": False,
        "harvest_limit": 80,             # 0 disables; above ~120 the prompt
                                         # gets crowded and quality drops
    },
    # ========================================================= DOCUMENT META
    # SETTING: document   <- search for this marker
    #
    # Global context for a whole document: applied to every translated segment
    # until the next set_document_meta() call.  A document handler fills these
    # in once (from the title page, the running header or the user), and the
    # translator uses them in the system prompt so that "Договор" becomes
    # "Agreement" everywhere rather than "Contract" in one paragraph and
    # "Treaty" in the next.
    #
    # Empty strings mean "no document-level context" - the translator falls
    # back to a standalone-fragment prompt, which is what /api/translate uses
    # for a one-off sentence.
    "document": {
        "kind": "",       # contract | letter | manual | article | report | ...
        "title": "",      # "Договор поставки №1"
        "subject": "",    # "Поставка промышленного оборудования"
        "style": "",      # overrides translation.style when non-empty
    },
    # ============================================================= GLOSSARY
    # SETTING: glossary   <- search for this marker
    "glossary": {
        "enabled": True,
        "db_path": "",               # "" -> <user config dir>/glossary.sqlite3
        "mode": "hybrid",            # prompt | placeholder | hybrid
        "match_morphology": True,    # lemma-aware matching (Russian is inflected)
        "case_sensitive": False,
        "bidirectional": True,       # terms match in both translation directions
    },
    # ============================================================ DOCUMENTS
    # SETTING: documents   <- search for this marker
    "documents": {
        # --- naming --------------------------------------------------------
        # "" builds the suffix from the direction and the clock:
        #     notice_20260521_143022_eng.docx
        # Set a fixed string here (e.g. "_translated") to go back to the old
        # behaviour - but then a second run overwrites the first.
        "output_suffix": "",
        "timestamp_output": True,

        # The result is written NEXT TO THE SOURCE, never to Downloads.  In the
        # browser the file is uploaded, so it lands in the upload folder and is
        # fetched with the download button instead.
        "output_format": "same",     # RECOMMENDED: leave as "same".  Any other
                                     # value rebuilds the document in a new
                                     # format and loses its layout.  Forced to
                                     # "same" for xlsx/pptx/images regardless.
        "pdf_to_docx": False,        # True converts PDF to Word (.docx); False preserves PDF format

        # --- what gets translated ------------------------------------------
        "translate_headers_footers": True,
        "translate_footnotes": True,
        "translate_tables": True,
        "translate_notes": True,     # PPTX speaker notes
        "translate_html_attributes": True,
        "translate_images": False,   # text ON pictures inside a document: OCR,
                                     # translate, repaint.  Off by default -
                                     # the patch is visible on photographs and
                                     # gradients.  (A .jpg submitted on its own
                                     # is always processed; this is about
                                     # images embedded in a document.)
        "complex_pdf": False,        # True switches to Qwen 14B model for translation, then restores base model

        "keep_temp_files": False,    # True keeps intermediates for debugging
        "pdf_min_font_scale": 0.45,  # how far text may shrink to fit its
                                     # original box before it is clipped.
                                     # Lower = fewer clipped lines, 0.45 preserves
                                     # complex presentation cards and tables.
    },
    # ================================================================== OCR
    # SETTING: ocr   <- search for this marker
    #
    # OCR only runs on pages that need it - a PDF with a healthy text layer is
    # read directly, which is both faster and more accurate than recognising a
    # picture of text.  Worth knowing before changing anything here: the pledge
    # notice that prompted this work never went through OCR at all.  Its mixed
    # Cyrillic/Latin codes were typed that way in the registry.
    "ocr": {
        "engine": "tesseract",       # tesseract | vision
                                     #
                                     # "tesseract"  local, fast, no VRAM.
                                     #              Default, and the only one
                                     #              wired end to end today.
                                     #
                                     # "vision"     NOT YET ACTIVE - the
                                     #              transport is implemented and
                                     #              tested (ServerBackend.
                                     #              describe_image), the page
                                     #              pipeline is not.
                                     #
                                     # The obstacle is architectural, not
                                     # effort.  This translator edits a PDF in
                                     # place: to erase a line and redraw it, it
                                     # needs that line's bounding box.
                                     # Tesseract returns word-level boxes,
                                     # which is why it is here.  GLM-OCR
                                     # returns a transcript - accurate, better
                                     # on tables, and WITHOUT coordinates.
                                     #
                                     # So a vision engine cannot edit a page;
                                     # it can only rebuild one, which loses the
                                     # layout this project exists to keep.
                                     # Making it useful means deciding what the
                                     # output of an OCR'd page should be: an
                                     # edited PDF (needs boxes) or a rebuilt
                                     # DOCX from the recognised HTML (keeps the
                                     # table, loses the original page).  That
                                     # is a product decision, so it is not
                                     # taken here.
        "tesseract_cmd": "",         # "" -> PATH / default install location
        "languages": "rus+eng",      # order matters: the first is preferred
        "dpi": 300,                  # 300 is the accuracy/speed sweet spot;
                                     # 400+ helps only on very small print
        "force": False,              # True = OCR every PDF page even when the
                                     # text layer is fine.  Slower and usually
                                     # WORSE - use only for deliberately
                                     # flattened documents.
        "broken_layer_threshold": 0.02,  # share of undecodable characters that
                                     # marks a page's text layer as damaged

        # --- vision-model OCR (engine = "vision") --------------------------
        # RECOMMENDED model: GLM-OCR-Q8_0.gguf + mmproj-GLM-OCR-Q8_0.gguf.
        # Alternative: DeepSeek-OCR-2 (3B, MIT) - a third of the VRAM, good
        # enough for deciding whether a page needs the bigger model.
        "vision_endpoint": "http://127.0.0.1:8080/v1/chat/completions",
        "vision_model": "ocr",       # the name llama-server exposes it under
        "vision_flash_attn": "off",  # MUST stay False: GLM-OCR produces
                                     # garbage with flash attention enabled
        "vision_temperature": 0.02,  # recognition is not a creative task
        "vision_prompt_page": "OCR markdown",
        "vision_prompt_table": "OCR HTML table",
                                     # Tables go through the HTML prompt, never
                                     # markdown: markdown cannot express a
                                     # merged cell, so the grid is lost on the
                                     # way out.
        "vision_language_hint": True,    # prepend "Text Recognition: Russian"
        "vision_fallback": "",       # model name to retry with when the first
                                     # result looks wrong (too few Cyrillic
                                     # characters, broken word segmentation).
                                     # RECOMMENDED: "paddleocr-vl"
        "vision_cross_check_codes": True,   # run both models on pages that
                                     # contain VIN/serial-like fields and flag
                                     # disagreements as "needs a human" rather
                                     # than silently picking one
    },
    # =================================================================== UI
    # SETTING: ui   <- search for this marker
    "ui": {
        "language": "ru",            # ru | en
        "theme": "clam",
        "last_document": "",
        "window_geometry": "",
        "show_alternatives": True,
    },
    # ============================================================== LOGGING
    # SETTING: logging   <- search for this marker
    "logging": {
        "level": "INFO",             # DEBUG | INFO | WARNING | ERROR
        "dir": "",                   # "" -> <project>/logs
        "max_bytes": 5000000,
        "backup_count": 5,
        "json": True,                # structured lines, one JSON object each.
                                     # RECOMMENDED: keep True.  It is what
                                     # makes "which formats fail most often"
                                     # answerable; plain text is only easier
                                     # to read over someone's shoulder.
        "include_quality_fields": True,  # per-document counters: literals
                                     # protected and recovered, terms
                                     # harvested, term divergences, OCR
                                     # fallbacks, fields flagged for a human.
                                     # This is a quality metric per document,
                                     # not just an error log.
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    """Dot-path access over merged defaults + user settings."""

    def __init__(self, path: Path | None = None):
        self._lock = threading.RLock()
        project_config = PROJECT_ROOT / "config.json"
        if path:
            self.path = Path(path)
        elif project_config.exists():
            self.path = project_config
        elif (user_config_dir() / "settings.json").exists():
            self.path = user_config_dir() / "settings.json"
        else:
            self.path = project_config
        self._data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    user = json.loads(self.path.read_text(encoding="utf-8"))
                    self._data = _deep_merge(DEFAULTS, user)
                    return
                except (OSError, json.JSONDecodeError):
                    pass
            self._data = copy.deepcopy(DEFAULTS)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        with self._lock:
            parts = dotted.split(".")
            node = self._data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value

    def update(self, mapping: dict) -> None:
        with self._lock:
            self._data = _deep_merge(self._data, mapping)

    def as_dict(self) -> dict:
        return copy.deepcopy(self._data)

    @property
    def upload_dir(self) -> Path:
        raw = self.get("paths.upload_dir", "upload")
        p = Path(raw)
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def output_dir(self) -> Path:
        raw = self.get("paths.output_dir", "output")
        p = Path(raw)
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def glossary_db(self) -> Path:
        raw = self.get("glossary.db_path") or ""
        return Path(raw) if raw else user_config_dir() / "glossary.sqlite3"

    @property
    def log_dir(self) -> Path:
        raw = self.get("logging.dir") or ""
        return Path(raw) if raw else PROJECT_ROOT / "logs"


_config: Config | None = None
_config_lock = threading.Lock()


def get_config() -> Config:
    global _config
    with _config_lock:
        if _config is None:
            _config = Config()
        return _config
