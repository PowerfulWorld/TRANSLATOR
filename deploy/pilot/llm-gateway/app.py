import json
import logging
import os
import time

import httpx
from fastapi import FastAPI, HTTPException
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, Histogram, make_asgi_app
from pydantic import BaseModel, Field

LLM_URL = os.getenv("LLM_URL", "http://llama-cpu.llm-app.svc.cluster.local:8080/v1/chat/completions")
OTEL_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
APP_VERSION = os.getenv("APP_VERSION", "v1")

if OTEL_ENDPOINT:
    provider = TracerProvider(
        resource=Resource.create({"service.name": "llm-gateway-api", "service.version": APP_VERSION})
    )
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=OTEL_ENDPOINT, insecure=True)))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()

log = logging.getLogger("llm-gateway")
logging.basicConfig(level=logging.INFO, format="%(message)s")

REQS = Counter("llm_gateway_requests_total", "Total translation requests", ["version", "status"])
LAT = Histogram("llm_gateway_latency_seconds", "Translation request latency seconds", ["version"])

app = FastAPI(title="Pilot LLM Gateway API", version=APP_VERSION)
app.mount("/metrics", make_asgi_app())
if OTEL_ENDPOINT:
    FastAPIInstrumentor.instrument_app(app)


class PromptIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


@app.get("/healthz")
def healthz():
    return {"status": "ok", "version": APP_VERSION}


@app.post("/translate")
async def translate(body: PromptIn):
    t0 = time.perf_counter()
    span = trace.get_current_span()
    ctx = span.get_span_context()
    trace_id = format(ctx.trace_id, "032x") if ctx and ctx.is_valid else "none"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                LLM_URL,
                json={
                    "model": "qwen-cpu",
                    "messages": [
                        {"role": "system", "content": "Translate Russian to English concisely."},
                        {"role": "user", "content": body.text},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 128,
                },
            )
            resp.raise_for_status()
            answer = resp.json()["choices"][0]["message"]["content"]
        dt = round(time.perf_counter() - t0, 3)
        REQS.labels(version=APP_VERSION, status="200").inc()
        LAT.labels(version=APP_VERSION).observe(dt)
        log.info(json.dumps({"event": "translated", "version": APP_VERSION, "duration_s": dt, "trace_id": trace_id}))
        return {"translation": answer, "version": APP_VERSION, "duration_s": dt, "trace_id": trace_id}
    except Exception as exc:
        REQS.labels(version=APP_VERSION, status="502").inc()
        log.error(json.dumps({"event": "error", "error": str(exc), "trace_id": trace_id}))
        raise HTTPException(status_code=502, detail="Upstream LLM inference failed") from exc
