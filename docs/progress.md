# Progress

One phase = one session. Update this file at the end of every phase.

Phases run in two tracks (ADR-0010). The **local track** (0–7) is done now, in order; the tool runs in
Docker Desktop on the owner's PC at `http://127.0.0.1:8000`. The **VPS track** (8–9) runs when the
VPS is bought, any time after Phase 4.

| Phase | Title | Track | Status | Tag |
|---|---|---|---|---|
| 0 | Foundation & specs | Local | **Done** | — |
| 1 | Link cleanup & probe API | Local | **Done** | — |
| 2 | Job engine, progress streaming & file delivery | Local | Next | — |
| 3 | Primary-flow UI (MVP) | Local | Not started | `v0.1.0` |
| 4 | Container & local deployment | Local | Not started | `v0.2.0` |
| 5 | YouTube resilience & yt-dlp maintenance | Local | Not started | — |
| 6 | Advanced options (full yt-dlp coverage) | Local | Not started | — |
| 7 | Playlists, multi-file delivery & polish | Local | Not started | `v1.0.0` |
| 8 | Access control & hardening | VPS | Waiting for VPS | — |
| 9 | VPS deployment | VPS | Waiting for VPS | next minor |

## Starting a phase session

Open a session with `lightweight-dlp/` as the working directory and prompt:

> Implement Phase N per docs/spec/phases/phase-N.md

## Log

### Phase 1 — Link cleanup & probe API (2026-12-12)

**Acceptance**
- [x] Link cleanup: 59 table-driven cases in `tests/unit/test_urls.py` (36 valid forms + 18 invalid
      inputs + detail tests), including the spec example →
      `https://www.youtube.com/watch?v=FUyIG3jXTwg` with hint `RDFUyIG3jXTwg`, `is_mix: true`.
- [x] Every YouTube fixture has exactly one `best` audio option, and it equals yt-dlp's own
      `-f bestaudio` choice recorded independently at fixture time (`251`, `251-21`, `251`).
- [x] Every option has a `size`; `size_estimated` is `false` exactly when yt-dlp gave a real
      `filesize` (original streams) or all merged parts have one (video), `true` for conversions.
      Exception, documented in `02-api.md`: `size: null` when there is neither a size nor a duration
      (the direct-file fixture).
- [x] Response size: 2.9 KB for the music video over HTTP; 5.4 KB for the worst case (22 audio
      languages, 8 resolutions). Tested < 8 KB for all YouTube fixtures.
- [x] Error codes: 26 real-world yt-dlp messages map to every extraction code (`unsupported`,
      `unavailable`, `private`, `age_restricted`, `bot_check`, `not_started`, `geo_blocked`,
      `network`, `too_large`, `disk_full`, fallback `internal`); exception types
      (`GeoRestrictedError`, `UnsupportedError`, `UserNotLive`) are mapped first.
- [~] Live check (`uv run pytest -m live`): cold probe **4.06–4.93 s** in 5 of 6 runs; one run went
      over 5 s (network variance). Cached repeat **0.1–0.2 ms** in-process, **3–4 ms** over HTTP.
      A cold *server's* first probe took 5.5 s (yt-dlp warm-up on top of the extraction).
- [x] `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` — 214 passed.

**Fixtures** (`tests/fixtures/*.info.json`, recorded with `scripts/record_fixture.py` on yt-dlp
2026.12.06): `youtube_music` (FUyIG3jXTwg), `youtube_multilang` (q6fgVVmdpgY, 22 audio languages,
DRC variants, up to 2160p), `youtube_short`, `youtube_upcoming` (scheduled stream, no formats),
`generic_direct` (Wikimedia `Example.ogg`). Stream URLs, headers, fragments and cookies are stripped.

**Deviations from the spec** (all written back into `01-architecture.md` / `02-api.md`)
- Probe request takes an optional `lang`; the response adds `lang`, and `languages` entries are
  `{code, label, original}`. Audio rows are built for one language at a time, so a 22-language video
  stays small; switching language is answered from the cache.
- Video rows carry `alt` (size/codecs for MKV and WebM, `null` where WebM has no VP9) so the
  container picker can show the right size without another request.
- New error codes: `bad_request` (400), `busy` (503 + `Retry-After`), `playlist_unsupported` (422,
  until Phase 7). Error bodies may carry `detail` (raw yt-dlp message, ≤ 500 chars).
- `v:best:<ext>` for files whose codecs yt-dlp doesn't know (direct links).
- Base params add `socket_timeout=20`; probes add `extract_flat="in_playlist"`.
- Conversion bitrates for AAC/Vorbis (160) and Opus (128) are fixed in `formats.CONVERSIONS`.

