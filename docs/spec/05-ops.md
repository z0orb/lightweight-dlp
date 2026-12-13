# 05 — Operations

Status: **Draft**. Local Docker mode is complete (Phase 4), yt-dlp maintenance too (Phase 5); the
server runbook follows in Phase 9 (VPS track).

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
- **Updating yt-dlp:** ⚙ Settings → yt-dlp updates → pick Stable or Nightly → **Update yt-dlp**;
  no rebuild needed. See *yt-dlp maintenance* below.
- **Updating ffmpeg/Deno:** bump the pinned versions in the Dockerfile and rebuild.
- **Stopping:** `docker compose -f deploy/compose.yaml down` (keeps the volume), or the Stop button.
  `docker stop` finishes within a few seconds even with a download page open (graceful shutdown is
  bounded at 3 s).
- **Starting over:** `docker compose -f deploy/compose.yaml down -v` also deletes the volume (cache,
  settings, cookies, `pylib`).

## yt-dlp maintenance (Phase 5)

YouTube changes often; yt-dlp follows within days (stable) or hours (nightly).

- **Update:** Settings → yt-dlp updates. The page shows "Update available" (and a dot on
  ⚙ Settings) when PyPI has a newer version for the chosen channel; the server asks PyPI at most
  once a day, and only while the page is open. **Update yt-dlp** installs into
  `/data/pylib.next` (live pip log; ~30 s in the container), then the app waits until no download
  is running, exits with code 3, and `restart: unless-stopped` starts it again, now switching to the
  new version. The dialog reconnects by itself and shows the version in use.
- **Back to the image's version:** **Reset to bundled version** (shown while an update is in use);
  the next start deletes `/data/pylib`. Rebuilding the image doesn't remove an update: the volume
  keeps it until Reset (or `down -v`).
- Everything the updater installs lives in the volume; the image never changes.
- Native Windows dev (`LDLP_AUTO_RESTART` unset): the update is installed, then the server has to
  be restarted by hand.
- **Cookies:** Settings → Cookies → Upload cookies.txt (Netscape format; use a throwaway Google
  account). Needed for age-restricted videos and sometimes bot checks. Delete it there too.
- **Proxy:** Settings → Proxy, `http://`, `https://` or `socks5://` (`socks5h://` resolves names
  through the proxy), then **Test**. `LDLP_PROXY` in the environment overrides it and locks the field.

### PO-token provider (optional, compose profile `pot`, ADR-0011)

Mainly for a server whose address YouTube blocks; at home it's rarely needed and costs ~85 MB.
Create `deploy/.env` (git-ignored; `deploy/.env.example` has the lines) with:

```
COMPOSE_PROFILES=pot
LDLP_POT_PROVIDER_URL=http://pot-provider:4416
```

then `docker compose -f deploy/compose.yaml up -d`. Settings → PO-token provider then shows the
address and the plugin version. To turn it off: remove the two lines,
`docker compose -f deploy/compose.yaml --profile pot rm -sf pot-provider`, and `up -d` again.

### Option catalog (Phase 6)

`python -m ldlp dump-options [-o FILE] [--pretty]` prints the catalog the "All yt-dlp options"
dialog shows (every option of the yt-dlp in use, with the deny-list's reasons), e.g. to see what a
yt-dlp update added. In the container (Git Bash needs `MSYS_NO_PATHCONV=1` for the path):

```
docker exec lightweight-dlp-ldlp-1 python -m ldlp dump-options -o /data/cache/catalog.json
```

The server itself builds it in memory on the first request (~8 ms); a yt-dlp update restarts the
process, so it can't go stale.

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
`cap_drop: [ALL]`, `no-new-privileges`. Healthcheck: `GET /healthz` every 30 s, sent over a bare
socket by `python -I -S` (8 MB; urllib needed 14 MB, and the check counts inside the memory limit,
Phase 7).
Local mode uses the same limits as the VPS, so the performance budgets are meaningful before the VPS
exists.

## Image (`deploy/Dockerfile`, Phase 4)

| Stage | Contents |
|---|---|
| `ffmpeg` | Static `ffmpeg` + `ffprobe` from a pinned yt-dlp FFmpeg-Builds release (a month-end build, which the project keeps; daily builds are pruned), SHA-256 checked; linux64 (amd64) only |
| `build` | `uv sync --frozen --no-dev --no-editable --compile-bytecode` into `/app/.venv` (dependencies first, so code edits rebuild in seconds) |
| `runtime` | `python:3.14.11-slim-trixie`, Deno from `denoland/deno:bin-2.9.9`, the two ffmpeg binaries, the venv |

Environment: `LDLP_DATA_DIR=/data`, `LDLP_HOST=0.0.0.0`, `HOME=/data`, `DENO_DIR=/data/cache/deno`,
`PYTHONSAFEPATH=1`, `PYTHONDONTWRITEBYTECODE=1`. The compose file adds `LDLP_AUTO_RESTART=true` and
`LDLP_POT_PROVIDER_URL` (empty unless `deploy/.env` sets it). A `plugins` stage unpacks the
PO-token plugin wheel (SHA-256 pinned) to `/app/yt-dlp-plugins` (ADR-0011). **Updating Deno, ffmpeg or Python:** change the pinned
tag (and for ffmpeg the release, build name and checksum from the release's `checksums.sha256`), then
rebuild.

## Caddy notes (server mode)

- `encode` restricted to HTML/CSS/JS/JSON content types, so `text/event-stream` (progress) is never
  buffered or compressed.
- `reverse_proxy ldlp:8000` (Caddy flushes event streams immediately).
- HSTS header set here.

## Server command (in the image)

`python -m ldlp serve --loop uvloop --http httptools --no-access-log`. The image runs the app's own
entry point rather than bare `uvicorn`: it switches to a staged yt-dlp update, puts `<data>/pylib`
first on `sys.path` before yt-dlp is imported, configures the `ldlp.*` loggers and bounds the
graceful shutdown; it always runs one uvicorn worker. After an in-app update it stops uvicorn
through `should_exit` (not a signal: uvicorn re-raises a caught SIGTERM, which would end the
process with 143) and exits with code 3. Server mode adds proxy-header handling for the edge network (Phase 9).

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
- Playlists (Phase 7): `--playlist URL --items 12-16` lists the playlist and downloads the items
  the way the page's folder delivery does, sampling the working set and `du -sb /data/jobs` every
  100 ms. Lighthouse: `npx lighthouse@13 http://127.0.0.1:8000/` with a Chromium (`CHROME_PATH`),
  mobile and `--preset=desktop`, also with `?url=` of a video and of a playlist (the ready views).
- Deno's own peak: YouTube's challenge solver is the largest process while a probe or a playlist
  item extracts; with the cached preprocessed player (ADR-0012) it is ~127 MB, the first solve for
  a new player version ~370 MB.
