# Progress

One phase = one session. Update this file at the end of every phase.

Phases run in two tracks (ADR-0010). The **local track** (0–7) is done now, in order; the tool runs in
Docker Desktop on the owner's PC at `http://127.0.0.1:8000`. The **VPS track** (8–9) runs when the
VPS is bought, any time after Phase 4.

| Phase | Title | Track | Status | Tag |
|---|---|---|---|---|
| 0 | Foundation & specs | Local | **Done** | — |
| 1 | Link cleanup & probe API | Local | Next | — |
| 2 | Job engine, progress streaming & file delivery | Local | Not started | — |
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
