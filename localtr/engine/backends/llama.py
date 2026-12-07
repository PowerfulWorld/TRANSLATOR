"""llama-cpp-python backend, tuned for a 16 GB CUDA card.

Concurrency
-----------
A ``Llama`` object owns one context and one KV cache; concurrent calls into it
corrupt that cache and return garbage.  Every request therefore serialises on a
lock - which matches how the GPU executes them anyway - while the surrounding
document pipeline keeps its worker threads busy with extraction, glossary work
and rendering.  Keeping the system prompt byte-identical between requests lets
llama.cpp reuse the cached prefix, which is where the real saving is.

VRAM
----
16 GB has to hold weights + KV cache + compute buffers.  ~9-10 GB of weights
(a 12-14B model at Q4_K_M) with a q8_0 KV cache leaves comfortable headroom at
8-16k context.  ``unload`` drops the object and forces a collection so the
driver actually releases the memory.
"""
from __future__ import annotations

import gc
import inspect
import logging
import os
import threading
import time
from pathlib import Path

from .base import Backend, BackendError, GenerationParams, ModelNotLoaded

log = logging.getLogger("backend.llama")

# ggml type ids used for KV-cache quantisation
GGML_TYPES = {"f32": 0, "f16": 1, "q4_0": 2, "q4_1": 3, "q5_0": 6, "q5_1": 7, "q8_0": 8}
# Форк JamePeng 0.3.49: flash_attn_type — enum llama_flash_attn_type,
# а НЕ строка.  Импортируется лениво, потому что модуль llama_cpp
# доступен только после установки.  Маппинг нужен, чтобы config.py
# мог оставаться человекочитаемым ("auto" | "on" | "off").
_FLASH_ATTN_MAP = {
    "auto": -1,   # LLAMA_FLASH_ATTN_TYPE_AUTO
    "on": 1,      # LLAMA_FLASH_ATTN_TYPE_ENABLED
    "off": 0,     # LLAMA_FLASH_ATTN_TYPE_DISABLED
}

