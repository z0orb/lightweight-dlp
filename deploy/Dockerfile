# syntax=docker/dockerfile:1.10
#
# lightweight-dlp image: one image for local mode (Docker Desktop) and server mode (VPS).
# Build from the repository root:  docker compose -f deploy/compose.yaml build
#
# Pinned tools (bump and rebuild to update; yt-dlp itself updates in-app from Phase 5):
#   Python  3.14.11 (Debian trixie slim)
#   uv      0.13.13 (build stage only)
#   Deno    2.9.9   (yt-dlp-ejs runtime for YouTube's JavaScript challenges)
#   ffmpeg  yt-dlp/FFmpeg-Builds month-end build, static, linux64 (amd64 only)

ARG PYTHON_IMAGE=python:3.14.11-slim-trixie

FROM ghcr.io/astral-sh/uv:0.13.13 AS uv
FROM denoland/deno:bin-2.9.9 AS deno

# --- ffmpeg + ffprobe: static builds made for yt-dlp, checked against the release checksum -------
FROM ${PYTHON_IMAGE} AS ffmpeg
ARG FFMPEG_RELEASE=autobuild-2026-11-29-21-54
ARG FFMPEG_BUILD=ffmpeg-N-129398-gbfce5ca571-linux64-gpl
ADD --checksum=sha256:8240b858d18ef9a725072d457fe9042e1aa7a9d87256759fb5f845c14b9d5acb \
    https://github.com/yt-dlp/FFmpeg-Builds/releases/download/${FFMPEG_RELEASE}/${FFMPEG_BUILD}.tar.xz \
    /tmp/ffmpeg.tar.xz
# Python's tarfile reads .xz without extra packages; only the two binaries are kept (no ffplay).
RUN python -c "import sys, tarfile; \
t = tarfile.open('/tmp/ffmpeg.tar.xz'); \
[t.extract(f'$FFMPEG_BUILD/bin/' + n, '/tmp/x', filter='data') for n in ('ffmpeg', 'ffprobe')]" \
 && mkdir /out && mv /tmp/x/${FFMPEG_BUILD}/bin/ffmpeg /tmp/x/${FFMPEG_BUILD}/bin/ffprobe /out/ \
 && chmod 0755 /out/ffmpeg /out/ffprobe

# --- Python environment: dependencies first (cached), then the app as a regular package ------
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --compile-bytecode

# --- runtime ------------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system --gid 10001 ldlp \
 && useradd --system --uid 10001 --gid ldlp --no-create-home --home-dir /data \
        --shell /usr/sbin/nologin ldlp \
 && install -d -o 10001 -g 10001 -m 0750 /data
COPY --from=deno /deno /usr/local/bin/deno
COPY --from=ffmpeg /out/ /usr/local/bin/
COPY --from=build /app/.venv /app/.venv

# HOME and DENO_DIR point into the volume: the root filesystem is read-only and /tmp is a small
# tmpfs that counts against the container's memory. PYTHONSAFEPATH keeps the working directory off
# sys.path, so nothing in the writable volume can shadow a module; <data>/pylib is added on purpose.
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONSAFEPATH=1 \
    HOME=/data \
    DENO_DIR=/data/cache/deno \
    DENO_NO_UPDATE_CHECK=1 \
    LDLP_DATA_DIR=/data \
    LDLP_HOST=0.0.0.0 \
    LDLP_PORT=8000

USER 10001:10001
WORKDIR /app
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]

# `python -m ldlp serve` (not bare uvicorn): it puts <data>/pylib first on sys.path, configures the
# app's loggers and bounds the graceful shutdown. One uvicorn worker; jobs run in child processes.
CMD ["python", "-m", "ldlp", "serve", "--loop", "uvloop", "--http", "httptools", "--no-access-log"]
