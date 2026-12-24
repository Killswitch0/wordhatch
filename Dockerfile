FROM ghcr.io/astral-sh/uv:0.9.11 AS uv

FROM python:3.13.18-slim-bookworm AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.13.18-slim-bookworm AS base
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
RUN mkdir -p /data && chown 10001:10001 /data
COPY src/ ./src/
COPY migrations/ ./migrations/
USER 10001:10001

FROM dependencies AS test-dependencies
RUN uv sync --locked --no-install-project

FROM base AS test
COPY --from=test-dependencies /opt/venv /opt/venv
COPY tests/ ./tests/
COPY pyproject.toml ./
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider", "--basetemp=/tmp/vocab-tests"]

FROM base AS runtime-espeak
COPY --from=dependencies /opt/venv /opt/venv
USER root
ARG ESPEAK_VERSION=1.51+dfsg-10+deb12u2
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        "espeak-ng=${ESPEAK_VERSION}" "libespeak-ng1=${ESPEAK_VERSION}" "espeak-ng-data=${ESPEAK_VERSION}" \
    && rm -rf /var/lib/apt/lists/*
ENV VOCAB_ESPEAK_REVISION=${ESPEAK_VERSION}
USER 10001:10001
CMD ["python", "-m", "vocab.web"]

FROM dependencies AS piper-dependencies
RUN uv sync --locked --no-dev --group piper --no-install-project

FROM base AS runtime-piper
COPY --from=piper-dependencies /opt/venv /opt/venv
CMD ["python", "-m", "vocab.web"]

FROM dependencies AS kokoro-dependencies
RUN uv sync --locked --no-dev --group kokoro --no-install-project

FROM base AS runtime-kokoro
COPY --from=kokoro-dependencies /opt/venv /opt/venv
CMD ["python", "-m", "vocab.web"]

FROM base AS runtime
COPY --from=dependencies /opt/venv /opt/venv
CMD ["python", "-m", "vocab.web"]
