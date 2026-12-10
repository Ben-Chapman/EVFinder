# syntax=docker/dockerfile:1.7
# Multi-stage container build: static SvelteKit bundle + FastAPI runtime (OPS-001, OPS-004).

FROM node:22-slim AS web-builder

ARG APP_VERSION=0.0.0-dev
ENV VITE_APP_VERSION=${APP_VERSION}

WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY catalog/ /src/catalog/
COPY web/ ./
RUN npm run build


FROM python:3.14-slim AS runtime

ARG APP_VERSION=0.0.0-dev

ENV EVF_ENV=production \
    EVF_VERSION=${APP_VERSION} \
    EVF_CATALOG_DIR=/app/catalog \
    EVF_GEO_DIR=/app/data/geo \
    EVF_WEB_DIR=/app/web/build \
    PORT=8080 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN groupadd --system evfinder && useradd --system --gid evfinder --create-home evfinder

WORKDIR /app

COPY api/pyproject.toml api/uv.lock ./api/
COPY api/evfinder ./api/evfinder

RUN --mount=from=ghcr.io/astral-sh/uv:0.13.13,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --project /app/api --frozen --no-dev --no-editable

COPY catalog ./catalog
COPY data/geo ./data/geo
COPY --from=web-builder /src/web/build ./web/build

USER evfinder

EXPOSE 8080

ENTRYPOINT [ \
  "/app/api/.venv/bin/uvicorn", \
  "evfinder.app:create_app", \
  "--factory", \
  "--host", "0.0.0.0", \
  "--port", "8080", \
  "--loop", "uvloop", \
  "--http", "httptools", \
  "--ws", "none", \
  "--timeout-keep-alive", "30" \
]
