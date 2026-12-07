# Production CPU image for localtr API, Web UI, document handlers, Tesseract OCR and LibreOffice.
# Inference runs remotely on GPU Worker Node via vLLM / OpenAI-compatible API (no CUDA bloat here).
# Build from repository root:
#   docker build -f deploy/docker/app-cpu.Dockerfile -t registry.corp.local/ai/localtr-api:latest .

FROM python:3.12-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    gcc \
    libxml2-dev \
    libxslt1-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /wheels
COPY requirements.txt .
# Keep only non-CUDA deps + gunicorn/psycopg/redis/boto3 for stateless K8s mode
RUN pip wheel --no-cache-dir --wheel-dir /wheels/pkgs -r requirements.txt && \
    pip wheel --no-cache-dir --wheel-dir /wheels/pkgs \
      gunicorn==23.0.0 \
      psycopg[binary]==3.2.3 \
      redis==5.2.1 \
      boto3==1.35.90 \
      opencv-python-headless==4.10.0.84 \
      rapidocr-onnxruntime==1.4.4

# ---- Final minimal runtime ----
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/localtr

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-rus \
    tesseract-ocr-eng \
    libreoffice-core \
    libreoffice-writer \
    libreoffice-calc \
    libreoffice-impress \
    poppler-utils \
    fonts-liberation \
    fonts-dejavu-core \
    libglib2.0-0 \
    libgl1 \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -g 10001 localtr && \
    useradd -u 10001 -g localtr -m -s /bin/bash localtr

WORKDIR /app

COPY --from=builder /wheels/pkgs /tmp/pkgs
RUN pip install --no-cache-dir --no-index --find-links /tmp/pkgs /tmp/pkgs/*.whl && \
    rm -rf /tmp/pkgs

COPY --chown=localtr:localtr localtr/ ./localtr/
COPY --chown=localtr:localtr assets/ ./assets/
COPY --chown=localtr:localtr run_server.py ./run_server.py

RUN mkdir -p /app/upload /app/output /app/logs /tmp/localtr_uploads && \
    chown -R localtr:localtr /app /tmp/localtr_uploads

USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8080/api/health || exit 1

ENTRYPOINT ["python3", "run_server.py", "--host", "0.0.0.0", "--port", "8080"]
