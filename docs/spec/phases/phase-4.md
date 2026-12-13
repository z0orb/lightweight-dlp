# Phase 4 — Container & local deployment (tag `v0.2.0`)

**Goal:** the tool runs tidily in Docker Desktop on the owner's PC, always available at
`http://127.0.0.1:8000`. The image is the same one the VPS will run, and the performance budgets are
measured under VPS-like limits.

**Depends on:** Phase 3. **Branch:** `phase/4-container`.
**Read first:** ADR-0010, `05-ops.md` (Local mode, container limits), `04-security.md` (Local mode,
container section), `00-product.md` (NFR-P1, NFR-P2, NFR-P4, NFR-P6), ADR-0002.

## Scope

In:
- `deploy/Dockerfile` (multi-stage):
  - build stage: uv image, `uv sync --frozen --no-dev --compile-bytecode` into `/app/.venv`;
  - runtime: `python:3.14-slim` + static ffmpeg/ffprobe (yt-dlp FFmpeg-Builds, pinned release) +
    `COPY --from=denoland/deno:bin-<pinned> /deno /usr/local/bin/deno` + the venv + `src`;
  - non-root user 10001; `LDLP_DATA_DIR=/data`, `LDLP_HOST=0.0.0.0`; `HEALTHCHECK` with Python's urllib;
  - `CMD` runs uvicorn with the flags in `05-ops.md`.
- `deploy/compose.yaml` — service `ldlp`:
  - `ports: ["127.0.0.1:8000:8000"]` (loopback only);
  - `LDLP_AUTH=off` (takes effect from Phase 8; set now so local mode stays login-free);
  - volume `ldlp-data:/data`;
  - limits and hardening: `mem_limit: 512m`, `cpus: 1.0`, `read_only: true`, `tmpfs: /tmp`,
    `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`;
  - `restart: unless-stopped`.
- `.dockerignore` (keep the build context small: no `.venv`, `.git`, `data`, `docs`, `tests`).
- `ldlp/__main__.py` puts `<data>/pylib` first on `sys.path` before anything imports `yt_dlp`
  (prepares Phase 5's in-app updater; harmless when the folder doesn't exist).
- Worker behaviour on Linux verified inside the container: `forkserver` with yt-dlp preloaded;
  cancel signals the process group.
- `docs/perf.md` with the measurements; complete the Local mode section of `05-ops.md` and the
  README's "Running locally" section.

Out: Caddy, HTTPS, server compose overrides, login (VPS track: Phases 8–9); in-app yt-dlp update (P5).

## Acceptance criteria

- [ ] `docker compose -f deploy/compose.yaml up -d --build` brings the container up `healthy`;
      `http://127.0.0.1:8000` serves the tool. The port isn't reachable from another device on the LAN
      (check `docker port` shows `127.0.0.1:8000`).
- [ ] The full primary flow works in Thorium against the container, including the immediate save
      dialog (`http://127.0.0.1` is a secure context) and live progress.
- [ ] Cancel inside the container stops the worker and ffmpeg within 3 s (no leftover processes in
      `docker top`).
- [ ] The container runs as uid 10001 with a read-only root filesystem; the job and cache folders work
      on the volume.
- [ ] The container restarts automatically when the app process dies (restart policy) and after a
      reboot (with Docker Desktop set to start on sign-in). *Changed in Phase 4:* `docker kill` counts
      as a manual stop, which `unless-stopped` deliberately honours, so the check kills the server
      process inside the container instead (as a crash, an OOM kill or Phase 5's post-update exit would).
- [ ] Measured and recorded in `docs/perf.md` under `cpus: 1, mem_limit: 512m`:
  - idle memory after one probe **≤ 80 MB**;
  - peak during one audio job **≤ 300 MB** (cgroup working set; `memory.peak` recorded too, see
    `00-product.md`);
  - cold and warm probe latency;
  - image size.

  If a budget is missed, record it and either apply the mitigation in ADR-0002 (move probes into
  workers) or open a spec change.
- [ ] Lint, format and tests pass. Merged to `main` and tagged `v0.2.0`.

## Commits (suggested)

`build(deploy): add multi-stage dockerfile` · `build(deploy): add local compose service with resource limits` ·
`feat(core): load updated yt-dlp from the data folder first` · `perf: record container memory and latency measurements` ·
`docs: describe running the tool in docker locally`
