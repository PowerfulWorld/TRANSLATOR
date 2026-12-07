# Optional GGUF / llama.cpp CUDA 12.8+ image compiled specifically for NVIDIA Blackwell (sm_120).
# Use vLLM (vllm/vllm-openai) as primary production engine; use this image only when GGUF models
# (e.g. HY-MT2-7B-Q8_0.gguf) must be served via llama-server or llama-cpp-python.
#
# Build from repository root:
#   docker build -f deploy/docker/gpu-llama-blackwell.Dockerfile -t registry.corp.local/ai/localtr-llama-gpu:latest .

FROM nvidia/cuda:12.8.1-devel-ubuntu24.04 AS builder

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    CUDA_DOCKER_ARCH=120

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    python3-venv \
    python3-dev \
    build-essential \
    cmake \
    ninja-build \
    git \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Build llama.cpp server binary + llama-cpp-python with Blackwell sm_120 support
RUN pip install --no-cache-dir --upgrade pip wheel setuptools && \
    CMAKE_ARGS="-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=120 -DGGML_CUDA_FA_ALL_QUANTS=ON" \
    FORCE_CMAKE=1 \
    pip install --no-cache-dir --no-binary llama-cpp-python llama-cpp-python==0.3.16

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# ---- Runtime stage ----
FROM nvidia/cuda:12.8.1-runtime-ubuntu24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    tesseract-ocr \
    tesseract-ocr-rus \
    tesseract-ocr-eng \
    libreoffice-core \
    libreoffice-writer \
    libreoffice-calc \
    poppler-utils \
    fonts-liberation \
    fonts-dejavu-core \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -g 10001 localtr && \
    useradd -u 10001 -g localtr -m -s /bin/bash localtr

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=localtr:localtr localtr/ ./localtr/
COPY --chown=localtr:localtr assets/ ./assets/
COPY --chown=localtr:localtr run_server.py ./run_server.py

RUN mkdir -p /models /app/logs /app/upload /app/output && \
    chown -R localtr:localtr /app /models

USER 10001:10001
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8080/api/health || exit 1

ENTRYPOINT ["python3", "run_server.py", "--host", "0.0.0.0", "--port", "8080"]
