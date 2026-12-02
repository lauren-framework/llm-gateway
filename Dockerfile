# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# uv for fast dependency installation
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN uv venv /app/.venv && \
    VIRTUAL_ENV=/app/.venv uv pip install --no-cache -e .

COPY litellm.yaml ./litellm.yaml

ENV PATH="/app/.venv/bin:$PATH" \
    GATEWAY_CONFIG=/app/litellm.yaml \
    GATEWAY_HOST=0.0.0.0 \
    GATEWAY_PORT=4000

EXPOSE 4000

# Unprivileged user
RUN useradd --create-home gateway && chown -R gateway:gateway /app
USER gateway

HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4000/health/liveliness')" || exit 1

CMD ["llm-gateway"]
