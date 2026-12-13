# syntax=docker/dockerfile:1.10
#
# lightweight-dlp image: one image for local mode (Docker Desktop) and server mode (VPS).
# Build from the repository root:  docker compose -f deploy/compose.yaml build
#
# Pinned tools (bump and rebuild to update; yt-dlp itself updates in-app from Phase 5):
#   Python  3.14.11 (Debian trixie slim; its own pip runs the in-app yt-dlp updater)
#   uv      0.13.13 (build stage only)
#   Deno    2.9.9   (yt-dlp-ejs runtime for YouTube's JavaScript challenges)
#   ffmpeg  yt-dlp/FFmpeg-Builds month-end build, static, linux64 (amd64 only)
#   bgutil-ytdlp-pot-provider 2.0.2 (yt-dlp plugin; used only with LDLP_POT_PROVIDER_URL, ADR-0011)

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

# --- PO-token provider plugin: the wheel unpacked into a folder of its own, outside the venv ----
# `python -m ldlp` puts the folder on sys.path only when LDLP_POT_PROVIDER_URL is set (ADR-0011).
FROM ${PYTHON_IMAGE} AS plugins
ARG POT_PLUGIN_WHEEL=https://files.pythonhosted.org/packages/fa/ac/9da2e48eb58bbeb2c56739eed37c0e4c17b3c20c4c53a49c5a62c47a1148/bgutil_ytdlp_pot_provider-2.0.2-py3-none-any.whl
ADD --checksum=sha256:4f488008d25a715837df79472aad06ea052d20e14ad3a02609bbb0fbd746b8be \
    ${POT_PLUGIN_WHEEL} /tmp/plugin.whl
RUN python -c "import zipfile; zipfile.ZipFile('/tmp/plugin.whl').extractall('/out')" \
 && python -m compileall -q /out \
 && chmod -R a+rX,go-w /out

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
COPY --from=plugins /out/ /app/yt-dlp-plugins/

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

# A bare socket instead of urllib: the check runs inside the container's memory limit every 30 s
# (8 MB instead of 14 MB; it can coincide with a job's peak).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-I", "-S", "-c", "import socket; s = socket.create_connection(('127.0.0.1', 8000), 4); s.sendall(b'GET /healthz HTTP/1.0\\r\\nHost: 127.0.0.1\\r\\n\\r\\n'); assert s.recv(16).startswith(b'HTTP/1.1 200')"]

# `python -m ldlp serve` (not bare uvicorn): it switches to a staged yt-dlp update, puts
# <data>/pylib first on sys.path, configures the app's loggers and bounds the graceful shutdown.
# One uvicorn worker; jobs run in child processes. It exits with 3 after an in-app update, and the
# restart policy (compose) starts it again with the new yt-dlp.
CMD ["python", "-m", "ldlp", "serve", "--loop", "uvloop", "--http", "httptools", "--no-access-log"]
