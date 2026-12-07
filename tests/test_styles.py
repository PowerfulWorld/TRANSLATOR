import pytest
from localtr.engine import prompt
from localtr.engine.pipeline import TextItem, Translator
from localtr.engine.backends.base import Backend, GenerationParams
from localtr.server.app import create_app


class DummyBackend(Backend):
    def __init__(self):
        self.loaded = True
        self.calls = []

    def is_loaded(self) -> bool:
        return True

    def load(self, path=None) -> None:
        self.loaded = True

    def unload(self) -> None:
        self.loaded = False

    def info(self) -> dict:
        return {"loaded": True, "backend": "dummy", "model": "dummy"}

    def complete(self, messages, params) -> str:
        self.calls.append((messages, params))
        return "Переведенный текст в соответствии с условиями договора."

    def count_tokens(self, text: str) -> int:
        return len(text.split())


def test_supported_styles_definition():
    assert "legal" in prompt.SUPPORTED_STYLES
    assert "technical" in prompt.SUPPORTED_STYLES
    assert "business" in prompt.SUPPORTED_STYLES
    assert "general" in prompt.SUPPORTED_STYLES


def test_build_messages_style_injection():
    # Legal style EN->RU
    msgs = prompt.build_messages("Agreement pursuant to Section 1", "en", "ru", style="legal")
    sys_content = msgs[0]["content"]
    assert "TRANSLATION REGISTER & STYLE (LEGAL)" in sys_content
    assert "падежное управление" in sys_content

    # Technical style RU->EN
    msgs_tech = prompt.build_messages("Спецификация оборудования", "ru", "en", style="technical")
    sys_tech = msgs_tech[0]["content"]
    assert "TRANSLATION REGISTER & STYLE (TECHNICAL)" in sys_tech
    assert "Technical & Engineering Register" in sys_tech

    # Business style RU->EN
    msgs_biz = prompt.build_messages("Квартальные финансовые результаты", "ru", "en", style="business")
    sys_biz = msgs_biz[0]["content"]
    assert "TRANSLATION REGISTER & STYLE (BUSINESS)" in sys_biz

    # General style RU->EN
    msgs_gen = prompt.build_messages("Тихий осенний вечер", "ru", "en", style="general")
    sys_gen = msgs_gen[0]["content"]
    assert "TRANSLATION REGISTER & STYLE (GENERAL)" in sys_gen


def test_translator_pipeline_passes_style():
    backend = DummyBackend()
    translator = Translator(backend=backend)
    res = translator.translate_text("Test legal clause", "en", "ru", style="legal")
    assert res == "Переведенный текст в соответствии с условиями договора."
    assert len(backend.calls) == 1
    messages, _ = backend.calls[0]
    assert "TRANSLATION REGISTER & STYLE (LEGAL)" in messages[0]["content"]


def test_api_styles_endpoint():
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()

    resp = client.get("/api/styles")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "legal" in data
    assert "technical" in data
    assert "business" in data
    assert "general" in data