class LlamaBackend(Backend):
    name = "llama"

    def __init__(self) -> None:
        self._llm = None
        self._lock = threading.RLock()
        self._meta: dict = {}
        self._load_lock = threading.Lock()

    # ------------------------------------------------------------------
    @property
    def is_loaded(self) -> bool:
        return self._llm is not None

    def load(self, **kwargs) -> None:
        from ...config import get_config

        cfg = get_config()
        path = str(kwargs.get("path") or cfg.get("model.path") or "")
        if not path:
            raise BackendError("model path is not configured")
        model_path = Path(path)
        if not model_path.exists():
            raise BackendError(f"model file not found: {model_path}")

        with self._load_lock:
            if self._llm is not None:
                self.unload()

            try:
                from llama_cpp import Llama
            except ImportError as exc:  # pragma: no cover
                raise BackendError(
                    "llama-cpp-python is not installed. See docs/INSTALL.md."
                ) from exc

            def opt(key, default=None):
                return kwargs.get(key, cfg.get(f"model.{key}", default))

            n_threads = int(opt("n_threads", 0)) or max(1, (os.cpu_count() or 4) // 2)
            type_k = GGML_TYPES.get(str(opt("type_k", "f16")).lower(), 1)
            type_v = GGML_TYPES.get(str(opt("type_v", "f16")).lower(), 1)
            # Форк JamePeng 0.3.49: flash_attn_type — enum llama_flash_attn_type
            # (-1=auto, 0=disabled, 1=enabled), а не строка.  Config.py
            # хранит человекочитаемое значение; здесь маппим в int.
            flash_attn_str = str(opt("flash_attn_type", "auto")).lower()
            if flash_attn_str not in _FLASH_ATTN_MAP:
                log.warning("unknown flash_attn_type %r, falling back to 'auto'",
                            flash_attn_str)
                flash_attn_str = "auto"
            # Квантизованный V-кэш (q8_0 и др.) требует flash attention:
            # без него llama.cpp выдаёт мусор.
            if type_v != 1 and flash_attn_str == "off":
                log.info("quantised V cache requires flash attention - "
                         "switching flash_attn_type from 'off' to 'auto'")
                flash_attn_str = "auto"
            flash_attn_type = _FLASH_ATTN_MAP[flash_attn_str]

            params = {
                "model_path": str(model_path),
                "n_ctx": int(opt("n_ctx", 8192)),
                "n_gpu_layers": int(opt("n_gpu_layers", -1)),
                "n_batch": int(opt("n_batch", 512)),
                "n_ubatch": int(opt("n_ubatch", 512)),
                "n_threads": n_threads,
                "n_threads_batch": n_threads,
                "offload_kqv": bool(opt("offload_kqv", True)),
                "use_mmap": bool(opt("use_mmap", True)),
                "use_mlock": bool(opt("use_mlock", False)),
                "flash_attn_type": flash_attn_type,
                "type_k": type_k,
                "type_v": type_v,
                "logits_all": False,
                "verbose": False,
            }
            chat_format = opt("chat_format", "") or ""
            if chat_format:
                params["chat_format"] = chat_format

            # llama-cpp-python renames/drops kwargs between releases; only pass
            # what this build actually accepts.
            accepted = set(inspect.signature(Llama.__init__).parameters)
            dropped = sorted(set(params) - accepted)
            if dropped:
                log.warning("llama_cpp build ignores parameters: %s", ", ".join(dropped))
            params = {k: v for k, v in params.items() if k in accepted}

            started = time.time()
            log.info("loading model %s (n_ctx=%s, n_gpu_layers=%s)",
                     model_path.name, params.get("n_ctx"), params.get("n_gpu_layers"))
            try:
                self._llm = Llama(**params)
            except Exception as exc:
                self._llm = None
                raise BackendError(f"failed to load model: {exc}") from exc

            self._meta = {
                "path": str(model_path),
                "name": model_path.name,
                "size_gb": round(model_path.stat().st_size / 2**30, 2),
                "n_ctx": int(self._llm.n_ctx()),
                "n_gpu_layers": params.get("n_gpu_layers"),
                "chat_format": getattr(self._llm, "chat_format", None) or chat_format or "auto",
                "load_seconds": round(time.time() - started, 1),
                "type_k": str(opt("type_k", "f16")),
                "type_v": str(opt("type_v", "f16")),
                "flash_attn_type": flash_attn_type,
            }
            log.info("model ready in %.1fs: %s", self._meta["load_seconds"], self._meta["name"])

    def unload(self) -> None:
        with self._load_lock:
            llm, self._llm = self._llm, None
            if llm is None:
                return
            try:
                close = getattr(llm, "close", None)
                if callable(close):
                    close()
            except Exception as exc:  # pragma: no cover
                log.warning("model close() failed: %s", exc)
            del llm
            gc.collect()
            self._meta = {}
            log.info("model unloaded, VRAM released")

    # ------------------------------------------------------------------
    def info(self) -> dict:
        data = {"backend": self.name, "loaded": self.is_loaded}
        data.update(self._meta)
        return data

    @property
    def context_size(self) -> int:
        return int(self._meta.get("n_ctx", 8192))

    def count_tokens(self, text: str) -> int:
        if self._llm is None:
            return super().count_tokens(text)
        try:
            with self._lock:
                return len(self._llm.tokenize(text.encode("utf-8"), add_bos=False, special=False))
        except Exception:
            return super().count_tokens(text)

    def complete(self, messages: list[dict], params: GenerationParams) -> str:
        if self._llm is None:
            raise ModelNotLoaded("model is not loaded")

        kwargs = {
            "messages": messages,
            "temperature": float(params.temperature),
            "top_p": float(params.top_p),
            "top_k": int(params.top_k),
            "repeat_penalty": float(params.repeat_penalty),
            "max_tokens": int(params.max_tokens),
            "stream": False,
        }
        if params.stop:
            kwargs["stop"] = list(params.stop)
        if params.seed is not None:
            kwargs["seed"] = int(params.seed)

        with self._lock:
            started = time.time()
            try:
                result = self._llm.create_chat_completion(**kwargs)
            except Exception as exc:
                raise BackendError(f"generation failed: {exc}") from exc
            elapsed = time.time() - started

        choice = (result.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        usage = result.get("usage") or {}
        out_tokens = usage.get("completion_tokens") or 0
        if out_tokens:
            log.debug("generated %s tokens in %.2fs (%.1f tok/s)",
                      out_tokens, elapsed, out_tokens / max(elapsed, 1e-6))
        if choice.get("finish_reason") == "length":
            log.warning("generation hit the token limit - output may be truncated")
        return text
