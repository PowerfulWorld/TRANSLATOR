"""Flask REST API - the only component that talks to the model.

Runs on localhost only.  Short texts are translated synchronously; documents
become background jobs the client polls, because a multi-page document takes
longer than any HTTP timeout allows.

The same server also hosts the browser interface (``localtr/web``), which uses
exactly these endpoints - so the Tkinter front end and the web front end are
interchangeable and always agree.  A browser cannot hand over a filesystem
path, so ``/api/document`` accepts either a path (desktop) or an uploaded file
(browser), and finished uploads are fetched back through
``/api/jobs/<id>/download``.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import tempfile
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS

from ..config import get_config
from ..engine.backends.base import BackendError, ModelNotLoaded
from ..engine.glossary import get_glossary
from ..engine.pipeline import Translator
from ..logging_setup import setup_logging
from .jobs import registry

log = logging.getLogger("server")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
UPLOAD_ROOT = Path(tempfile.gettempdir()) / "localtr_uploads"
UPLOAD_TTL_SECONDS = 12 * 3600
MAX_UPLOAD_BYTES = 512 * 1024 * 1024

_translator: Translator | None = None
_translator_lock = threading.Lock()


def get_translator() -> Translator:
    global _translator
    with _translator_lock:
        if _translator is None:
            cfg = get_config()
            name = str(cfg.get("model.backend", "llama")).lower()
            if name == "mock":
                from ..engine.backends.mock import MockBackend

                backend = MockBackend()
                backend.load()
            else:
                from ..engine.backends.llama import LlamaBackend

                backend = LlamaBackend()
            _translator = Translator(backend, cfg, get_glossary())
        return _translator


def prune_uploads(ttl_seconds: int = UPLOAD_TTL_SECONDS) -> int:
    """Delete upload folders older than the TTL. Returns how many went."""
    if not UPLOAD_ROOT.exists():
        return 0
    removed = 0
    cutoff = time.time() - ttl_seconds
    for directory in UPLOAD_ROOT.iterdir():
        try:
            if directory.is_dir() and directory.stat().st_mtime < cutoff:
                shutil.rmtree(directory, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


_UNSAFE_NAME = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def safe_name(filename: str) -> str:
    """Sanitise an uploaded name while keeping it readable.

    ``werkzeug.secure_filename`` would do the sanitising, but it also drops
    every non-ASCII character - "Постановление.pdf" becomes "-.pdf" - and the
    translated file is named after the source, so the user would get back
    something unrecognisable.  Each upload lands in its own fresh directory, so
    removing separators and control characters is protection enough.
    """
    name = _UNSAFE_NAME.sub("_", (filename or "").strip()).strip(". ")
    name = " ".join(name.split())
    if len(name) > 120:
        stem, dot, suffix = name.rpartition(".")
        name = (stem[:110] + dot + suffix) if dot else name[:120]
    if not name:
        name = "document"
    if not Path(name).suffix:
        name += Path(filename or "").suffix or ".txt"
    return name


def store_upload(uploaded) -> Path:
    """Save an upload into the project's upload folder and return the path."""
    cfg = get_config()
    target_dir = cfg.upload_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = safe_name(uploaded.filename or "document")
    target = target_dir / filename
    if target.exists():
        stem = target.stem
        suffix = target.suffix
        ts = time.strftime("%Y%m%d_%H%M%S")
        target = target_dir / f"{stem}_{ts}{suffix}"
    uploaded.save(str(target))
    log.info("received upload %s (%.1f KB) -> %s", target.name, target.stat().st_size / 1024, target)
    return target


def _upload_root() -> Path:
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    return UPLOAD_ROOT


