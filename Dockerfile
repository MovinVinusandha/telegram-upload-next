FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM python:3.11-slim

COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 telegram \
    && install -d -o telegram -g telegram /config /files

ENV TELEGRAM_UPLOAD_CONFIG_DIRECTORY=/config \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY telegram_upload/ telegram_upload/
RUN uv sync --locked --no-dev --no-editable --no-cache

USER telegram
VOLUME ["/config", "/files"]
WORKDIR /files
ENTRYPOINT ["/app/.venv/bin/python", "-m", "telegram_upload.management"]
