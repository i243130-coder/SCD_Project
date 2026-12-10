# Build context = repo root:  docker build -f jobs/evaluation/Dockerfile -t $REGISTRY/evaluation:$(git rev-parse --short HEAD) .
FROM python:3.12.7-slim-bookworm AS build
WORKDIR /app
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1

COPY libs/common /libs/common
COPY jobs/evaluation/requirements.txt .
RUN pip install --prefix=/install -r requirements.txt /libs/common

FROM python:3.12.7-slim-bookworm
# Patch OS packages so the Trivy CRITICAL gate passes (base image packages go stale).
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 10001 app
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 EVAL_ROOT=/app EVAL_OUT=/tmp/eval-results
COPY --from=build /install /usr/local
COPY jobs/evaluation/src/ ./src/
COPY eval /app/eval
COPY config /app/config
COPY registry.lock /app/registry.lock
USER 10001
EXPOSE 8000
CMD ["python", "-m", "src.harness"]
