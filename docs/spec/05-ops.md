# 05 — Operations

Status: **Draft**. Local Docker mode is complete (Phase 4); yt-dlp maintenance in Phase 5, and the
server runbook in Phase 9 (VPS track).

## Development (native Windows)

One-time setup (done in Phase 0): uv, Python 3.14 (managed by uv, installed outside AppData — see
`docs/progress.md`), plus ffmpeg and Deno via winget:

```powershell
winget install DenoLand.Deno
winget install Gyan.FFmpeg
```

Run with `uv run python -m ldlp serve --reload` (or `scripts/dev.ps1`) on `127.0.0.1:8000`, with data
in `<repo>/data`. Used for building and testing, not for daily use.

## Local mode — daily use in Docker Desktop (current, ADR-0010, Phase 4)

From the repository root:

```powershell
docker compose -f deploy/compose.yaml up -d --build
```

The first build downloads ~270 MB (Python, Deno, ffmpeg images and the ffmpeg build); later builds
reuse the layers. The compose project is `lightweight-dlp`, the container `lightweight-dlp-ldlp-1`,
the image `lightweight-dlp:local`. Docker Desktop's *Containers* page has Start/Stop buttons for it.

- The tool is at `http://127.0.0.1:8000`. Use one of `127.0.0.1` / `localhost` consistently: they
  are different origins to the browser (preferences, bookmarklet). The port is published on loopback only
  (`127.0.0.1:8000:8000`), and `LDLP_AUTH=off`.
- `restart: unless-stopped`, plus Docker Desktop's "Start Docker Desktop when you sign in"
  (Settings → General), keeps it always available, so the bookmarklet
  (`http://127.0.0.1:8000/?url=…`) always works. The container comes back by itself when the app
  process dies; a container stopped by hand (Stop button, `docker stop`, `docker kill`) stays
  stopped until it is started again.
- Status: `docker compose -f deploy/compose.yaml ps` shows `healthy`; logs:
  `docker compose -f deploy/compose.yaml logs -f`.
- Data lives in the named volume `ldlp-data` (job folders, yt-dlp cache, settings, cookies, `pylib`).
  Downloads themselves go wherever the browser saves them; the container never writes into the
  owner's folders.
- **Updating the app:** `git pull`, then the same `docker compose … up -d --build`.
- **Updating yt-dlp:** Settings → Update yt-dlp (Phase 5); no rebuild needed.
- **Updating ffmpeg/Deno:** bump the pinned versions in the Dockerfile and rebuild.
- **Stopping:** `docker compose -f deploy/compose.yaml down` (keeps the volume), or the Stop button.
  `docker stop` finishes within a few seconds even with a download page open (graceful shutdown is
  bounded at 3 s).
- **Starting over:** `docker compose -f deploy/compose.yaml down -v` also deletes the volume (cache,
  settings, cookies, `pylib`).

## Server mode — deployment topology (Phase 9, VPS track)

```
Internet ──443──▶ edge Caddy (shared by all the user's tools, automatic HTTPS)
                     │  external Docker network "edge"
                     ├──▶ ldlp:8000          (this app, no host port published)
                     ├──▶ pot-provider:4416  (optional, compose profile "pot", Phase 5)
                     └──▶ other tools …
```

- `deploy/compose.yaml` — the app service, shared by both modes (Phase 4).
- `deploy/compose.server.yaml` — server overrides: no published port, `edge` network,
  `LDLP_AUTH=required`, `LDLP_ALLOWED_HOSTS=<domain>` (Phase 9).
- `deploy/edge/compose.yaml` + `Caddyfile.example` — the shared reverse proxy, deployed once per VPS.

## Container limits (both modes, Phase 4)

`mem_limit: 512m`, `cpus: 1.0`, `read_only: true`, `tmpfs: /tmp` (64 MB; it counts as memory),
`restart: unless-stopped`, `init: true` (reaps orphaned ffmpeg/Deno children), non-root user 10001,
`cap_drop: [ALL]`, `no-new-privileges`. Healthcheck: `GET /healthz` with Python's urllib every 30 s.
Local mode uses the same limits as the VPS, so the performance budgets are meaningful before the VPS
exists.

## Image (`deploy/Dockerfile`, Phase 4)

| Stage | Contents |
|---|---|
| `ffmpeg` | Static `ffmpeg` + `ffprobe` from a pinned yt-dlp FFmpeg-Builds release (a month-end build, which the project keeps; daily builds are pruned), SHA-256 checked; linux64 (amd64) only |
| `build` | `uv sync --frozen --no-dev --no-editable --compile-bytecode` into `/app/.venv` (dependencies first, so code edits rebuild in seconds) |
| `runtime` | `python:3.14.11-slim-trixie`, Deno from `denoland/deno:bin-2.9.9`, the two ffmpeg binaries, the venv |

Environment: `LDLP_DATA_DIR=/data`, `LDLP_HOST=0.0.0.0`, `HOME=/data`, `DENO_DIR=/data/cache/deno`,
`PYTHONSAFEPATH=1`, `PYTHONDONTWRITEBYTECODE=1`. **Updating Deno, ffmpeg or Python:** change the pinned
tag (and for ffmpeg the release, build name and checksum from the release's `checksums.sha256`), then
rebuild.

## Caddy notes (server mode)

- `encode` restricted to HTML/CSS/JS/JSON content types, so `text/event-stream` (progress) is never
  buffered or compressed.
- `reverse_proxy ldlp:8000` (Caddy flushes event streams immediately).
- HSTS header set here.

## Server command (in the image)

`python -m ldlp serve --loop uvloop --http httptools --no-access-log`. The image runs the app's own
entry point rather than bare `uvicorn`: it puts `<data>/pylib` first on `sys.path` before yt-dlp is
imported, configures the `ldlp.*` loggers and bounds the graceful shutdown; it always runs one
uvicorn worker. Server mode adds proxy-header handling for the edge network (Phase 9).

## Server runbook (to be completed in Phase 9)

1. DNS: `A`/`AAAA` record for the tool's hostname → VPS.
2. Install Docker Engine + Compose plugin; create the `edge` network.
3. On a 1 GB VPS, add a 1–2 GB swap file to absorb ffmpeg/Deno peaks.
4. Create `deploy/.env` from `.env.example`; generate the password hash with
   `docker compose run --rm ldlp python -m ldlp hash-password` and a random `LDLP_SECRET_KEY`.
5. `docker compose -f deploy/compose.yaml -f deploy/compose.server.yaml up -d`; check that
   `docker compose ps` shows `healthy`.
6. Updating the app: `git pull`, rebuild, `up -d`.
7. Updating yt-dlp: Settings → Update yt-dlp (Phase 5), no rebuild needed.

## Performance measurement (Phase 4, re-checked in Phases 7 and 9)

`uv run python scripts/measure_container.py` does all of it against the running service and prints
JSON; results and their interpretation go into `docs/perf.md`.

- Memory is the cgroup's **working set**, `anon + kernel + shmem` from `/sys/fs/cgroup/memory.stat`
  (see `00-product.md`). `docker stats --no-stream` and `memory.peak` are recorded next to it; both
  include page cache.
- Idle: 5 s after one probe, in a freshly restarted container.
- Job peak: working set sampled every 100 ms inside the container during one job; `memory.peak` is
  reset by restarting the container.
- Probe latency (cold/cached), job start and end times; Lighthouse scores (Phase 7).
