# 05 — Operations

Status: **Draft** — the runbook is completed in Phase 5; yt-dlp maintenance in Phase 6.

## Deployment topology

```
Internet ──443──▶ edge Caddy (shared by all the user's tools, automatic HTTPS)
                     │  external Docker network "edge"
                     ├──▶ ldlp:8000          (this app)
                     ├──▶ pot-provider:4416  (optional, compose profile "pot", Phase 6)
                     └──▶ other tools …
```

- `deploy/compose.yaml` — the app service (+ optional `pot` profile).
- `deploy/edge/compose.yaml` + `Caddyfile.example` — the shared reverse proxy, deployed once per VPS.
- Volume `ldlp-data` mounted at `/data`.

## Container limits

`mem_limit: 512m`, `cpus: 1.0`, `read_only: true`, `tmpfs: /tmp`, `restart: unless-stopped`,
non-root user 10001, `cap_drop: [ALL]`, `no-new-privileges`. Healthcheck: `GET /healthz`.

## Caddy notes

- `encode` restricted to HTML/CSS/JS/JSON content types, so `text/event-stream` (progress) is never
  buffered or compressed.
- `reverse_proxy ldlp:8000` (Caddy flushes event streams immediately).
- HSTS header set here.

## uvicorn flags

`--workers 1 --loop uvloop --http httptools --no-access-log --proxy-headers --forwarded-allow-ips=<edge network>`

## Runbook (to be completed in Phase 5)

1. DNS: `A`/`AAAA` record for the tool's hostname → VPS.
2. Install Docker Engine + Compose plugin; create the `edge` network.
3. On a 1 GB VPS, add a 1–2 GB swap file to absorb ffmpeg/Deno peaks.
4. Create `deploy/.env` from `.env.example`; generate the password hash with
   `docker compose run --rm ldlp python -m ldlp hash-password` and a random `LDLP_SECRET_KEY`.
5. `docker compose up -d`; check `docker compose ps` shows `healthy`.
6. Updating the app: `git pull && docker compose build && docker compose up -d`.
7. Updating yt-dlp: Settings → Update yt-dlp (Phase 6), no rebuild needed.

## Performance measurement (Phase 5, Phase 8)

- Idle memory: `docker stats --no-stream` after one probe.
- Job peak: `docker exec ldlp cat /sys/fs/cgroup/memory.peak` (reset by restarting the container).
- Probe latency (cold/warm) and Lighthouse scores recorded in `docs/perf.md`.
