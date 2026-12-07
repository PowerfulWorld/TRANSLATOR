"""The HTTP backend that talks to llama-server in router mode.

Router mode is what lets one process hold both the translation model and the
vision model, so a scanned document does not need two CUDA contexts and two
copies of a 16 GB budget.  These tests use a stub transport: the point is the
protocol and the failure handling, not llama.cpp.
"""
from __future__ import annotations

import base64
import json

import pytest

from localtr.engine.backends.base import BackendError, GenerationParams, ModelNotLoaded
from localtr.engine.backends.server import ServerBackend


class Reply:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload if payload is not None else {
            "choices": [{"message": {"content": "translated text"}}]}
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload


@pytest.fixture
def transport(monkeypatch):
    """Capture what the backend sends without opening a socket."""
    sent = {"posts": [], "gets": []}

    def fake_post(url, json=None, timeout=None, **kwargs):
        sent["posts"].append({"url": url, "body": json, "timeout": timeout})
        return sent.get("reply", Reply())

    def fake_get(url, timeout=None, **kwargs):
        sent["gets"].append(url)
        return Reply(status=sent.get("health", 200))

    import requests

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(requests, "get", fake_get)
    return sent


class TestReachability:
    def test_health_is_checked_on_load(self, transport):
        backend = ServerBackend()
        backend.load()
        assert backend.is_loaded
        assert transport["gets"] == ["http://127.0.0.1:8080/health"]

    def test_a_server_without_health_still_loads(self, transport):
        """Only llama-server has /health; a generic endpoint gets a ping."""
        transport["health"] = 404
        backend = ServerBackend()
        backend.load()
        assert backend.is_loaded
        assert transport["posts"], "no fallback ping was sent"
        assert transport["posts"][0]["body"]["max_tokens"] == 1

    def test_an_unreachable_server_fails_loudly_and_early(self, monkeypatch):
        """One clear error at startup beats a document dying halfway."""
        import requests

        def boom(*args, **kwargs):
            raise requests.ConnectionError("refused")

        monkeypatch.setattr(requests, "get", boom)
        monkeypatch.setattr(requests, "post", boom)
        with pytest.raises(BackendError) as excinfo:
            ServerBackend().load()
        message = str(excinfo.value)
        assert "no model server" in message
        assert "start_router" in message or "model.backend" in message

    def test_completing_before_loading_is_refused(self):
        with pytest.raises(ModelNotLoaded):
            ServerBackend().complete([{"role": "user", "content": "hi"}])


class TestProtocol:
    def test_sampling_parameters_are_forwarded(self, transport):
        backend = ServerBackend()
        backend.load()
        backend.complete([{"role": "user", "content": "привет"}],
                         GenerationParams(temperature=0.1, top_p=0.9, top_k=40,
                                          repeat_penalty=1.02, max_tokens=256,
                                          stop=("</s>",), seed=7))
        body = transport["posts"][-1]["body"]
        assert body["model"] == "translator"
        assert body["temperature"] == 0.1 and body["top_k"] == 40
        assert body["max_tokens"] == 256 and body["stop"] == ["</s>"]
        assert body["seed"] == 7
        assert body["stream"] is False

    def test_the_reply_content_is_returned(self, transport):
        backend = ServerBackend()
        backend.load()
        assert backend.complete([{"role": "user", "content": "x"}]) == "translated text"

    def test_an_http_error_is_reported_with_its_body(self, transport):
        backend = ServerBackend()
        backend.load()
        transport["reply"] = Reply(status=500, text="model not found")
        with pytest.raises(BackendError) as excinfo:
            backend.complete([{"role": "user", "content": "x"}])
        assert "500" in str(excinfo.value) and "model not found" in str(excinfo.value)

    def test_a_malformed_reply_is_reported(self, transport):
        backend = ServerBackend()
        backend.load()
        transport["reply"] = Reply(payload={"nonsense": True})
        with pytest.raises(BackendError):
            backend.complete([{"role": "user", "content": "x"}])

    def test_unloading_keeps_the_weights_on_the_server(self, transport):
        backend = ServerBackend()
        backend.load()
        backend.unload()
        assert backend.is_loaded is False       # only our handle is dropped


class TestVision:
    def test_an_image_goes_to_the_ocr_model_as_base64(self, transport):
        backend = ServerBackend()
        backend.load()
        backend.describe_image(b"\x89PNG_pretend", "OCR HTML table")

        body = transport["posts"][-1]["body"]
        assert body["model"] == "ocr"           # not the translation model
        content = body["messages"][0]["content"]
        assert content[0]["text"] == "OCR HTML table"
        url = content[1]["image_url"]["url"]
        assert url.startswith("data:image/png;base64,")
        assert base64.b64decode(url.split(",", 1)[1]) == b"\x89PNG_pretend"

    def test_recognition_is_not_a_creative_task(self, transport):
        backend = ServerBackend()
        backend.load()
        backend.describe_image(b"x", "OCR markdown")
        assert transport["posts"][-1]["body"]["temperature"] == 0.02


class TestWiring:
    def test_the_config_selects_this_backend(self, config, monkeypatch):
        import localtr.config as config_module

        monkeypatch.setattr(config_module, "_config", config, raising=False)
        config.set("model.backend", "server")
        config.set("model.autoload_on_server_start", False)

        from localtr.engine.pipeline import build_translator

        assert isinstance(build_translator().backend, ServerBackend)

    def test_the_endpoint_comes_from_the_config(self, config, monkeypatch):
        import localtr.config as config_module

        monkeypatch.setattr(config_module, "_config", config, raising=False)
        config.set("model.backend", "server")
        config.set("model.server_endpoint", "http://127.0.0.1:9001/v1/chat/completions")
        config.set("model.server_model", "hy-mt2")

        from localtr.engine.pipeline import build_translator

        backend = build_translator().backend
        assert backend.endpoint.endswith(":9001/v1/chat/completions")
        assert backend.model == "hy-mt2"
