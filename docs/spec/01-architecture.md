# 01 — Architecture

Status: **Accepted** (2026-12-12). Decisions are recorded in `docs/adr/`.

## Overview

```
Browser (vanilla JS) ──HTTPS──▶ Caddy (shared edge: TLS, compression) ──HTTP──▶ uvicorn (1 process)
                                                                                  └─ Starlette app "ldlp"
   ┌──────────────────────────────────────────────────────────────────────────────┤
   │ auth middleware · security headers · origin check                             │
   │ ProbeService ── thread pool(2) ── YoutubeDL.extract_info ── deno (JS challenges)│
   │   └─ LRU+TTL cache (32 items / 15 min) · in-flight dedupe (singleflight)       │
   │ JobManager (asyncio) ── semaphore(MAX_CONCURRENT_JOBS=1) ── queue positions    │
   │   └─ worker process (forkserver, yt_dlp preloaded, own process group)          │
   │        YoutubeDL.download_with_info_file → ffmpeg (convert / merge / embed)    │
   │        progress + postprocessor hooks + logger ──Pipe──▶ reader thread ──▶ events
   │ SSE broadcaster (event ring buffer per job, Last-Event-ID resume)              │
   │ File delivery (/data/jobs/<id>/…) · Janitor (60 s sweep, disk guard)           │
   └────────────────────────────────────────────────────────────────────────────────
```

## Operating modes (ADR-0010)

- **Local mode (now):** until the VPS is bought, the app runs in Docker Desktop on the owner's PC,
  published only on `127.0.0.1:8000`, with no login and data in the `ldlp-data` volume (Phase 4).
- **Server mode (later):** the same image behind the shared Caddy on the VPS, as drawn above
  (Phases 8–9, the VPS track).
- **Dev:** native Windows (`uv run ... --reload`), with ffmpeg and Deno from `PATH`, used to build and
  test the app.

