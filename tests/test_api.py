"""REST API tests against the Flask test client (mock backend, no network)."""
from __future__ import annotations

import time

import pytest


@pytest.fixture
def client(config, monkeypatch, tmp_path):
    import localtr.config as config_module
    import localtr.server.app as server_app

    monkeypatch.setattr(config_module, "_config", config, raising=False)
    monkeypatch.setattr(server_app, "_translator", None, raising=False)
    config.set("model.backend", "mock")
    config.set("glossary.db_path", str(tmp_path / "glossary.sqlite3"))
    app = server_app.create_app()
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        yield test_client


class TestHealthAndModel:
    def test_health(self, client):
        data = client.get("/api/health").get_json()
        assert data["status"] == "ok"
        assert data["model"]["backend"] == "mock"

    def test_model_status(self, client):
        assert client.get("/api/model/status").get_json()["loaded"] is True

    def test_load_rejects_a_missing_file(self, client, monkeypatch):
        import localtr.server.app as server_app
        from localtr.engine.backends.llama import LlamaBackend

        backend = LlamaBackend()
        monkeypatch.setattr(server_app.get_translator(), "backend", backend)
        response = client.post("/api/model/load", json={"path": "C:/nope/model.gguf"})
        assert response.status_code == 400
        assert "not found" in response.get_json()["error"]


class TestTranslate:
    def test_translates_text(self, client):
        data = client.post("/api/translate", json={
            "text": "Правила категорирования", "source_lang": "ru",
            "target_lang": "en"}).get_json()
        assert data["text"] == "Pravila kategorirovaniya"

    def test_empty_text(self, client):
        assert client.post("/api/translate", json={"text": "  "}).get_json()["text"] == ""

    def test_detects_language(self, client):
        assert client.post("/api/detect", json={"text": "Правила"}).get_json()["language"] == "ru"
        assert client.post("/api/detect", json={"text": "Rules"}).get_json()["language"] == "en"

    def test_alternatives_and_refine(self, client):
        variants = client.post("/api/alternatives", json={
            "source_sentence": "Правила", "translated_sentence": "Rules",
            "selection": "Rules"}).get_json()["variants"]
        assert variants
        sentence = client.post("/api/refine", json={
            "source_sentence": "Правила", "translated_sentence": "Rules",
            "selection": "Rules", "replacement": "Procedures"}).get_json()["sentence"]
        assert "Procedures" in sentence


class TestGlossaryApi:
    def test_crud_cycle(self, client):
        created = client.post("/api/glossary",
                              json={"source": "договор", "target": "agreement"})
        assert created.status_code == 201
        term_id = created.get_json()["id"]

        rows = client.get("/api/glossary").get_json()
        assert any(r["source"] == "договор" for r in rows)

        assert client.put(f"/api/glossary/{term_id}",
                          json={"target": "contract"}).get_json()["updated"]
        assert client.delete(f"/api/glossary/{term_id}").get_json()["deleted"]
        assert client.get("/api/glossary").get_json() == []

    def test_rejects_an_empty_term(self, client):
        assert client.post("/api/glossary", json={"source": "", "target": "x"}).status_code == 400

    def test_bulk_import(self, client):
        payload = {"terms": [{"source": "сеть", "target": "network"},
                             {"source": "узел", "target": "node"},
                             {"source": "", "target": "skip"}]}
        assert client.post("/api/glossary/import", json=payload).get_json()["imported"] == 2


class TestDocumentJobs:
    def test_job_lifecycle(self, client, tmp_path):
        source = tmp_path / "doc.txt"
        source.write_text("Правила категорирования объектов.\n\nВторой абзац.",
                          encoding="utf-8")

        response = client.post("/api/document", json={
            "path": str(source), "source_lang": "ru", "target_lang": "en"})
        assert response.status_code == 202
        job_id = response.get_json()["id"]

        for _ in range(100):
            status = client.get(f"/api/jobs/{job_id}").get_json()
            if status["state"] not in ("pending", "running"):
                break
            time.sleep(0.1)
        assert status["state"] == "done"
        assert status["progress"] == 1.0

        outputs = list(tmp_path.glob("doc_*_eng.txt"))
        assert len(outputs) == 1, f"expected one translated file, got {outputs}"
        output = outputs[0]
        assert "категорирования" not in output.read_text(encoding="utf-8")

    def test_missing_file(self, client):
        response = client.post("/api/document", json={"path": "C:/nope/x.docx"})
        assert response.status_code == 404

    def test_unknown_job(self, client):
        assert client.get("/api/jobs/deadbeef").status_code == 404


class TestConfigApi:
    def test_round_trip(self, client):
        client.post("/api/config", json={"translation": {"temperature": 0.42}})
        assert client.get("/api/config").get_json()["translation"]["temperature"] == 0.42
