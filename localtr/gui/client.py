"""HTTP client for the local API, plus the server subprocess lifecycle."""
from __future__ import annotations

import logging
import socket
import subprocess
import sys
import time
from pathlib import Path

import requests

log = logging.getLogger("gui.client")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class ApiError(RuntimeError):
    def __init__(self, message: str, code: str = "", status: int = 0):
        super().__init__(message)
        self.code = code
        self.status = status


class ApiClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765, timeout: int = 900):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.session = requests.Session()

    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}/api"

    # ---------------- plumbing ----------------
    def _request(self, method: str, path: str, timeout: int | None = None, **kwargs):
        url = f"{self.base}{path}"
        try:
            response = self.session.request(
                method, url, timeout=timeout or self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise ApiError(f"server unavailable: {exc}") from exc
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            raise ApiError(payload.get("error") or response.text[:300],
                           payload.get("code", ""), response.status_code)
        if not response.content:
            return None
        return response.json()

    # ---------------- endpoints ----------------
    def health(self, timeout: int = 3) -> dict:
        return self._request("GET", "/health", timeout=timeout)

    def model_status(self, timeout: int = 5) -> dict:
        return self._request("GET", "/model/status", timeout=timeout)

    def load_model(self, path: str, **options) -> dict:
        return self._request("POST", "/model/load", json={"path": path, **options},
                             timeout=1800)

    def unload_model(self) -> dict:
        return self._request("POST", "/model/unload", timeout=120)

    def translate(self, text: str, source_lang: str, target_lang: str,
                  use_glossary: bool = True) -> str:
        data = self._request("POST", "/translate", json={
            "text": text, "source_lang": source_lang,
            "target_lang": target_lang, "use_glossary": use_glossary,
        })
        return (data or {}).get("text", "")

    def detect(self, text: str) -> str:
        return (self._request("POST", "/detect", json={"text": text[:800]},
                              timeout=10) or {}).get("language", "")

    def alternatives(self, source_sentence: str, translated_sentence: str, selection: str,
                     source_lang: str, target_lang: str, use_glossary: bool = True) -> list[str]:
        data = self._request("POST", "/alternatives", json={
            "source_sentence": source_sentence, "translated_sentence": translated_sentence,
            "selection": selection, "source_lang": source_lang,
            "target_lang": target_lang, "use_glossary": use_glossary,
        }, timeout=180)
        return (data or {}).get("variants", [])

    def refine(self, source_sentence: str, translated_sentence: str, selection: str,
               replacement: str, source_lang: str, target_lang: str) -> str:
        data = self._request("POST", "/refine", json={
            "source_sentence": source_sentence, "translated_sentence": translated_sentence,
            "selection": selection, "replacement": replacement,
            "source_lang": source_lang, "target_lang": target_lang,
        }, timeout=180)
        return (data or {}).get("sentence", translated_sentence)

    def start_document(self, path: str, **options) -> dict:
        return self._request("POST", "/document", json={"path": path, **options}, timeout=30)

    def job(self, job_id: str) -> dict:
        return self._request("GET", f"/jobs/{job_id}", timeout=15)

    def cancel_job(self, job_id: str) -> dict:
        return self._request("POST", f"/jobs/{job_id}/cancel", timeout=15)

    def glossary(self) -> list[dict]:
        return self._request("GET", "/glossary", timeout=20) or []

    def glossary_add(self, source: str, target: str, source_lang: str = "ru",
                     target_lang: str = "en", notes: str = "") -> dict:
        return self._request("POST", "/glossary", json={
            "source": source, "target": target, "source_lang": source_lang,
            "target_lang": target_lang, "notes": notes}, timeout=20)

    def glossary_delete(self, term_id: int) -> dict:
        return self._request("DELETE", f"/glossary/{term_id}", timeout=20)

    def get_config(self) -> dict:
        return self._request("GET", "/config", timeout=15) or {}

    def set_config(self, data: dict) -> dict:
        return self._request("POST", "/config", json=data, timeout=15) or {}

    def shutdown(self) -> None:
        try:
            self._request("POST", "/shutdown", timeout=5)
        except ApiError:
            pass


# ----------------------------------------------------------------------
def port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


class ServerProcess:
    """Starts run_server.py as a child process and stops it on exit.

    If something is already listening on the port the existing server is
    reused - two processes would each load the model and exhaust the VRAM.
    """

    def __init__(self, host: str, port: int, backend: str = ""):
        self.host = host
        self.port = port
        self.backend = backend
        self.process: subprocess.Popen | None = None
        self.adopted = False

    def start(self, wait_seconds: float = 90.0) -> bool:
        if port_in_use(self.host, self.port):
            log.info("a server is already listening on %s:%s - reusing it",
                     self.host, self.port)
            self.adopted = True
            return True

        command = [sys.executable, str(PROJECT_ROOT / "run_server.py"),
                   "--host", self.host, "--port", str(self.port)]
        if self.backend:
            command += ["--backend", self.backend]

        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        log.info("starting server: %s", " ".join(command))
        self.process = subprocess.Popen(
            command, cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **kwargs,
        )

        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if port_in_use(self.host, self.port):
                return True
            if self.process.poll() is not None:
                log.error("server exited immediately with code %s", self.process.returncode)
                return False
            time.sleep(0.3)
        return False

    def stop(self, client: ApiClient | None = None) -> None:
        if self.adopted or self.process is None:
            return
        if client is not None:
            client.shutdown()
        try:
            self.process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            log.warning("server did not stop in time - terminating")
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
