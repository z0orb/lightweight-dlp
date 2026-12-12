# Phase 2 — Job engine, progress streaming & file delivery

**Goal:** a download job runs in an isolated worker process, streams live progress over SSE, and
delivers the finished file to the browser as an attachment.

**Depends on:** Phase 1. **Branch:** `phase/2-jobs`.
**Read first:** `01-architecture.md` (process model, job state machine, data directory, option IDs),
`02-api.md` (jobs endpoints, SSE events), ADR-0002, ADR-0003, ADR-0004, ADR-0007.

## Scope

In:
- `jobs/models.py` — `Job`, `JobState`, `Event` (id, type, data); a ring buffer of the last 500 events.
- `jobs/manager.py` — registry, `asyncio.Semaphore(MAX_CONCURRENT_JOBS)`, queue positions,
  subscriber fan-out, cancel, lifecycle in the app lifespan.
- `jobs/worker.py` — child process entry:
  - Linux: `multiprocessing.get_context("forkserver")` with `set_forkserver_preload(["yt_dlp", ...])`;
    Windows: `spawn`.
  - `os.setsid()` at start (POSIX) so the parent can kill the whole group.
  - `YoutubeDL(params).download_with_info_file(<job>/info.json)` — no second extraction.
  - `progress_hooks`, `postprocessor_hooks` and the logger send small dicts over a `Pipe`;
    progress throttled to ≤ 4 events/s; the final file path reported at the end.
- A reader thread per active job: `conn.recv()` → `loop.call_soon_threadsafe(manager.publish, ...)`.
- `ytdlp/params.py` — job spec (option id + options) → YoutubeDL params; output template and paths
  forced into the job folder; `windowsfilenames`; metadata + thumbnail embedding for audio by default
  (`FFmpegMetadata`, `EmbedThumbnail`, thumbnail converted to jpg).
- `web/sse.py` — `StreamingResponse` generator: replays from `Last-Event-ID`, heartbeat `: ping` every
  15 s, stops on client disconnect.
- Endpoints: `POST /api/jobs`, `GET /api/jobs/{id}`, `GET /api/jobs/{id}/events`,
  `GET /api/jobs/{id}/file` (RFC 6266/5987 `Content-Disposition`, `Content-Length`, emits `delivered`
  after the last byte), `DELETE /api/jobs/{id}`:
  - POSIX (the container, i.e. daily use and the VPS): SIGTERM to the process group, SIGKILL after 3 s;
  - Windows (native dev): `taskkill /PID <pid> /T /F`, which kills the worker and its ffmpeg/Deno
    children, so cancel also works while developing.
- `jobs/janitor.py` — every 60 s: delete delivered folders after a 2-minute grace, expire `ready`
  jobs after `JOB_TTL_MIN`, drop end-state records after 1 h; startup sweep; free-disk guard
  (`MIN_FREE_DISK`) before starting a job; `max_filesize` from config.

Out: UI (Phase 3), auth (Phase 8), playlists (Phase 7).

## Acceptance criteria

- [ ] **Offline integration test** (`-m integration`): ffmpeg generates a 5 s tone, a local
      `http.server` serves it, an `a:mp3:320` job runs through yt-dlp's generic extractor; the SSE
      stream yields `queued → downloading → processing → ready`; the file endpoint returns a valid MP3
      with the correct `Content-Disposition`; `delivered` is emitted; the folder is removed after the grace period.
- [ ] Cancel during download stops the worker **and** ffmpeg within 3 s on native Windows (no
      orphaned `ffmpeg.exe`); state `cancelled`; folder removed. The POSIX path is unit-tested here and
      verified in the container in Phase 4.
- [ ] A simulated worker crash (e.g. `os._exit(1)`) becomes a job `error`; `/healthz` stays OK.
- [ ] A download started from a cached probe does not extract again (asserted via the log/mocks).
- [ ] Reconnecting with `Last-Event-ID` replays only missed events.
- [ ] With `MAX_CONCURRENT_JOBS=1`, a second job reports `state: queued, position: 1`.
- [ ] `params.py` has unit tests for every option-id family (`a:orig`, `a:<codec>`, `v:<h>:<c>`).
- [ ] Lint, format and tests pass.

## Commits (suggested)

`feat(jobs): add job model and state machine` · `feat(ytdlp): map job options to yt-dlp params` ·
`feat(jobs): run downloads in isolated worker processes` · `feat(api): stream job events over sse` ·
`feat(api): add file delivery and cancel endpoints` · `feat(jobs): add janitor and disk guard` ·
`test(jobs): add offline end-to-end download test`