Local and server mode differ only in compose settings (see ADR-0010's table). In the diagram, Caddy is
absent in local mode: the browser talks to the container's published port directly.

## Runtime components

| Component | Responsibility | Notes |
|---|---|---|
| **uvicorn** | ASGI server | Exactly **one** process (`--workers 1`): job state is in memory. uvloop + httptools on Linux |
| **Starlette app** | Routing, middleware, static files, SSE | No FastAPI/pydantic (ADR-0001) |
| **ProbeService** | `extract_info(download=False)` in a 2-thread pool, shrink to a compact summary | Cache: LRU 32 entries, TTL `PROBE_TTL_MIN` (15). Concurrent probes of the same canonical URL share one extraction |
| **JobManager** | Queue, concurrency limit, job registry, event fan-out | asyncio; one semaphore of size `MAX_CONCURRENT_JOBS` (default 1) |
| **Worker process** | Runs one download job with yt-dlp | Linux: `forkserver` context with `yt_dlp` preloaded; the worker starts its own process group (`os.setsid`) so cancel signals ffmpeg/Deno children too. This is the path in both Docker modes. Windows (dev only): `spawn`; cancel kills the process tree with `taskkill /PID <pid> /T /F` |
| **Reader thread** | Reads worker events from the Pipe, hands them to the event loop with `call_soon_threadsafe` | One per active job (cross-platform; Windows pipes can't use `add_reader`) |
| **Janitor** | Every 60 s: delete expired job folders, drop old job records | Also runs once on startup to clear leftovers |
| **Deno** | JavaScript runtime used by yt-dlp-ejs to solve YouTube challenges | Spawned by yt-dlp as needed; solved player data cached in `cachedir` |
| **ffmpeg / ffprobe** | Audio extraction/conversion, merging, metadata and cover art | Spawned by yt-dlp postprocessors |

## Primary flow sequence

1. Paste → `POST /api/probe` → `urls.normalize()` → cache lookup → `extract_info` in a thread →
   `sanitize_info` → reduce to the summary → preselect best → response (< 8 KB).
2. Click Download → `showSaveFilePicker()` (save dialog) → `POST /api/jobs {probe_id, option_id, options}`
   → job folder `/data/jobs/<id>/` with `info.json` (the cached, sanitized probe info) → queued.
3. `GET /api/jobs/<id>/events` (SSE): `state` → `stage`/`progress`/`log` … → `ready`.
4. Chromium: `fetch(file_url)` → byte-counting `TransformStream` → the picked file handle
   ("Saving to your device" %). Fallback: `<a download>`; the server emits `delivered` after the
   last byte is sent.
5. "Download complete ✓" → `DELETE /api/jobs/<id>` → folder removed immediately (janitor is the safety net).

## Job state machine

```
queued ──▶ preparing ──▶ downloading ──▶ processing ──▶ ready ──▶ delivered
   │            │              │               │           │
   └────────────┴──────────────┴───────────────┴───────────┴──▶ error | cancelled | expired
```

- `preparing`: only when the probe info expired and must be re-extracted.
- `processing`: any yt-dlp postprocessor (extract audio, merge, embed metadata/thumbnail).
- `expired`: `ready` but not fetched within `JOB_TTL_MIN`.
- Job records stay in memory for 1 h after reaching an end state (for status queries), then are dropped.

## Data directory (`LDLP_DATA_DIR`, `/data` in the container)

```
/data/
  jobs/<job_id>/        info.json, output file(s); deleted after delivery
  cache/                yt-dlp cachedir (player JS solutions), options catalog per yt-dlp version
  secrets/cookies.txt   managed cookies file (0600), Phase 5
  pylib/                yt-dlp installed by the in-app updater; put first on sys.path at startup (Phase 5)
  settings.json         user settings (proxy, update channel, ...), Phase 5
```

## Package layout (`src/ldlp/`)

```
__main__.py        CLI: serve | hash-password | dump-options
config.py          frozen Settings dataclass from LDLP_* environment variables
app.py             create_app(): routes, middleware, lifespan (start/stop JobManager, janitor)
urls.py            link cleanup (pure functions, no I/O)
ytdlp/             every yt-dlp touchpoint (ADR-0009)
  base.py          base YoutubeDL params, logger adapter, JS runtime / cache / proxy wiring
  probe.py         extract + sanitize + reduce
  formats.py       option list, size estimates, best selection
  params.py        job spec → YoutubeDL params (output forced into the job folder)
  catalog.py       option catalog from yt-dlp's parser (Phase 6)
  errors.py        yt-dlp exception/message → error code mapping
jobs/
  models.py        Job, JobState, Event
  manager.py       queue, semaphore, registry, subscribers
  worker.py        child process entry point
  janitor.py       cleanup loop, disk guard
web/
  api.py           JSON endpoints
  pages.py         index/login pages (asset hash injection)
  sse.py           SSE response helper
  auth.py          login, session cookie (Phase 8)
  security.py      headers, origin check, SSRF guard, limits (Phase 8)
static/            index.html, login.html, app.css, js/*.js, icons.svg
```

## Format option IDs

Option IDs are opaque to the client; `formats.py` builds them and `params.py` maps them to YoutubeDL params.

| ID | Meaning | yt-dlp mapping |
|---|---|---|
| `a:orig:<format_id>` | Original audio stream, no re-encode | `format=<format_id>`; `FFmpegExtractAudio` with the source codec (Opus → `.opus`, AAC → `.m4a`) so it is remuxed, not re-encoded; metadata + thumbnail embedded |
| `a:<codec>:<quality>` | Converted audio, e.g. `a:mp3:320`, `a:mp3:v0`, `a:mp3:192`, `a:flac:-`, `a:wav:-`, `a:vorbis:-`, `a:opus:-`, `a:m4a:-` | `format=bestaudio/best`; `FFmpegExtractAudio(preferredcodec, preferredquality)` |
| `v:<height>:<container>` | Video at a resolution in a container (`mp4`, `mkv`, `webm`) | `format=bv*[height<=H]+ba/b[height<=H]`, `merge_output_format=<container>`; for MP4 prefer h264 + aac via format sort |

**Size estimates**
- Original streams: `filesize`, else `filesize_approx`, else `abr × duration / 8` (estimated).
- Converted audio: target bitrate × duration / 8. MP3 V0 ≈ 245 kbps. WAV exact at 1411 kbps
  (44.1 kHz/16-bit/stereo). FLAC ≈ 55 % of WAV. AAC (M4A) and Vorbis 160 kbps, Opus 128 kbps — Phase 2
  passes these same bitrates to the encoder so estimate and result stay in step
  (`formats.CONVERSIONS` is the single table).
- Video: sum of the sizes of the formats yt-dlp's own selector picks for that row, per container:
  MP4 sorts `res,fps,vcodec:h264,acodec:m4a`, MKV uses yt-dlp's default order, WebM requires
  VP9/AV1 + Opus/Vorbis (`formats.VIDEO_FORMAT*`, `formats.VIDEO_SORT`).
- Unknown (no file size and no duration, e.g. some direct links): `size: null`.
- Cover art (~100 KB) is not counted.

**Selection rules**
- "Best" = the format yt-dlp would choose for `bestaudio`, evaluated with `YoutubeDL.build_format_selector`.
- YouTube `-drc` (dynamic range compressed) audio variants are hidden.
- Several audio languages → a language picker appears, defaulting to the language of yt-dlp's
  `bestaudio` pick (the original track). Options for another language come from the cached info.
- Generic (non-YouTube) sites get a best-effort list (often a single format).

## yt-dlp base parameters (`ytdlp/base.py`)

`quiet`, `noprogress`, `no_color`, custom `logger`, `cachedir=<data>/cache`, `windowsfilenames=True`,
`noplaylist=True` (unless a playlist is requested), `proxy` and `cookiefile` from settings,
`max_filesize` from config, `socket_timeout=20`, JS runtime configuration (Deno by default). Output
template and paths are always set by the server. Probes also set `extract_flat="in_playlist"` so a
playlist result comes back cheaply (Phase 1 rejects it; Phase 7 lists it).

## Configuration (`LDLP_*` environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `LDLP_DATA_DIR` | `./data` (dev), `/data` (container) | Data directory |
| `LDLP_HOST` / `LDLP_PORT` | `127.0.0.1` / `8000` | Bind address (`0.0.0.0` inside the container; local compose publishes it on `127.0.0.1` only) |
| `LDLP_ALLOWED_HOSTS` | — | Extra `Host` header values to accept besides `127.0.0.1` / `localhost`, comma-separated, e.g. the VPS domain (Phase 3) |
| `LDLP_AUTH` | `required` | `required` or `off`. Local compose sets `off`; with `required` the app refuses to start without a password hash and secret (Phase 8) |
| `LDLP_PASSWORD_HASH` | — | scrypt hash from `python -m ldlp hash-password` (Phase 8) |
| `LDLP_SECRET_KEY` | — | HMAC key for session cookies (Phase 8) |
| `LDLP_SECURE_COOKIES` | `true` | Set `false` only for plain-HTTP local development |
| `LDLP_MAX_CONCURRENT_JOBS` | `1` | Parallel downloads |
| `LDLP_MAX_PROBES` | `2` | Parallel probes |
| `LDLP_PROBE_TTL_MIN` | `15` | Probe cache lifetime |
| `LDLP_JOB_TTL_MIN` | `30` | How long a finished file waits to be fetched |
| `LDLP_MAX_FILESIZE` | `4G` | Passed to yt-dlp `max_filesize` |
| `LDLP_MIN_FREE_DISK` | `1G` | Refuse new jobs below this free space |
| `LDLP_PROXY` | — | Proxy for yt-dlp (also settable in Settings) |
| `LDLP_POT_PROVIDER_URL` | — | bgutil PO-token provider base URL (Phase 5) |
| `LDLP_SSRF_GUARD` | `true` | Block private/loopback/link-local targets (Phase 8) |
| `LDLP_LOG_LEVEL` | `info` | Logging level |

## Dependencies

- Runtime: `starlette`, `uvicorn[standard]`, `yt-dlp[default]` (includes `yt-dlp-ejs`, `mutagen`,
  `brotli`, `certifi`, `websockets`, `pycryptodomex`).
- Dev: `pytest`, `httpx2` (required by Starlette's `TestClient` since Starlette 1.10), `ruff`.
- System: ffmpeg/ffprobe, Deno ≥ 2.3.
