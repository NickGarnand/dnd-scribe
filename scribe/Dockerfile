# Scribe: transcription, Claude recaps, Google Drive and the web UI.
FROM python:3.12-slim

# libsndfile ships inside the soundfile wheel, so no system audio packages are needed.
ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    # Model downloads (Parakeet/Whisper) are cached in the data volume so they
    # survive container rebuilds.
    HF_HOME=/app/data/models/huggingface

# uv installs the locked dependencies exactly (uv.lock), quickly and reproducibly.
RUN pip install --no-cache-dir "uv>=0.11,<0.12"

WORKDIR /app/scribe
# Install dependencies first so code edits don't bust the dependency layer.
COPY scribe/pyproject.toml scribe/uv.lock scribe/README.md ./
ARG SCRIBE_EXTRAS=""
RUN uv sync --locked --no-dev --no-install-project ${SCRIBE_EXTRAS}

COPY scribe/src ./src
RUN uv sync --locked --no-dev ${SCRIBE_EXTRAS}

# Run as a non-root user.
RUN useradd --create-home --uid 1000 scribe && mkdir -p /app/data && chown -R scribe /app
USER scribe

ENV PATH="/app/scribe/.venv/bin:$PATH" \
    DATA_DIR=/app/data \
    CAMPAIGNS_DIR=/app/config/campaigns \
    WEB_HOST=0.0.0.0

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')" || exit 1
CMD ["scribe", "serve"]
