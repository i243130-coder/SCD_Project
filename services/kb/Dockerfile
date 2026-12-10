# Build context = repo root:  docker build -f services/kb/Dockerfile -t $REGISTRY/kb:$(git rev-parse --short HEAD) .
FROM python:3.12.7-slim-bookworm AS build
WORKDIR /app
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10

# Dependencies first, so a change in libs/common does not download them again; the cache mount is shared by all modules.
COPY services/kb/requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --prefix=/install -r requirements.txt
COPY libs/common /libs/common
RUN --mount=type=cache,target=/root/.cache/pip PYTHONPATH=/install/lib/python3.12/site-packages pip install --prefix=/install --no-deps /libs/common

FROM python:3.12.7-slim-bookworm
# Patch OS packages so the Trivy CRITICAL gate passes (base image packages go stale).
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 10001 app
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=build /install /usr/local
COPY services/kb/src/ ./src/
# live_ingest.py reuses the ingestion job's card rules
COPY jobs/ingestion/src/ingest.py ./src/m6i_ingest.py

USER 10001
EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
