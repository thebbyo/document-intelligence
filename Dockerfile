# syntax=docker/dockerfile:1.7
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS base
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-osd \
 && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
    OMP_THREAD_LIMIT=1 MODEL_DIR=/opt/models DATA_DIR=/data
WORKDIR /app
COPY backend/requirements.txt backend/requirements.lock ./
RUN pip install --no-deps -r requirements.lock
# The embedding model ships in the image, so semantic search needs no network at run time.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/models')" && chmod -R a+rwX /opt/models
RUN useradd --uid 10001 --create-home app && mkdir -p /data && chown app /data

FROM base AS dev
COPY backend/requirements-dev.lock ./
RUN pip install --no-deps -r requirements-dev.lock
COPY backend/ ./
COPY eval/ /eval/
USER app

FROM base AS runtime
COPY backend/app ./app
COPY --from=web /web/dist ./static
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