def list_models(cfg) -> list[dict]:
    """Candidate .gguf files - a browser cannot open a file dialog on the server."""
    from ..config import PROJECT_ROOT

    directories: list[Path] = []
    configured = str(cfg.get("model.path") or "")
    if configured:
        directories.append(Path(configured).parent)
    directories += [
        PROJECT_ROOT / "models",
        Path.home() / "models",
        Path("/opt/models"),
        Path("/models"),
        Path("C:/models"),
    ]

    seen: set[str] = set()
    found: list[dict] = []
    for directory in directories:
        try:
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.gguf")):
                key = str(path).lower()
                if key in seen:
                    continue
                seen.add(key)
                found.append({
                    "path": str(path), "name": path.name,
                    "size_gb": round(path.stat().st_size / 2 ** 30, 2),
                })
        except OSError:
            continue
    return found


def create_app() -> Flask:
    setup_logging("server")
    cfg = get_config()
    app = Flask(__name__, static_folder=None)
    CORS(app, resources={r"/api/*": {"origins": "*"}})
    app.config["JSON_AS_ASCII"] = False
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

    # ---------------- health & model ----------------
    @app.get("/api/health")
    def health():
        from ..docs.service import SUPPORTED_INPUT

        translator = get_translator()
        return jsonify({
            "status": "ok",
            "version": _version(),
            "branch": _git_branch(),
            "model": {"loaded": translator.backend.is_loaded},
            "glossary_terms": len(translator.glossary.all()),
            "jobs_running": sum(1 for j in registry.all() if j.state == "running"),
            "supported_formats": SUPPORTED_INPUT,
        })

    @app.get("/api/formats")
    def formats():
        from ..docs.service import SUPPORTED_INPUT

        return jsonify({"formats": SUPPORTED_INPUT})

    @app.get("/api/model/status")
    def model_status():
        return jsonify({"loaded": get_translator().backend.is_loaded})

    @app.post("/api/model/load")
    def model_load():
        data = request.get_json(silent=True) or {}
        translator = get_translator()
        path = data.get("path") or cfg.get("model.path")
        if path:
            cfg.set("model.path", str(path))
        for key in ("n_ctx", "n_gpu_layers", "n_batch", "n_threads", "type_k", "type_v",
                    "flash_attn", "offload_kqv", "use_mmap", "use_mlock", "chat_format"):
            if key in data:
                cfg.set(f"model.{key}", data[key])
        cfg.save()
        try:
            translator.backend.load(path=path)
        except BackendError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"loaded": translator.backend.is_loaded})

    @app.post("/api/model/unload")
    def model_unload():
        get_translator().backend.unload()
        return jsonify({"status": "unloaded"})

    # ---------------- text translation ----------------
    @app.post("/api/translate")
    def translate():
        data = request.get_json(silent=True) or {}
        text = data.get("text") or ""
        if not text.strip():
            return jsonify({"text": "", "source_language": data.get("source_lang")})
        translator = get_translator()
        try:
            result = translator.translate_text(
                text,
                src_lang=data.get("source_lang"),
                tgt_lang=data.get("target_lang"),
                use_glossary=data.get("use_glossary"),
                kind=data.get("kind", "body"),
                style=data.get("style"),
            )
        except ModelNotLoaded as exc:
            return jsonify({"error": str(exc), "code": "model_not_loaded"}), 409
        except BackendError as exc:
            return jsonify({"error": str(exc)}), 500
        return jsonify({"text": result, "stats": translator.stats.as_dict()})

    @app.get("/api/styles")
    def styles():
        from ..engine.prompt import SUPPORTED_STYLES
        return jsonify(SUPPORTED_STYLES)

    @app.post("/api/detect")
    def detect():
        data = request.get_json(silent=True) or {}
        return jsonify({"language": detect_language(data.get("text") or "")})

    @app.post("/api/alternatives")
    def alternatives():
        data = request.get_json(silent=True) or {}
        translator = get_translator()
        try:
            variants = translator.alternatives(
                data.get("source_sentence", ""), data.get("translated_sentence", ""),
                data.get("selection", ""), data.get("source_lang", "ru"),
                data.get("target_lang", "en"), bool(data.get("use_glossary", True)),
            )
        except ModelNotLoaded as exc:
            return jsonify({"error": str(exc), "code": "model_not_loaded"}), 409
        return jsonify({"variants": variants})

    @app.post("/api/refine")
    def refine():
        data = request.get_json(silent=True) or {}
        translator = get_translator()
        try:
            sentence = translator.refine(
                data.get("source_sentence", ""), data.get("translated_sentence", ""),
                data.get("selection", ""), data.get("replacement", ""),
                data.get("source_lang", "ru"), data.get("target_lang", "en"),
            )
        except ModelNotLoaded as exc:
            return jsonify({"error": str(exc), "code": "model_not_loaded"}), 409
        return jsonify({"sentence": sentence})

    # ---------------- documents ----------------
    @app.post("/api/document")
    def document():
        import importlib
        from ..engine import acronyms as acronyms_mod
        from ..engine import prompt as prompt_mod
        from ..engine import pipeline as pipeline_mod
        from ..docs import service as doc_service
        try:
            importlib.reload(acronyms_mod)
            importlib.reload(prompt_mod)
            importlib.reload(pipeline_mod)
            importlib.reload(doc_service)
        except Exception:
            pass
        translate_document = doc_service.translate_document

        uploaded = request.files.get("file")
        if uploaded is not None and uploaded.filename:
            # browser: the file itself arrives, there is no path to point at
            data = {key: _coerce(value) for key, value in request.form.items()}
            try:
                source = store_upload(uploaded)
            except OSError as exc:
                return jsonify({"error": f"cannot store the upload: {exc}"}), 500
        else:
            data = request.get_json(silent=True) or {}
            source = Path(data.get("path") or "")
            if not source.exists():
                return jsonify({"error": f"file not found: {source}"}), 404

        translator = get_translator()
        output_dir = None
        if uploaded is not None and uploaded.filename:
            output_dir = cfg.output_dir
            output_dir.mkdir(parents=True, exist_ok=True)
        options = {
            "src_lang": data.get("source_lang") or cfg.get("translation.source_lang"),
            "tgt_lang": data.get("target_lang") or cfg.get("translation.target_lang"),
            "out_format": data.get("out_format", cfg.get("documents.output_format", "same")),
            "use_glossary": data.get("use_glossary"),
            "out_path": data.get("out_path"),
            "out_dir": output_dir,
            "style": data.get("style") or cfg.get("translation.style", "legal"),
            "ui_lang": str(data.get("ui_lang") or cfg.get("ui.language", "ru")).lower(),
        }
        for key in ("translate_images", "translate_headers_footers",
                    "translate_footnotes", "translate_tables", "complex_pdf"):
            if key in data:
                cfg.set(f"documents.{key}", bool(data[key]))

        # Keep the fast specialized translation model (HY-MT2) active
        is_complex = False

        def work(job):
            def progress(fraction: float, stage: str) -> None:
                job.progress, job.stage = fraction, stage

            original_path = str(getattr(translator.backend, "_meta", {}).get("path") or cfg.get("model.path") or "")
            complex_path = str(cfg.get("model.complex_model_path", r"C:\QWEN\qwen3-14b-instruct-q4_k_m.gguf"))
            swapped = False

            if is_complex and complex_path and Path(complex_path).exists():
                try:
                    progress(0.01, f"Выгрузка базовой модели и загрузка Qwen ({Path(complex_path).name})...")
                    log.info("Unloading current model and loading Qwen 14B from %s", complex_path)
                    translator.backend.unload()
                    import gc
                    gc.collect()
                    translator.backend.load(path=complex_path, n_ctx=8192, n_gpu_layers=-1)
                    swapped = True
                except Exception as exc:
                    log.error("Failed to load Qwen 14B (%s): %s; falling back to base model", complex_path, exc)
                    if original_path and Path(original_path).exists():
                        translator.backend.load(path=original_path)

            try:
                result = translate_document(
                    source, translator, progress=progress,
                    cancelled=lambda: job.cancelled, config=cfg, **options,
                )
                return result.as_dict()
            finally:
                if swapped and original_path and Path(original_path).exists():
                    try:
                        progress(1.0, f"Восстановление базовой модели ({Path(original_path).name})...")
                        log.info("Unloading Qwen 14B and restoring base model %s", original_path)
                        translator.backend.unload()
                        import gc
                        gc.collect()
                        translator.backend.load(path=original_path)
                    except Exception as exc:
                        log.error("Failed to restore base model %s: %s", original_path, exc)

        job = registry.submit("document", work)
        return jsonify(job.as_dict()), 202

    @app.get("/api/jobs")
    def jobs():
        return jsonify([j.as_dict() for j in registry.all()])

    @app.get("/api/jobs/<job_id>")
    def job_status(job_id: str):
        job = registry.get(job_id)
        if job is None:
            return jsonify({"error": "unknown job"}), 404
        return jsonify(job.as_dict())

    @app.post("/api/jobs/<job_id>/cancel")
    def job_cancel(job_id: str):
        job = registry.get(job_id)
        if job is None:
            return jsonify({"error": "unknown job"}), 404
        job.cancel()
        return jsonify(job.as_dict())

    @app.get("/api/jobs/<job_id>/download")
    def job_download(job_id: str):
        """Hand the finished document back - the browser has no access to the disk."""
        job = registry.get(job_id)
        if job is None:
            return jsonify({"error": "unknown job"}), 404
        if job.state != "done" or not isinstance(job.result, dict):
            return jsonify({"error": f"job is {job.state}"}), 409
        output = Path(job.result.get("output", ""))
        if not output.exists():
            return jsonify({"error": "the result file is gone"}), 410
        return send_file(str(output), as_attachment=True, download_name=output.name)

    # ---------------- glossary ----------------
    @app.get("/api/glossary")
    def glossary_list():
        glossary = get_glossary()
        src = request.args.get("source_lang")
        tgt = request.args.get("target_lang")
        bidi = request.args.get("bidirectional", "false").lower() in ("true", "1", "yes")
        return jsonify([t.as_dict() for t in glossary.all(src, tgt, bidirectional=bidi)])

    @app.post("/api/glossary")
    def glossary_add():
        data = request.get_json(silent=True) or {}
        try:
            term_id = get_glossary().add(
                data.get("source", ""), data.get("target", ""),
                data.get("source_lang", "ru"), data.get("target_lang", "en"),
                data.get("notes", ""),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"id": term_id}), 201

    @app.put("/api/glossary/<int:term_id>")
    def glossary_update(term_id: int):
        data = request.get_json(silent=True) or {}
        ok = get_glossary().update(term_id, **data)
        return jsonify({"updated": ok})

    @app.delete("/api/glossary/<int:term_id>")
    def glossary_delete(term_id: int):
        return jsonify({"deleted": get_glossary().delete(term_id)})

    @app.post("/api/glossary/import")
    def glossary_import():
        data = request.get_json(silent=True) or {}
        glossary = get_glossary()
        added = 0
        for row in data.get("terms", []):
            try:
                glossary.add(row.get("source", ""), row.get("target", ""),
                             row.get("source_lang", "ru"), row.get("target_lang", "en"),
                             row.get("notes", ""))
                added += 1
            except ValueError:
                continue
        return jsonify({"imported": added})

    # ---------------- settings ----------------
    @app.post("/api/sentences")
    def sentences():
        """Sentence spans, so the web client splits exactly like the engine does."""
        from ..engine.chunker import split_sentences

        text = (request.get_json(silent=True) or {}).get("text") or ""
        spans, position = [], 0
        for sentence in split_sentences(text):
            end = position + len(sentence)
            if sentence.strip():
                spans.append({"start": position, "end": end, "text": sentence.strip()})
            position = end
        return jsonify({"sentences": spans})

    @app.get("/api/models")
    def models():
        """GGUF files we can find - a browser has no file dialog for the server."""
        return jsonify({"models": [], "current": ""})

    @app.get("/api/config")
    def config_get():
        d = cfg.as_dict()
        if "model" in d:
            d["model"] = {"loaded": get_translator().backend.is_loaded}
        return jsonify(d)

    @app.post("/api/config")
    def config_set():
        data = request.get_json(silent=True) or {}
        cfg.update(data)
        cfg.save()
        return jsonify(cfg.as_dict())

    @app.post("/api/shutdown")
    def shutdown():
        log.info("shutdown requested")
        translator = get_translator()
        try:
            translator.backend.unload()
        except Exception:
            pass
        threading.Timer(0.4, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
        return jsonify({"status": "stopping"})

    # ---------------- browser interface ----------------
    @app.get("/")
    def web_index():
        if not (WEB_DIR / "index.html").exists():
            return jsonify({"error": "the web interface is not installed",
                            "api": "/api/health"}), 404
        return send_from_directory(WEB_DIR, "index.html")

    @app.get("/<path:filename>")
    def web_asset(filename: str):
        # /api/* rules are more specific and match first; this guard is belt and braces
        if filename.startswith("api/"):
            return jsonify({"error": "unknown endpoint"}), 404
        candidate = (WEB_DIR / filename).resolve()
        if not str(candidate).startswith(str(WEB_DIR.resolve())) or not candidate.is_file():
            return jsonify({"error": "not found"}), 404
        return send_from_directory(WEB_DIR, filename)

    @app.errorhandler(413)
    def too_large(_exc):
        return jsonify({"error": f"the file is larger than "
                                 f"{MAX_UPLOAD_BYTES // 2 ** 20} MB"}), 413

    @app.errorhandler(500)
    def server_error(exc):  # pragma: no cover
        log.exception("unhandled error")
        return jsonify({"error": str(exc)}), 500

    @app.after_request
    def add_cache_headers(response):
        response.headers.pop("Server", None)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        if not request.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    return app


def _coerce(value: str):
    """Multipart form fields arrive as strings; restore booleans and nulls."""
    lowered = (value or "").strip().lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "none", ""):
        return None
    return value