**Notes for the next phase**
- `ProbeService.get_info(probe_id)` returns the cached, sanitized info dict for
  `download_with_info_file` (ADR-0003); `None` means expired → `preparing` stage.
- `formats.CONVERSIONS`, `VIDEO_FORMAT`, `VIDEO_FORMAT_WEBM` and `VIDEO_SORT` are the tables
  `params.py` should map option IDs from, so estimates and downloads agree. `a:orig:<id>` can use
  `FFmpegExtractAudio(preferredcodec="best")` (keeps the source codec, also for unknown direct files).
- Multi-language jobs need `options.lang` → `bestaudio[language=<lang>]` for conversions and video.
- **Probe time is dominated by Deno** (~2–2.5 s of each ~4.5 s probe on this PC): yt-dlp ships its
  preprocessed-player cache disabled (`_ENABLE_PREPROCESSED_PLAYER_CACHE = False` in yt-dlp-ejs),
  so every probe re-solves the player JS. Re-measure in the Linux container (Phase 4); options such
  as player-client tuning belong to Phase 5.
- Option building costs 40–160 ms of CPU per new video (sorting up to 200 formats three times); the
  first build in a thread also creates its helper `YoutubeDL` (~0.4 s). Watch this on the 1 vCPU
  profile in Phase 4.
- The cache keeps the full info dict (up to ~140 KB per video, LRU 32) — part of the NFR-P1 budget
  to measure in Phase 4.

### Spec change — local-first in Docker, phases renumbered (2026-12-12, after Phase 0)

Until the VPS is bought, the tool runs locally, in Docker Desktop, to keep the PC tidy (ADR-0010).

- New **Phase 4 — Container & local deployment**, built from the container part of the old VPS phase.
  The memory budgets are now measured there, under the same limits the VPS will have.
- Login and VPS deployment became the **VPS track** (Phases 8–9). Login is controlled by `LDLP_AUTH`
  (local compose sets `off`), because inside a container the app always listens on `0.0.0.0`.
- A local safety baseline (`Host` allow-list, `Origin` check, JSON-only API `POST`s) moved into Phase 3.
- Mapping from the originally approved plan: 0–3 unchanged · new 4 · old 6→5 · old 7→6 · old 8→7 ·
  old 4→8 · old 5→9.

### Phase 0 — Foundation & specs (2026-12-12)

**Acceptance**
- [x] `uv run pytest` — 26 passed (health check, index page, settings parsing).
- [x] `uv run ruff check` / `uv run ruff format --check` — clean.
- [x] `uv run python -m ldlp serve` serves the placeholder page; `/healthz` → `{"status":"ok"}`.
- [x] yt-dlp imports: **2026.12.06** (with yt-dlp-ejs 0.9.0) on Python **3.14.10**.
- [x] Deno **2.9.9** and ffmpeg/ffprobe **9.1** (gyan.dev full build) installed via winget; yt-dlp's
      debug header reports `JS runtimes: deno-2.9.9` and `exe versions: ffmpeg 9.1…, ffprobe 9.1…`.
- [x] Commit hook: 12/12 cases behave as expected (rejects `update stuff`, AI attribution, trailing
      period, > 72 chars; accepts conventional subjects, `CLAUDE.md` mentions, merge commits).

**Resolved versions:** starlette 1.10.0 · uvicorn 0.56.0 · yt-dlp 2026.12.6 · pytest 9.2.0 ·
ruff 0.17.7 · httpx2 2.18.1.

**Deviations from the spec**
- The commit hook was committed second (before the specs) so that every later commit is checked.
- Dev dependency `httpx` → `httpx2`: Starlette 1.10 deprecates `httpx` for its `TestClient`
  (ADR-0001 and the architecture spec updated).
- Added `.claude/launch.json` (preview server `ldlp-dev`) so phase sessions opened in this folder
  can check the UI in the built-in browser.

**Notes for the next phase**
- **PATH:** winget added Deno and ffmpeg to the *user* PATH as package folders
  (`%LOCALAPPDATA%\Microsoft\WinGet\Packages\DenoLand.Deno_…` and
  `…\Gyan.FFmpeg_…\ffmpeg-9.1-full_build\bin`). Shells and apps started before the install don't see
  them yet; restart the Claude desktop app (or the terminal) before Phase 1.
- **Windows dev environment quirk:** inside the Claude desktop app, uv-managed Pythons installed under
  `%APPDATA%` get a broken minor-version junction (the app keeps its own private copy of AppData).
  Python 3.14 is therefore installed with `UV_PYTHON_INSTALL_DIR=%USERPROFILE%\.local\share\uv\python`.
  The existing `.venv` works anywhere; if it ever has to be recreated from inside the app, set that
  variable first.
- Phase 1 needs Deno on `PATH` for live YouTube probes; fixture-based tests don't.
