# Phase 5 — Container & VPS deployment (tag `v0.2.0`)

**Goal:** one command deploys the app behind a shared Caddy on a small VPS, and the performance
budgets are measured under realistic limits.

**Depends on:** Phase 4. **Branch:** `phase/5-deploy`.
**Read first:** `05-ops.md`, `04-security.md` (container section), `00-product.md` (NFR-P1, P2, P4, P6), ADR-0001.

## Scope

In:
- `deploy/Dockerfile` (multi-stage):
  - build stage: uv image, `uv sync --frozen --no-dev --compile-bytecode` into `/app/.venv`;
  - runtime: `python:3.14-slim` + static ffmpeg/ffprobe (yt-dlp FFmpeg-Builds, pinned release) +
    `COPY --from=denoland/deno:bin-<pinned> /deno /usr/local/bin/deno` + the venv + `src`;
  - non-root user 10001; `PYTHONPATH=/data/pylib` prepared for Phase 6; `HEALTHCHECK` with Python's urllib;
  - `CMD` runs uvicorn with the flags in `05-ops.md`.
- `deploy/compose.yaml` — service `ldlp`: `env_file`, volume `ldlp-data:/data`, `mem_limit: 512m`,
  `cpus: 1.0`, `read_only: true`, `tmpfs: /tmp`, `cap_drop: [ALL]`, `no-new-privileges`,
  `restart: unless-stopped`, external network `edge`, no published ports.
- `deploy/edge/compose.yaml` + `deploy/edge/Caddyfile.example` — the shared Caddy: automatic HTTPS,
  HSTS, `encode` limited to HTML/CSS/JS/JSON, `reverse_proxy ldlp:8000`; a local variant using
  `tls internal` for `https://localhost` testing.
- `deploy/.env.example`; `.dockerignore`.
- Complete the runbook in `docs/spec/05-ops.md`; create `docs/perf.md` with the measurements.

Out: in-app yt-dlp update, cookies, proxy, PO-token provider (P6).

## Acceptance criteria

- [ ] `docker compose up -d` (Docker Desktop locally) brings the app up `healthy` behind the edge
      Caddy at `https://localhost`; the full primary flow works, including the immediate save dialog
      (File System Access needs the HTTPS origin).
- [ ] Progress events arrive live through Caddy (not buffered); static assets are compressed;
      `text/event-stream` is not.
- [ ] Container runs as uid 10001 with a read-only root filesystem.
- [ ] Measured and recorded in `docs/perf.md`: idle memory after one probe **≤ 80 MB**; peak during
      one audio job (cgroup `memory.peak`) **≤ 300 MB**; cold/warm probe latency; image size.
      If a budget is missed: record it, apply the mitigation in `01-architecture.md`/ADR-0002
      (e.g. move probes into workers), or open a spec change.
- [ ] The runbook lets a first VPS deployment be done in under 30 minutes.
- [ ] Merged to `main` and tagged `v0.2.0`.

## Commits (suggested)

`build(deploy): add multi-stage dockerfile` · `build(deploy): add compose service with resource limits` ·
`build(deploy): add shared caddy edge configuration` · `docs(spec): complete operations runbook` ·
`perf: record container memory and latency measurements`
