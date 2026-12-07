# GPU-accelerated Coordinate OCR + Layout Analysis + Inpainting microservice
# Provides word/line bounding boxes + reading order + clean text removal for scanned PDFs and embedded images.
# Targets CUDA 12.8+ (Blackwell RTX PRO 6000).
#
# Build:
#   docker build -f deploy/docker/ocr-vision-service.Dockerfile -t registry.corp.local/ai/ocr-layout-svc:latest .

FROM nvidia/cuda:12.8.1-runtime-ubuntu24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    python3-venv \
    tesseract-ocr \
    tesseract-ocr-rus \
    tesseract-ocr-eng \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# PyTorch cu128 for Blackwell + Layout/OCR/Inpainting engines
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cu128 \
      torch torchvision && \
    pip install --no-cache-dir \
      fastapi==0.115.6 \
      uvicorn[standard]==0.34.0 \
      pillow==11.0.0 \
      pymupdf==1.28.2 \
      opencv-python-headless==4.10.0.84 \
      surya-ocr==0.9.3 \
      paddleocr==2.9.1 \
      simple-lama-inpainting==0.1.2

RUN groupadd -g 10001 ocrsvc && \
    useradd -u 10001 -g ocrsvc -m -s /bin/bash ocrsvc && \
    mkdir -p /models/ocr /app && chown -R ocrsvc:ocrsvc /models /app

WORKDIR /app
USER 10001:10001

EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8090/health || exit 1

# Placeholder entrypoint: supply FastAPI wrapper app.py or mount via ConfigMap/code
CMD ["python3", "-m", "uvicorn", "ocr_service:app", "--host", "0.0.0.0", "--port", "8090"]
