# 05 — Operations

Status: **Draft**. Local Docker mode is completed in Phase 4, yt-dlp maintenance in Phase 5, and the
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

```powershell
docker compose -f deploy/compose.yaml up -d --build
```

- The tool is at `http://127.0.0.1:8000`. The port is published on loopback only
  (`127.0.0.1:8000:8000`), and `LDLP_AUTH=off`.
- `restart: unless-stopped`, plus Docker Desktop's "Start Docker Desktop when you sign in", keeps it
  always available, so the bookmarklet (`http://127.0.0.1:8000/?url=…`) always works.
- Data lives in the named volume `ldlp-data` (job folders, yt-dlp cache, settings, cookies, `pylib`).
  Downloads themselves go wherever the browser saves them; the container never writes into the
  owner's folders.
- **Updating the app:** `git pull`, then the same `docker compose … up -d --build`.
- **Updating yt-dlp:** Settings → Update yt-dlp (Phase 5); no rebuild needed.
- **Updating ffmpeg/Deno:** bump the pinned versions in the Dockerfile and rebuild.
- **Stopping:** `docker compose -f deploy/compose.yaml down` (keeps the volume).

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

`mem_limit: 512m`, `cpus: 1.0`, `read_only: true`, `tmpfs: /tmp`, `restart: unless-stopped`,
non-root user 10001, `cap_drop: [ALL]`, `no-new-privileges`. Healthcheck: `GET /healthz`. Local mode
uses the same limits as the VPS, so the performance budgets are meaningful before the VPS exists.

## Caddy notes (server mode)

- `encode` restricted to HTML/CSS/JS/JSON content types, so `text/event-stream` (progress) is never
  buffered or compressed.
- `reverse_proxy ldlp:8000` (Caddy flushes event streams immediately).
- HSTS header set here.

## uvicorn flags (in the image)

`--workers 1 --loop uvloop --http httptools --no-access-log`, plus in server mode
`--proxy-headers --forwarded-allow-ips=<edge network>`.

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

- Idle memory: `docker stats --no-stream` after one probe.
- Job peak: `docker exec <container> cat /sys/fs/cgroup/memory.peak` (reset by restarting the container).
- Probe latency (cold/warm) and Lighthouse scores recorded in `docs/perf.md`.
