from unittest.mock import AsyncMock

import httpx
from fastapi.testclient import TestClient

import app as gateway_app


client = TestClient(gateway_app.app)


def test_healthz():
    resp = client.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "version" in data


def test_metrics_exposed():
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "llm_gateway_requests_total" in resp.text


def test_translate_success(monkeypatch):
    fake_response = httpx.Response(
        200,
        json={"choices": [{"message": {"content": "Hello, world!"}}]},
        request=httpx.Request("POST", gateway_app.LLM_URL),
    )
    mock_post = AsyncMock(return_value=fake_response)
    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)

    resp = client.post("/translate", json={"text": "Привет, мир!"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["translation"] == "Hello, world!"
    assert body["version"] == gateway_app.APP_VERSION
    assert "duration_s" in body
    mock_post.assert_awaited_once()


def test_translate_upstream_error(monkeypatch):
    mock_post = AsyncMock(side_effect=httpx.ConnectError("connection refused"))
    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)

    resp = client.post("/translate", json={"text": "Тест сбоя"})
    assert resp.status_code == 502
    assert resp.json()["detail"] == "Upstream LLM inference failed"
