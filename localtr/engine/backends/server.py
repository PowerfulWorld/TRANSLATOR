"""Talk to a running ``llama-server`` over its OpenAI-compatible API.

Why this exists alongside the in-process backend
------------------------------------------------
Translating a scanned document needs two models - a vision model to read the
page and a translation model to render it - and 16 GB does not hold both
comfortably if each is loaded into its own Python process.  ``llama-server``
in router mode keeps one process, one CUDA context and one VRAM budget, and
swaps between the models it was given:

    llama-server --models-dir ./models --models-max 3 --host 127.0.0.1 --port 8080

The translator then addresses them by name - ``translator`` and ``ocr`` - over
HTTP, which is also what makes the OCR-to-translation hand-off in this project
a single hop instead of two processes negotiating over a file.

The server listens on localhost only.  Nothing but Flask faces outward.

The in-process backend is still the default: it is one less moving part when
only text is being translated.  This one is chosen with ``model.backend =
"server"``.
"""
from __future__ import annotations

import base64
import json
import logging
import threading
from typing import Any

from .base import Backend, BackendError, GenerationParams, ModelNotLoaded

log = logging.getLogger("backend.server")

DEFAULT_ENDPOINT = "http://127.0.0.1:8080/v1/chat/completions"
HEALTH_SUFFIX = "/health"


class ServerBackend(Backend):
    """An OpenAI-compatible chat endpoint, usually llama-server in router mode."""

    name = "server"

    def __init__(self, endpoint: str = DEFAULT_ENDPOINT, model: str = "translator",
                 timeout: float = 600.0, config=None):
        self.endpoint = endpoint
        self.model = model
        self.timeout = timeout
        self.config = config
        self._lock = threading.Lock()
        self._checked = False
        self._n_ctx = 8192

    # ------------------------------------------------------------------
    def load(self, **kwargs) -> None:
        """Confirm the server answers and remember which model to address.

        There is nothing to load - the weights live in llama-server - so this
        is a reachability check.  Failing here rather than on the first
        translation is the difference between one clear error at startup and a
        document that dies halfway through.
        """
        self.endpoint = kwargs.get("endpoint") or self.endpoint
        self.model = kwargs.get("model") or self.model
        self._n_ctx = int(kwargs.get("n_ctx") or self._n_ctx)
        try:
            import requests
        except ImportError as exc:                      # pragma: no cover
            raise BackendError("requests is not installed") from exc

        health = self.endpoint.split("/v1/")[0] + HEALTH_SUFFIX
        try:
            response = requests.get(health, timeout=10)
            ok = response.status_code == 200
        except Exception:
            ok = False
        if not ok:
            # /health is llama-server specific; a generic endpoint may not have
            # it, so fall back to asking for a single token.
            try:
                self._post([{"role": "user", "content": "ping"}],
                           GenerationParams(max_tokens=1), timeout=15)
            except Exception as exc:
                raise BackendError(
                    f"no model server at {self.endpoint} ({exc}). Start it with "
                    f"tools/start_router.ps1, or set model.backend to 'llama'.") from exc
        self._checked = True
        log.info("using model server at %s (model=%s)", self.endpoint, self.model)

    def unload(self) -> None:
        """Nothing is held here; the server owns the weights."""
        self._checked = False

    @property
    def is_loaded(self) -> bool:
        return self._checked

    def info(self) -> dict:
        return {"backend": self.name, "loaded": self._checked,
                "endpoint": self.endpoint, "model": self.model,
                "n_ctx": self._n_ctx}

    @property
    def context_size(self) -> int:
        return self._n_ctx

    # ------------------------------------------------------------------
    def complete(self, messages: list[dict], params: GenerationParams | None = None) -> str:
        if not self._checked:
            raise ModelNotLoaded("the model server has not been contacted yet")
        return self._post(messages, params or GenerationParams())

    def _post(self, messages: list[dict], params: GenerationParams,
              timeout: float | None = None, model: str | None = None) -> str:
        import requests

        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "temperature": params.temperature,
            "top_p": params.top_p,
            "top_k": params.top_k,
            "repeat_penalty": params.repeat_penalty,
            "max_tokens": params.max_tokens,
            "stream": False,
        }
        if params.stop:
            payload["stop"] = list(params.stop)
        if params.seed is not None:
            payload["seed"] = params.seed

        # Serialised for the same reason as the in-process backend: the server
        # holds one KV cache per model, and overlapping requests make it swap
        # models back and forth instead of answering.
        with self._lock:
            try:
                response = requests.post(self.endpoint, json=payload,
                                         timeout=timeout or self.timeout)
            except Exception as exc:
                raise BackendError(f"model server unreachable: {exc}") from exc
        if response.status_code >= 400:
            raise BackendError(
                f"model server returned {response.status_code}: {response.text[:300]}")
        try:
            data = response.json()
            return data["choices"][0]["message"]["content"] or ""
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise BackendError(f"unexpected reply from the model server: {exc}") from exc

    # ------------------------------------------------------------------
    def describe_image(self, image_bytes: bytes, prompt: str, *,
                       model: str = "ocr", temperature: float = 0.02,
                       media_type: str = "image/png", max_tokens: int = 4096) -> str:
        """Send a page image to the vision model and return what it read.

        This is the OCR half of the router: same process, same endpoint, a
        different model name.  The caller chooses the prompt - "OCR markdown"
        for prose, "OCR HTML table" for a page with a grid, because markdown
        cannot express a merged cell and the table would come back flattened.
        """
        encoded = base64.b64encode(image_bytes).decode("ascii")
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url",
                 "image_url": {"url": f"data:{media_type};base64,{encoded}"}},
            ],
        }]
        return self._post(messages,
                          GenerationParams(temperature=temperature, top_p=1.0,
                                           top_k=0, repeat_penalty=1.0,
                                           max_tokens=max_tokens),
                          model=model)
