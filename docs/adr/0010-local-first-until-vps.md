# ADR-0010 — Local-first operation in Docker until a VPS exists

- Status: Accepted
- Date: 2026-12-12

## Context

The VPS hasn't been bought yet. Until it is, the tool runs on the owner's own Windows PC and is used
at `http://127.0.0.1:8000`. To keep the PC tidy, it runs **in Docker (Docker Desktop)** there too, not
as a native install. The VPS deployment (Docker Compose behind Caddy, ADR-0001) stays the long-term
target.

## Decision

### Three ways the app runs, one codebase and one image

| | **Dev** (building the app) | **Local mode** (daily use now) | **Server mode** (after the VPS) |
|---|---|---|---|
| Host | Windows, native | Docker Desktop on the owner's PC | Docker on a low-spec Linux VPS |
| Start | `uv run python -m ldlp serve --reload` | `docker compose up -d` | `docker compose -f compose.yaml -f compose.server.yaml up -d` |
| Reachable at | `127.0.0.1:8000` | `127.0.0.1:8000` — port published on loopback only (`127.0.0.1:8000:8000`) | `https://<domain>` via the shared Caddy; no host port published |
| ffmpeg / Deno | winget installs on `PATH` | Baked into the image | Baked into the image |
| Data | `<repo>/data` (git-ignored) | Named volume `ldlp-data` | Named volume `ldlp-data` |
| Login | Off | Off (`LDLP_AUTH=off`) | Required (`LDLP_AUTH=required`, the default from Phase 8) |
| Worker processes | `spawn`; cancel uses `taskkill /PID <pid> /T /F` | Linux `forkserver` with yt-dlp preloaded; cancel signals the process group | Same as local mode |
| Restart after a yt-dlp update | Manual | Docker `restart: unless-stopped` | Same as local mode |

The image and code are identical in local and server mode; only compose settings differ. Docker
Desktop's "start when you sign in" plus `restart: unless-stopped` keeps the tool always available at
`127.0.0.1:8000`, so the bookmarklet always works.

### Phase order (renumbered; the approved plan's numbers changed)

- **Local track (now, in order):** 0 Foundation → 1 Probe → 2 Jobs → 3 UI → **4 Container & local
  deployment** → 5 Resilience & yt-dlp maintenance → 6 Advanced options → 7 Playlists & polish (`v1.0.0`).
- **VPS track (when the VPS is bought):** 8 Access control & hardening → 9 VPS deployment. It can be
  slotted in any time after Phase 4.

| Old number (approved plan) | New number |
|---|---|
| 0–3 | 0–3 (unchanged) |
| — (container part of old 5) | 4 Container & local deployment |
| 6 Resilience | 5 |
| 7 Advanced options | 6 |
| 8 Playlists & polish | 7 |
| 4 Access control | 8 (VPS track) |
| 5 Container & VPS deployment | 9 VPS deployment (VPS track) |

### Security in local mode

The container only publishes on `127.0.0.1`, so nothing on the home network can reach it. Other
websites open in the same browser can still send requests to `127.0.0.1`. So a **local safety
baseline** lands in Phase 3:

- `Host` header allow-list (`127.0.0.1`, `localhost`, plus `LDLP_ALLOWED_HOSTS`), which blocks DNS rebinding.
- `Origin` check on every state-changing request.
- API `POST`s require `Content-Type: application/json`, so other sites can't send them as "simple"
  requests without a CORS preflight, which the app never grants.

Inside a container the app must listen on `0.0.0.0`, so the bind address can't decide whether login
is needed. From Phase 8 on, **`LDLP_AUTH` decides**:
- It defaults to `required`, and the app refuses to start without a password hash and secret.
- The local compose file sets `LDLP_AUTH=off` explicitly, next to the loopback-only port mapping.

### yt-dlp updates

`ldlp/__main__.py` puts `<data>/pylib` at the front of `sys.path` before anything imports `yt_dlp`.
The in-app updater (Phase 5) installs there, and Docker's restart policy reloads the app, in local and
server mode alike.

### Release tags

- `v0.1.0`: local MVP via the dev server (after Phase 3).
- `v0.2.0`: runs in Docker locally (after Phase 4).
- `v1.0.0`: feature-complete locally (after Phase 7).
- The VPS track's merge gets the next minor version at that time.

## Consequences

- The tool runs tidily in Docker on the PC from Phase 4 on, without waiting for hosting.
- The container (and its POSIX worker/cancel behaviour) is built and tested early. The memory budgets
  (NFR-P1/P2/P6) are measured in Phase 4 under the same `cpus: 1, mem_limit: 512m` limits the VPS
  will use.
- Native Windows remains the development and test environment, so `spawn` and the `taskkill` cancel
  path must also work. They are not the daily path, though.
- Docker Desktop's WSL2 VM uses memory on the PC; that is the accepted price of a tidy setup.