def detect_language(text: str) -> str:
    """Cheap RU/EN detection by script - enough for a two-language tool."""
    cyrillic = sum(1 for ch in text if "Ѐ" <= ch <= "ӿ")
    latin = sum(1 for ch in text if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    if cyrillic == latin == 0:
        return ""
    return "ru" if cyrillic >= latin else "en"


def _version() -> str:
    from .. import __version__

    return __version__


def _git_branch() -> str:
    try:
        from ..config import PROJECT_ROOT
        head = PROJECT_ROOT / ".git" / "HEAD"
        if head.exists():
            ref = head.read_text(encoding="utf-8").strip()
            if ref.startswith("ref: refs/heads/"):
                return ref.replace("ref: refs/heads/", "")
            return ref[:7]
    except Exception:
        pass
    return "xx"


def run(host: str | None = None, port: int | None = None, debug: bool = False) -> None:
    cfg = get_config()
    host = host or cfg.get("server.host", "127.0.0.1")
    port = int(port or cfg.get("server.port", 8765))
    app = create_app()

    if cfg.get("model.autoload_on_server_start") and cfg.get("model.path"):
        threading.Thread(target=_autoload, daemon=True).start()

    log.info("starting API on http://%s:%s/api", host, port)
    if (WEB_DIR / "index.html").exists():
        log.info("browser interface: http://%s:%s/", host, port)
    if debug:
        app.run(host=host, port=port, debug=True, threaded=True, use_reloader=False)
        return
    try:
        from waitress import serve

        serve(app, host=host, port=port, threads=8, channel_timeout=1200, ident=None)
    except ImportError:                       # pragma: no cover
        app.run(host=host, port=port, threaded=True)


def _autoload() -> None:
    try:
        get_translator().backend.load()
    except Exception as exc:
        log.error("model autoload failed: %s", exc)
