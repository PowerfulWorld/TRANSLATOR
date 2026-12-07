"""Browser interface: static hosting, uploads, downloads and its helper endpoints.

The web front end is not a second implementation - it drives the same REST API
as the Tkinter one.  What is genuinely new, and therefore tested here, is the
plumbing a browser needs: serving the page, receiving a file instead of a path,
handing the result back, and the two lookups the page cannot do on its own
(sentence spans, available models).
"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pytest

WEB_DIR = Path(__file__).resolve().parent.parent / "localtr" / "web"


@pytest.fixture
def client(config, monkeypatch, tmp_path):
    import localtr.config as config_module
    import localtr.server.app as server_app

    monkeypatch.setattr(config_module, "_config", config, raising=False)
    monkeypatch.setattr(server_app, "_translator", None, raising=False)
    monkeypatch.setattr(server_app, "UPLOAD_ROOT", tmp_path / "uploads", raising=False)
    config.set("model.backend", "mock")
    config.set("glossary.db_path", str(tmp_path / "glossary.sqlite3"))
    app = server_app.create_app()
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        yield test_client


def run_job(client, response, timeout: float = 30.0) -> dict:
    job_id = response.get_json()["id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = client.get(f"/api/jobs/{job_id}").get_json()
        if status["state"] not in ("pending", "running"):
            return status
        time.sleep(0.1)
    pytest.fail("the job did not finish in time")


# ====================================================================== hosting
class TestStaticHosting:
    def test_the_page_is_served(self, client):
        response = client.get("/")
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "<title>" in body and 'src="app.js"' in body

    @pytest.mark.parametrize("asset,fragment", [
        ("styles.css", "--accent"),
        ("app.js", "/api"),
        ("i18n.js", "app.title"),
    ])
    def test_assets_are_served(self, client, asset, fragment):
        response = client.get(f"/{asset}")
        assert response.status_code == 200
        assert fragment in response.get_data(as_text=True)

    def test_api_routes_are_not_shadowed(self, client):
        """The catch-all must never swallow an API path."""
        assert client.get("/api/health").get_json()["status"] == "ok"
        assert client.get("/api/nonexistent").status_code == 404

    @pytest.mark.parametrize("path", [
        "../config.py", "..%2fconfig.py", "../../requirements.txt", "nope.js",
    ])
    def test_traversal_and_missing_files_are_refused(self, client, path):
        assert client.get(f"/{path}").status_code == 404

    def test_no_external_resources(self):
        """The machine is offline: nothing may be fetched from the internet."""
        for name in ("index.html", "styles.css", "app.js", "i18n.js"):
            text = (WEB_DIR / name).read_text(encoding="utf-8")
            for marker in ("http://", "https://", "//cdn", "@import url("):
                if marker == "http://" and "http://www.w3.org/2000/svg" in text:
                    text = text.replace("http://www.w3.org/2000/svg", "")
                assert marker not in text, f"{name} references {marker}"


# ====================================================================== uploads
class TestUpload:
    def test_a_browser_upload_is_translated(self, client, tmp_path):
        data = {
            "file": (io.BytesIO("Правила категорирования объектов.".encode("utf-8")),
                     "Постановление N 127.txt"),
            "source_lang": "ru", "target_lang": "en", "use_glossary": "false",
        }
        response = client.post("/api/document", data=data,
                               content_type="multipart/form-data")
        assert response.status_code == 202

        status = run_job(client, response)
        assert status["state"] == "done"
        output = Path(status["result"]["output"])
        assert output.exists()
        assert output.name.startswith("Постановление N 127_")
        assert output.name.endswith("_eng.txt")
        assert "категорирования" not in output.read_text(encoding="utf-8")

    def test_form_flags_are_coerced_to_booleans(self, client):
        data = {
            "file": (io.BytesIO(b"text"), "a.txt"),
            "translate_images": "false", "translate_tables": "true",
        }
        client.post("/api/document", data=data, content_type="multipart/form-data")
        from localtr.config import get_config

        cfg = get_config()
        assert cfg.get("documents.translate_images") is False
        assert cfg.get("documents.translate_tables") is True

    def test_the_path_route_still_works(self, client, tmp_path):
        """The desktop client keeps sending a path - that must not regress."""
        source = tmp_path / "doc.txt"
        source.write_text("Правила категорирования.", encoding="utf-8")
        response = client.post("/api/document", json={
            "path": str(source), "source_lang": "ru", "target_lang": "en"})
        assert response.status_code == 202
        status = run_job(client, response)
        assert status["state"] == "done"
        assert list(tmp_path.glob("doc_*_eng.txt"))

    def test_download_returns_the_document(self, client):
        data = {"file": (io.BytesIO("Категорирование.".encode("utf-8")), "отчёт.txt")}
        response = client.post("/api/document", data=data,
                               content_type="multipart/form-data")
        status = run_job(client, response)
        job_id = status["id"]

        download = client.get(f"/api/jobs/{job_id}/download")
        assert download.status_code == 200
        assert "отчёт_translated.txt" in download.headers["Content-Disposition"] \
            or "attachment" in download.headers["Content-Disposition"]
        assert "Kategorirovanie" in download.get_data(as_text=True)

    def test_download_before_the_job_finishes(self, client, tmp_path):
        from localtr.server.jobs import registry

        job = registry.submit("document", lambda j: time.sleep(2))
        assert client.get(f"/api/jobs/{job.id}/download").status_code == 409

    def test_download_of_an_unknown_job(self, client):
        assert client.get("/api/jobs/deadbeef/download").status_code == 404


class TestSafeName:
    @pytest.mark.parametrize("given,expected", [
        ("Постановление-Правительства.pdf", "Постановление-Правительства.pdf"),
        ("Отчёт 2026.docx", "Отчёт 2026.docx"),
        ("normal_file.txt", "normal_file.txt"),
    ])
    def test_readable_names_survive(self, given, expected):
        from localtr.server.app import safe_name

        assert safe_name(given) == expected

    @pytest.mark.parametrize("given", [
        "../../etc/passwd", "..\\..\\windows\\system32\\a.txt", "a/b/c.txt",
        "bad:name?.txt", "\x00null.txt",
    ])
    def test_separators_and_control_characters_are_removed(self, given):
        from localtr.server.app import safe_name

        cleaned = safe_name(given)
        assert not any(ch in cleaned for ch in '/\\:?*"<>|')
        assert "\x00" not in cleaned

    def test_a_nameless_upload_still_gets_a_name(self):
        from localtr.server.app import safe_name

        assert safe_name("") == "document.txt"
        assert Path(safe_name("archive")).suffix


class TestUploadHousekeeping:
    def test_old_uploads_are_pruned(self, tmp_path, monkeypatch):
        import os

        import localtr.server.app as server_app

        monkeypatch.setattr(server_app, "UPLOAD_ROOT", tmp_path / "uploads")
        root = tmp_path / "uploads"
        root.mkdir()
        old, fresh = root / "up_old", root / "up_new"
        old.mkdir()
        fresh.mkdir()
        stale = time.time() - 48 * 3600
        os.utime(old, (stale, stale))

        assert server_app.prune_uploads() == 1
        assert not old.exists()
        assert fresh.exists()


# ====================================================================== helpers
class TestBrowserHelpers:
    def test_sentence_spans_match_the_text(self, client):
        text = "Первое предложение. Подписан 8 февраля 2018 г. Изменения внесены позже."
        sentences = client.post("/api/sentences",
                                json={"text": text}).get_json()["sentences"]
        assert len(sentences) == 3
        for span in sentences:
            assert text[span["start"]:span["end"]].strip() == span["text"]

    def test_sentence_spans_of_empty_text(self, client):
        assert client.post("/api/sentences", json={"text": "  "}).get_json()["sentences"] == []

    def test_model_listing(self, client, tmp_path, config):
        model = tmp_path / "demo-Q4_K_M.gguf"
        model.write_bytes(b"GGUF" + b"\0" * 4096)
        config.set("model.path", str(model))

        data = client.get("/api/models").get_json()
        assert data["current"] == str(model)
        assert any(entry["name"] == "demo-Q4_K_M.gguf" for entry in data["models"])

    def test_model_listing_survives_a_missing_folder(self, client, config):
        config.set("model.path", "Z:/nowhere/model.gguf")
        assert client.get("/api/models").status_code == 200


class TestInterfaceRequirements:
    """UI promises that are cheap to break and cheap to check.

    These read the shipped sources rather than driving a browser: the point is
    that the markup and styling still carry the guarantees, which a DOM test
    would confirm more slowly and no more convincingly.
    """

    @staticmethod
    def _read(name: str) -> str:
        return (WEB_DIR / name).read_text(encoding="utf-8")

    def test_the_output_format_is_not_a_choice(self):
        """Converting a document means rebuilding it - the one thing this tool
        exists to avoid.  The selector is gone from the page and the script."""
        assert "<select id=\"doc-format\"" not in self._read("index.html")
        assert "$('doc-format')" not in self._read("app.js")

    def test_the_download_button_has_a_ready_state(self):
        """A control that merely stops being disabled is a change nobody sees."""
        assert "btn-download" in self._read("index.html")
        assert ".btn-download.is-ready" in self._read("styles.css")
        assert "setDownloadReady" in self._read("app.js")

    def test_progress_reports_a_percentage_and_an_estimate(self):
        page, script = self._read("index.html"), self._read("app.js")
        assert 'id="doc-percent"' in page and 'id="doc-eta"' in page
        assert "formatDuration" in script and "msg.eta" in script

    def test_the_corporate_palette_is_in_use(self):
        css = self._read("styles.css")
        for colour in ("#2C3946", "#171C24", "#B8674A"):
            assert colour in css, f"{colour} missing from the palette"
        assert "var(--copper)" in css and "var(--header-bg)" in css

    def test_every_new_format_is_offered_for_upload(self):
        page = self._read("index.html")
        for extension in (".xlsx", ".xls", ".pptx", ".ppt", ".doc", ".jpg"):
            assert extension in page, f"{extension} is not accepted by the file input"

    def test_the_eta_strings_exist_in_both_languages(self):
        i18n = self._read("i18n.js")
        assert i18n.count("'msg.eta'") == 2
        assert i18n.count("'unit.minutes'") == 2
