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
| **JobManager** | Queue, concurrency limit, job registry, event fan-out | asyncio; at most `MAX_CONCURRENT_JOBS` (default 1) workers, the rest wait in an explicit FIFO line (it gives each job its `position`); subscribers read the job's event ring buffer |
| **Worker process** | Runs one download job with yt-dlp | Linux: `forkserver` context preloading `ldlp.ytdlp.download` (and with it `yt_dlp`); the worker starts its own process group (`os.setsid`) so cancel signals ffmpeg/Deno children too. This is the path in both Docker modes. Windows (dev only): `spawn` (each worker imports yt-dlp itself, ~2.5 s); cancel kills the process tree with `taskkill /PID <pid> /T /F` |
| **Reader thread** | Reads worker events from the Pipe, hands them to the event loop with `call_soon_threadsafe` | One per active job (cross-platform; Windows pipes can't use `add_reader`). Waits on the pipe *and* the process sentinel: on Windows the server holds a copy of the worker's pipe handle until the child has unpickled it, so a worker killed while starting never sends EOF |
| **Janitor** | Every 60 s: delete delivered folders after a 2-minute grace, expire unfetched `ready` jobs after `JOB_TTL_MIN`, delete leftover and orphan folders, drop job records 1 h after their end | Also runs once on startup to clear leftovers. Failed and cancelled jobs delete their folders right away |
| **Deno** | JavaScript runtime used by yt-dlp-ejs to solve YouTube challenges | Spawned by yt-dlp as needed; solved player data cached in `cachedir` |
| **ffmpeg / ffprobe** | Audio extraction/conversion, merging, metadata and cover art | Spawned by yt-dlp postprocessors |

## Primary flow sequence

1. Paste → `POST /api/probe` → `urls.normalize()` → cache lookup → `extract_info` in a thread →
   `sanitize_info` → reduce to the summary → preselect best → response (< 8 KB).
2. Click Download → `showSaveFilePicker()` (save dialog) → `POST /api/jobs {probe_id, option_id, options}`
   → job folder `/data/jobs/<id>/` with `info.json` (the cached, sanitized probe info) → queued →
   worker: `YoutubeDL(params).download_with_info_file(info.json)` (no second extraction).
3. `GET /api/jobs/<id>/events` (SSE): `state` → `stage`/`progress`/`log` … → `ready`.
4. Chromium: `fetch(file_url)` → byte-counting `TransformStream` → the picked file handle
   ("Saving to your device" %). Fallback: `<a download>`; the server emits `delivered` after the
   last byte is sent.
5. "Download complete ✓" → `DELETE /api/jobs/<id>` → folder removed immediately (janitor is the safety net).

**Playlists (Phase 7).** The probe lists the playlist flat (`extract_flat="in_playlist"`,
`playlistend` 1000, a mix 50) and keeps only `id, url, title, duration, ie_key, _type, channel,
uploader` and the 1-based `index` per item (`probe.compact_playlist`), so a long list stays small in
the cache. Download: Chromium opens `showDirectoryPicker()` at the click; `POST /api/jobs
{probe_id, option_id, options: {items}}` writes `playlist.json` (the selected entries) into the job
folder; the worker (`download.run_playlist`) goes through them in order:

```
for each selected item:
  wait while > 1 finished item folder waits for the browser (polls 0.25 s; JOB_TTL_MIN → expired)
  <job>/item-00003/ ← download.run(url=item, extra_info={playlist_index, playlist_title, …})
  delete everything in the folder but the finished file; report item "ready" (or "error" and go on)
  gc + malloc_trim
```

The server turns item messages into `item` events. The page fetches each ready item from
`/api/jobs/<id>/items/<n>/file` and writes it into the chosen folder; the last byte deletes the
item folder, which lets the worker start the next one. Without a folder picker the page starts the
browser's download of `/api/jobs/<id>/zip` at once; `web/zipstream.py` waits for ready items, adds
each to a stored ZIP streamed by `zipfile` into an unseekable sink, and deletes it right after.
Disk use: the item downloading plus at most one finished item.
## Job state machine

```
queued ──▶ preparing ──▶ downloading ──▶ processing ──▶ ready ──▶ delivered
   │            │              │               │           │
   └────────────┴──────────────┴───────────────┴───────────┴──▶ error | cancelled | expired
```

- `preparing`: only for a job created from a `url` (no probe info): the worker extracts, writes
  `info.json` and continues as above. An expired `probe_id` is answered with `404 probe_expired`
  and the page probes again (ADR-0003, Phase 2 note).
- `processing`: any yt-dlp postprocessor (extract audio, merge, embed metadata/thumbnail).
- `expired`: `ready` but not fetched within `JOB_TTL_MIN`.
- A playlist job (Phase 7) goes `queued → downloading` (label "Downloading N items") and stays
  there while its items run; each item has its own small state (`queued → preparing → downloading →
  processing → ready → delivered`, or `error`). The job is `ready` when the worker went through
  every item (`error` / `playlist_failed` if none succeeded) and `delivered` when no finished item
  is left to fetch, or when the ZIP stream ended.
- Job records stay in memory for 1 h after reaching an end state (for status queries), then are dropped.

## Data directory (`LDLP_DATA_DIR`, `/data` in the container)

```
/data/
  jobs/<job_id>/        info.json, output file(s); deleted after delivery. A playlist job: playlist.json
                        and item-NNNNN/ folders, each deleted once its item is delivered (Phase 7)
  cache/                yt-dlp cachedir (player JS solutions; challenge-solver/player,…json: YouTube's
                        preprocessed player, the newest two kept, ADR-0012)
  secrets/cookies.txt   managed cookies file (0600, folder 0700), Phase 5
  pylib/                yt-dlp installed by the in-app updater; put first on sys.path at startup (Phase 5)
  pylib.next/           an update being installed, or installed and waiting for the next start
                        (complete once it holds .complete); pylib.reset: marker for "reset" (Phase 5)
  cache/pip-tmp/        pip's temporary files during an update (/tmp is a small tmpfs), Phase 5
  settings.json         settings from the Settings dialog (proxy, update channel), the last update
                        check and the cookies file's summary (0600), Phase 5
```

The running server never changes `pylib`: yt-dlp loads its extractors lazily, so files swapped
under a running process could mix two versions. An update or reset is staged, and `python -m ldlp`
carries it out at the next start, before yt-dlp is imported (`pylib.py`).

## Package layout (`src/ldlp/`)

```
__main__.py        CLI: serve | hash-password | dump-options; applies a staged yt-dlp update,
                   puts <data>/pylib first on sys.path (and the PO-token plugin folder when
                   configured, ADR-0011) before anything imports yt-dlp
config.py          frozen Settings dataclass from LDLP_* environment variables
usersettings.py    settings.json: load/save, environment variables win (Phase 5)
system.py          SystemService behind the Settings dialog: versions, update check, updater
                   run and restart, cookies and proxy (Phase 5)
pylib.py           staged updates/resets of <data>/pylib, applied at startup (Phase 5)
restart.py         ends the server with exit code 3 for Docker's restart policy (Phase 5)
app.py             create_app(): routes, middleware, lifespan (start/stop JobManager, janitor)
urls.py            link cleanup (pure functions, no I/O)
ytdlp/             every yt-dlp touchpoint (ADR-0009)
  base.py          base YoutubeDL params, logger adapter, JS runtime / cache / proxy wiring
  probe.py         extract + sanitize + reduce; playlists listed flat and compacted (Phase 7)
  formats.py       option list, size estimates, best selection
  params.py        job spec → YoutubeDL params (output forced into the job folder), More
                   options, merging the user's checked flags (Phase 6)
  download.py      runs one download inside the worker: info.json → download_with_info_file,
                   yt-dlp hooks → stage/progress/log reports; several files → one ZIP (Phase 6);
                   run_playlist: the items one by one, waiting for room (Phase 7)
  update.py        versions, PyPI check, pip command, reading a staged install's version (Phase 5)
  cookies.py       cookies.txt validation and storage (Phase 5)
  proxy.py         proxy address check, masking and test request (Phase 5)
  guard.py         the option guard: user flags → checked params, deny-list (Phase 6)
  catalog.py       option catalog from yt-dlp's parser, with the guard's reasons (Phase 6)
  errors.py        yt-dlp exception/message → error code mapping
jobs/
  models.py        Job, JobState, Event; Item, ItemState for playlist jobs (Phase 7)
  manager.py       slots and waiting line, registry, worker lifecycle, cancel
  worker.py        child process entry point, pipe protocol, process-tree kill
  janitor.py       cleanup loop, disk guard
web/
  api.py           JSON endpoints
  system.py        /api/system/* endpoints (Phase 5)
  options.py       /api/options/catalog and /api/options/validate (Phase 6)
  pages.py         index/login pages: assets read, hashed and gzipped once at startup, served
                   under /assets/<version>/ (one hash over the whole set, so the ES modules'
                   relative imports stay in one version); the icon sprite is inlined into the page
  sse.py           SSE response helper
  delivery.py      file response that reports "delivered" after the last byte
  zipstream.py     a playlist's items as one stored ZIP, streamed while they arrive (Phase 7)
  auth.py          login, session cookie (Phase 8)
  security.py      local safety baseline (Phase 3: Host allow-list, Origin check, JSON-only API
                   POSTs, as a plain ASGI middleware so streams pass untouched); headers, SSRF
                   guard, limits (Phase 8)
static/            index.html, login.html, app.css, favicon.svg, icons.svg (sprite),
                   js/main.js (boot, input, flow), state.js (state machine, preferences),
                   api.js (fetch, EventSource), ui.js (rendering), save.js (save dialog, fallback),
                   settings.js (Settings dialog; imported on first open, not part of the first
                   load, Phase 5), more.js (More options, Phase 6), options.js (All yt-dlp
                   options dialog; imported on first open, Phase 6)
```

## Format option IDs

Option IDs are opaque to the client; `formats.py` builds them and `params.py` maps them to YoutubeDL params.

| ID | Meaning | yt-dlp mapping |
|---|---|---|
| `a:orig:<format_id>` | Original audio stream, no re-encode | `format=<format_id>`; `FFmpegExtractAudio(preferredcodec="best")` keeps the source codec (Opus → `.opus`, AAC → `.m4a`; a file already in a common audio format stays as it is), so it is remuxed, not re-encoded; metadata + thumbnail embedded |
| `a:<codec>:<quality>` | Converted audio, e.g. `a:mp3:320`, `a:mp3:v0`, `a:mp3:192`, `a:flac:-`, `a:wav:-`, `a:vorbis:-`, `a:opus:-`, `a:m4a:-` | `format=bestaudio/best`; `FFmpegExtractAudio(preferredcodec, preferredquality)`: kbps from `formats.CONVERSIONS` (V0 → quality `0`, FLAC/WAV none) |
| `v:<height>:<container>` | Video at a resolution in a container (`mp4`, `mkv`, `webm`) | `format=bv*[height<=H]+ba/b[height<=H]` (WebM: `formats.VIDEO_FORMAT_WEBM`), `merge_output_format=<container>`, `format_sort` from `formats.VIDEO_SORT` (MP4 prefers h264 + aac) |
| `v:best:<ext>` | A direct file whose codecs yt-dlp doesn't know | `format=best`, kept as it is |

With `options.lang`, converted audio uses `bestaudio[language=L]/bestaudio/best` and video
`…+ba[language=L]/…` followed by the plain spec, so a missing track falls back to the default one.

**Job output and embedding (`params.py`)**
- `paths.home` and `paths.temp` are the job folder; `outtmpl` is `%(title,id).120B.%(ext)s` (120
  bytes keep the path inside Windows' limit and Linux's 255-byte names; `windowsfilenames` from the
  base params).
- Audio: cover art (`writethumbnail` + `FFmpegThumbnailsConvertor` to jpg before the download,
  `EmbedThumbnail` after) and tags (`FFmpegMetadata` with chapters) by default. Video: neither,
  unless `embed_meta` / `embed_thumb` are sent. Cover art is skipped for containers that can't
  hold it (WAV, WebM, unknown).

**More options and user flags (Phase 6)** — what yt-dlp's own CLI would set:

| Option | yt-dlp mapping |
|---|---|
| `filename_tpl` | `outtmpl.default` |
| `trim` | `ModifyChapters(remove_ranges=[(0, start), (end, inf)])` on the downloaded file (stream copy). Not `download_ranges`: ffmpeg's copy from the remote stream starts at its previous seek point (measured: a 30–60 s trim came back 40 s long); the local cut is exact for audio (30.00 s) and faster too (6 s instead of 130 s) |
| `sponsorblock` | `SponsorBlock(categories, when="after_filter")` + the same `ModifyChapters(remove_sponsor_segments)` |
| `subtitles` | `writesubtitles`, `writeautomaticsub`, `subtitleslangs`; embed: `FFmpegEmbedSubtitle`; files: `FFmpegSubtitlesConvertor(format="srt", when="before_dl")` |
| `split_chapters` | `FFmpegSplitChapters`, `outtmpl.chapter = "%(section_number)02d - %(section_title,title).110B.%(ext)s"`; a last postprocessor deletes the whole file once chapters exist |
| `argv` | `guard.check()` → changed params + postprocessors, merged: `SERVER_KEYS` never taken; format keys and `FFmpegExtractAudio`/`VideoRemuxer`/`VideoConvertor` only with `override_format` (then they replace the page's conversion); a postprocessor the page already has is kept as the page set it, except the cut (`ModifyChapters`, `SponsorBlock`), whose removals are combined; `--download-sections` replaces Trim; `-o` names the file |

Postprocessors are sorted into yt-dlp's CLI order (`params.PP_ORDER`, from `get_postprocessors`).
Postprocessors that run before the download (SponsorBlock, MetadataParser, converters) don't move a
job to `processing`: the tracker waits for the first finished download. With the user's `-v`, the
job log shows yt-dlp's debug lines too.

**Several files.** When `split_chapters`, subtitle files or flags that keep extra files are on
(`params.is_multi_file`, known before the job starts), the worker packs every file in the job folder
(except `info.json` and unfinished parts) into a stored ZIP named after the video and deletes the
parts. Playlists (Phase 7) stream their ZIP instead (`web/zipstream.py`), and an item that makes
several files becomes a ZIP of its own inside the playlist.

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
`max_filesize` from config, `socket_timeout=20`, JS runtime configuration (Deno by default), and with
`LDLP_POT_PROVIDER_URL` `extractor_args={"youtubepot-bgutilhttp": {"base_url": [url]}}` (ADR-0011).
`proxy` is `LDLP_PROXY`, else the one from `settings.json`; a job's worker gets the settings in
force when it starts. Output
template and paths are always set by the server. Probes also set `extract_flat="in_playlist"` so a
playlist result comes back cheaply, and `playlistend` (1000; 50 for a mix). A probe whose link
carries `list=` (the playlist form) sets `noplaylist=False`.

Importing `ytdlp/base.py` turns on yt-dlp's cache of YouTube's preprocessed player for the
challenge solver (ADR-0012): Deno then needs ~127 MB and ~3 s per solve instead of ~370 MB and
6–8 s. After each probe, and between playlist items, `release_memory()` calls glibc's
`malloc_trim(0)`, so the large strings of an extraction don't stay in the process.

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
| `LDLP_POT_PROVIDER_URL` | — | bgutil PO-token provider base URL; also loads the plugin (Phase 5, ADR-0011) |
| `LDLP_AUTO_RESTART` | `false` | `true` when a supervisor restarts the app after it exits (Docker's restart policy; the compose file sets it): after a yt-dlp update the app exits with code 3 by itself. Otherwise the updater asks for a manual restart (Phase 5) |
| `LDLP_SSRF_GUARD` | `true` | Block private/loopback/link-local targets (Phase 8) |
| `LDLP_LOG_LEVEL` | `info` | Logging level, for uvicorn and the app's own `ldlp.*` loggers |

## Dependencies

- Runtime: `starlette`, `uvicorn[standard]`, `yt-dlp[default]` (includes `yt-dlp-ejs`, `mutagen`,
  `brotli`, `certifi`, `websockets`, `pycryptodomex`).
- Dev: `pytest`, `httpx2` (required by Starlette's `TestClient` since Starlette 1.10), `ruff`.
- System: ffmpeg/ffprobe, Deno ≥ 2.3; pip in the base interpreter for the in-app updater (the
  image's system Python has it; uv's venv doesn't need it).
- Optional, image only: the `bgutil-ytdlp-pot-provider` yt-dlp plugin (ADR-0011).
