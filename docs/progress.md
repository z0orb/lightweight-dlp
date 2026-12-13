# Progress

One phase = one session. Update this file at the end of every phase.

Phases run in two tracks (ADR-0010). The **local track** (0–7) is done now, in order; the tool runs in
Docker Desktop on the owner's PC at `http://127.0.0.1:8000`. The **VPS track** (8–9) runs when the
VPS is bought, any time after Phase 4.

| Phase | Title | Track | Status | Tag |
|---|---|---|---|---|
| 0 | Foundation & specs | Local | **Done** | — |
| 1 | Link cleanup & probe API | Local | **Done** | — |
| 2 | Job engine, progress streaming & file delivery | Local | **Done** | — |
| 3 | Primary-flow UI (MVP) | Local | **Done** | `v0.1.0` |
| 4 | Container & local deployment | Local | **Done** | `v0.2.0` |
| 5 | YouTube resilience & yt-dlp maintenance | Local | **Done** | — |
| 6 | Advanced options (full yt-dlp coverage) | Local | **Done** | — |
| 7 | Playlists, multi-file delivery & polish | Local | **Done** | `v1.0.0` |
| 8 | Access control & hardening | VPS | Waiting for VPS | — |
| 9 | VPS deployment | VPS | Waiting for VPS | next minor |

## Starting a phase session

Open a session with `lightweight-dlp/` as the working directory and prompt:

> Implement Phase N per docs/spec/phases/phase-N.md

## Log

### Phase 7 — Playlists, multi-file delivery & polish (2026-12-13)

**Acceptance**
- [x] A 100-item playlist lists in < 5 s: **1.84–2.20 s** in the container (6 runs, one 6.6 s);
      natively 2.2–2.9 s, with outliers from YouTube stalling its page (7.6 s, 9.8 s with yt-dlp's
      own retry; the very first listing of the session took 29 s). The list is flat: yt-dlp reads
      only the playlist, not its items.
- [x] Folder delivery in Chromium: live in the built-in browser with `showDirectoryPicker`
      replaced by an OPFS folder (the pane has no picker): items 13–15 of the list, 13 and 15 saved
      (`013 - … .opus`, 3.6 + 3.1 MB), 14 failed. Server disk use in the container, sampled every
      100 ms during 5-item runs: **22.9 / 24.4 MB** peak with 9–10 MB items. Offline: never more
      than 2 item folders; with nobody fetching, the worker stops after 2 finished items.
- [x] ZIP fallback: the built-in browser (no folder picker) took the fallback live — the browser's
      download started at the click and the job was `delivered` when the ZIP ended. A live ZIP
      fetched through the API (items 16–17, 10.2 MB, first bytes after 16 s) passed `zipfile`'s
      `testzip()` and extracted with Windows' `tar`; stored entries, data descriptors. **Firefox
      itself isn't installed** (as in Phase 3) — left to the owner.
- [x] A failing item is reported and the others still download: live, item 14 of the list is a
      private video (YouTube shows only its id) → "This video is private." and the run went on;
      offline, a feed entry pointing at a missing file. If every item fails: `playlist_failed`.
- [x] Every NFR budget re-measured (`docs/perf.md` → Phase 7): idle after a probe **74.8–75.2 MB**
      (≤ 80), single job peak **155 MB**, playlist peak **296–299 MB** (≤ 300, after the fix
      below), endpoint p95 ≤ 6.2 ms, cached probe ≤ 19 ms, first load **25.5 KB** (≤ 30).
      NFR-U1–U4 rechecked: the primary flow is unchanged (paste + Download), one primary button per
      state, native checkboxes/range, Lighthouse accessibility 100, 360 px checked.
- [x] Lighthouse 13.8.0: performance **99–100**, accessibility **100**, best practices 100 on the
      empty page (mobile and desktop), a ready video and a ready 100-item playlist.
- [x] `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` — 829 passed (+ 18
      integration, 5 of them new).

**Deviations from the spec** (written back into `01-architecture.md`, `02-api.md`, `03-ux.md`,
`04-security.md`, `05-ops.md`, `phase-7.md`; ADR-0012 is new)
- **Our own item loop instead of yt-dlp's playlist loop + `ignoreerrors`.** The worker runs each
  selected item like a job from a link, in its own folder (`item-00003`), and reports per-item
  states. Errors are per item by construction; every More option applies per item.
- **"About one item" = the item downloading + at most one finished item** waiting for the browser;
  the worker waits (polling the folders) before the next. Nobody fetching for `JOB_TTL_MIN` ends
  the job with `expired`.
- **Item delivery deletes on the last byte** (no confirmation request from the page); a folder
  run creates a subfolder named after the playlist; the ZIP has no folders.
- **Caps:** 1000 items listed and downloadable, mixes 50 (YouTube's run on for ~300); the response
  has the first 200 items plus every duration. A mix is listed as `watch?v=<seed>&list=RD…`
  (YouTube calls `/playlist?list=RD…` unviewable).
- **Generic options:** `a:best:orig` (new, best original audio per item; no cover art guess: its
  extension is known only once the item is extracted), the conversions, and heights 2160–360.
  Sizes from per-row `kbps` × the selection's known durations.
- **Deno memory (ADR-0012):** the first playlist run peaked at 444 MB because every item's
  extraction runs Deno over YouTube's whole player (~370 MB). yt-dlp's preprocessed-player cache
  (off upstream) is turned on and pruned to two players by the janitor: later solves 127 MB, ~3 s.
  Plus `malloc_trim(0)` after extractions, a gc pass between items, and a socket healthcheck
  (8 MB instead of 14). Probes got ~3 s faster as a side effect.
- `playlist_unsupported` remains for `url` jobs with a playlist link (and a playlist item that is
  itself a playlist, e.g. search results); new codes `playlist_failed`, `zip_busy`.
- **Recent downloads** live in the page (`ldlp:recent`); `playlist.js` loads with the first
  playlist and isn't part of the first load.

**Notes for the next phase (VPS track, 8–9)**
- On the VPS, measure Deno again: the first solve per player version (~370 MB) is the largest
  moment; a probe at the same time as a playlist item could approach the 512 MB limit.
- The ZIP stream holds a connection open for the whole playlist; Caddy must not buffer it
  (`flush_interval -1`) or time it out. Item fetches and the ZIP need the session cookie.
- Firefox's ZIP fallback and Thorium's real folder picker are still to be tried by hand.

### Phase 6 — Advanced options (full yt-dlp coverage) (2026-12-13)

**Acceptance**
- [x] The catalog lists every option of yt-dlp's parser: **323 = 323** (292 in 16 groups + 31
      deprecated spellings in a last group), for 2026.12.06 (venv) and 2026.12.12 (container,
      updated in the app). 57 denied, each shown disabled with its reason ("Turned off here: …").
      Contract test compares the flags with the parser's own tables.
- [x] Search over the full catalog: ≤ 2.5 ms per search including the browser's re-layout
      (27 searches in the built-in browser, all 323 rows shown again included; the filter alone
      ≤ 0.6 ms). Off-screen rows use `content-visibility: auto` (without it, showing all rows
      again took ~20 ms).
- [x] Tags and cover art: offline integration tests read them back with mutagen (MP3: title,
      artist, APIC cover, chapters; FLAC: tags + picture; off when asked). Trim: offline 2–5 s →
      3.0 s; live 30–60 s → **30.00 s** (MP3 and the original Opus). SponsorBlock: offline the
      segment is cut (10 s → 7 s); live on `pVzRTmdd9j0` the two segments (83.3 s) were removed
      exactly (315.8 → 232.5 s). Also live: split by chapters → ZIP of 4 tracks without the whole
      file; subtitles in an MP4 (`mov_text`, eng) and as files (`.en.srt` + `.mkv` in a ZIP).
- [x] `--exec "rm -rf /"` → "Runs commands on the server."; `-o /etc/x` → "Use a file name, not a
      path: …"; `--audio-quality 0` accepted (unit tests, the API in the container, the dialog in
      the browser). A job with a denied flag is refused with `422 invalid_option` naming the flag.
- [x] First load 22.8 KB of 30 (`more.js` 2.6 KB is in it); `options.js` and the catalog (18 KB
      gzipped) load only when the dialog opens.
- [x] Presets save and restore (dialog: save "FLAC + chapters" → Reset → Load brings back the chip,
      the raw flags and the override switch; stored in `localStorage["ldlp:presets"]`).
- [x] `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` — 786 passed (+ 13
      integration, 9 of them new).
- Checked in the built-in browser at desktop and 360 px, dark and light; the container rebuilt with
  Phase 6: idle after a probe **68.0 MB**, job peak 159.8–175.8 MB; opening the dialog adds
  0.5 MB (`docs/perf.md` → Phase 6).

**Deviations from the spec** (written back into `01-architecture.md`, `02-api.md`, `03-ux.md`,
`04-security.md`, `05-ops.md`, `phase-6.md`, ADR-0008)
- **Guard in its own module** (`ytdlp/guard.py`) with a first pass through yt-dlp's parser whose
  options are wrapped: a denied option is refused *before* it runs (`--version` would exit,
  `--config-locations` would read a file during `parse_options`). Denied by `dest`, so every
  spelling and abbreviation is covered.
- **Deny-list grew** beyond the spec's: `--use-postprocessor` (can load `Exec`), `--downloader`,
  `--downloader-args`, `--postprocessor-args` (raw ffmpeg arguments read/write any file),
  `--js-runtimes`, `--remote-components`, `--enable-file-urls`, `--client-certificate*`,
  `--write-pages`/`--load-pages`, `--proxy` (decided here, see Phase 5's note: the probe's stream
  links only work from the address that fetched them, so the proxy stays in Settings), the
  list/help/version options, `--no-windows-filenames`. Flags that would download nothing
  (`--simulate`, `-O`, `--skip-download`) are refused after parsing.
- **Catalog not cached on disk**: built in memory on first request (~8 ms); `dump-options` writes a
  file on request. `ETag` revalidation (`no-cache`) instead of long `max-age`: an in-app update
  changes the catalog under the same URL.
- **Trim cuts the downloaded file** (ModifyChapters `remove_ranges`, stream copy) instead of
  `download_ranges`: live, `--download-sections` with copy came back 40 s for a 30 s trim (ffmpeg
  starts at the remote stream's previous seek point) and took 130 s; the local cut is exact and
  took 6 s. The raw `--download-sections` flag stays available and replaces Trim.
- **Several files → one ZIP** built by the worker (stored, parts deleted after packing): split by
  chapters, subtitle files and flags that keep extra files. Known before the job starts, so the save
  dialog suggests `.zip`. "Split by chapters" drops the whole file once the chapters exist
  (yt-dlp's CLI keeps it). Phase 7's playlist ZIP is streamed instead.
- **Cover art & tags per type** (audio on, video off by default, both remembered); subtitles take
  YouTube's automatic captions when nobody uploaded any; subtitle files are converted to SRT.
- Extras: probe `meta.artist`/`meta.track` (for the "Artist - Title" save name); the Download
  size scales with a trim; the More options summary counts what's on; with the user's `-v` the job
  log shows yt-dlp's debug lines; postprocessors that run before the download (SponsorBlock…) no
  longer move a job to "processing" early.

**Notes for the next phase**
- Playlists (Phase 7): `params.is_multi_file` / `download._pack` pack one job's files; a playlist
  should stream its ZIP (`/api/jobs/{id}/zip`) instead, so disk use stays at one item. `outputs()`
  already lists a job folder's files recursively.
- `options.split_chapters`, `subs_mode == "file"` and `user.extra_files` decide the ZIP *before*
  the job runs; a split of a video without chapters still arrives as a ZIP of one file.
- The More options and dialog state is saved with the other preferences when a download starts
  (`ldlp:prefs` → `more`, `adv`); presets live in `ldlp:presets`.
- yt-dlp's SponsorBlock API is `sponsor.ajay.app`; a failure there is only a warning, the download
  continues uncut.

### Phase 5 — YouTube resilience & yt-dlp maintenance (2026-12-13)

**Acceptance**
- [x] Versions are shown (app, yt-dlp with "bundled"/"updated in the app", ffmpeg, Deno, Python).
      In the local container, from the Settings dialog in the built-in browser: **nightly**
      (2026.12.12.235104) installed with a live pip log, the app restarted by itself and the dialog
      reconnected showing the new version; **back to stable** (2026.12.12) the same way; **Reset to
      bundled version** → 2026.12.06 (bundled), `/data/pylib` gone. No rebuild. Docker recorded
      **exit code 3** for each switch (`docker events … die`); restart policy brought it back.
- [x] Cookies: a JSON export, a space-separated line, an empty/binary/over-1 MB file are rejected
      with the reason ("This looks like a JSON export. …", "Line 2 isn't a cookie: it needs 7 fields
      separated by tabs, it has 1. …"). A valid file: stored `/data/secrets/cookies.txt` mode
      `600`, folder `700`, owner `ldlp`; a probe in the container used it (yt-dlp wrote YouTube's
      session cookies back into it, mode still `600`); a download job ran with it; Delete removes it.
      No endpoint returns the file or a cookie value (checked by test and by `grep` on the live
      answers).
- [x] Proxy: set in the dialog against a logging CONNECT proxy on the compose network; **Test** →
      "The proxy works: YouTube answered in 229 ms"; the probe (`www.youtube.com`) and the
      download (`*.googlevideo.com`) went through it (proxy log); an unreachable proxy → Test
      reports the refused connection and a probe fails with `network`. Unit test: a job's worker
      gets the proxy.
- [x] `pot` profile up: `PO Token Providers: bgutil:http-2.0.2 (external)` in yt-dlp's verbose
      header inside the container; Settings shows the provider address and plugin 2.0.2; probes work.
- [x] Settings: a native modal `<dialog>` (Esc closes, focus stays inside and returns), every
      control a labelled button/input, keyboard-checked; opened from an error it focuses the
      section's control. No inline scripts or styles (`grep`, plus the existing markup test).
      Checked at desktop and 360 px, dark and light.
- [x] `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` — 636 passed
      (+ 6 integration/live deselected).
- Budgets re-measured (`docs/perf.md` → Phase 5): idle after a probe **67.6 MB**, job peak
  **164 MB**; first page load **18.8 KB** compressed (the dialog's 4.6 KB module loads on first open).

**Deviations from the spec** (written back into `01-architecture.md`, `02-api.md`, `03-ux.md`,
`04-security.md`, `05-ops.md`, `phase-5.md`, ADR-0011)
- **Staged switch:** the update installs into `/data/pylib.next` and the next start swaps it in
  (`ldlp/pylib.py`), so the running process never changes the folder it imports from (yt-dlp loads
  extractors lazily). Reset is staged the same way instead of deleting `pylib` at once.
- **Restart without a signal:** the first container test showed exit code **143**: uvicorn re-raises
  a caught SIGTERM after its graceful shutdown. `serve` now runs `uvicorn.Server` itself and the
  updater sets `should_exit`, so the process exits with 3 (`--reload` still uses `uvicorn.run`).
- New setting `LDLP_AUTO_RESTART` (compose: `true`): only then does the app stop itself; dev
  (Windows) asks for a manual restart. While a restart waits for jobs, new jobs get `503 restarting`.
- New endpoint `GET /api/system/ytdlp/update?after=N` (polled log); new error codes `restarting`,
  `update_running`, `update_failed`, `invalid_cookies`, `invalid_proxy`, `setting_locked`.
- pip runs from the image's system Python (uv's venv has no pip) with `--only-binary :all:`,
  `--no-cache-dir`, temp files in `/data/cache/pip-tmp` (`/tmp` is a 64 MB tmpfs that counts as
  memory). The result is imported in a clean interpreter before it's accepted.
- **Nightly versions:** an installed nightly reports `2026.12.12.235104` (no `.dev0`), so versions
  are compared numerically and the running channel comes from `yt_dlp.version.CHANNEL` (found in
  the container: "update available" was wrongly shown right after installing the nightly).
- Cookies are sent as the raw `PUT` body; the stored file gets the Netscape header if missing.
  `settings.json` is `0600` too (a proxy can carry a password); the API masks the password.
- A proxy or cookies change empties the probe cache (stream links are bound to the requesting IP).
- PO-token plugin outside the venv in `/app/yt-dlp-plugins`, on `sys.path` only with
  `LDLP_POT_PROVIDER_URL`; profile switched on through `deploy/.env` (ADR-0011).
- Extra: a dot on ⚙ Settings when an update is available (the page asks `/api/system` once, 2 s
  after load); errors `bot_check`/`age_restricted` link to Cookies, `geo_blocked` to Proxy.

**Notes for the next phase**
- Option guard (Phase 6): `--cookies` stays denied (the managed file is the only cookies source).
  A `--proxy` in the raw flags would override the Settings proxy for that job; decide there whether
  to allow that.
- `ldlp.ytdlp.update.running()` / `SystemService.versions()` give the yt-dlp version for the option
  catalog's cache key (ETag); after an update the process restarts, so a per-process cache is right.
- The updater's pip installs all of `yt-dlp[default]` into `pylib`, which shadows the venv's copies
  of `websockets`, `requests`, `urllib3`, `certifi` for the whole app (uvicorn imports
  `websockets` too). Worked fine here; keep it in mind if something odd shows up after an update.
- The container currently runs **yt-dlp 2026.12.12 from `/data/pylib`** (left updated on purpose);
  Settings → Reset goes back to the image's 2026.12.06.
- Thorium's real save dialog is still the one manual check left from Phases 3–4.

### Phase 4 — Container & local deployment (2026-12-13)

**Acceptance**
- [x] `docker compose -f deploy/compose.yaml up -d --build` → `healthy`; <http://127.0.0.1:8000>
      serves the tool. `docker port` shows `8000/tcp -> 127.0.0.1:8000`; the PC's LAN address
      (`10.109.224.55:8000`) refuses the connection.
- [~] Primary flow against the container, checked in the built-in browser: `?url=` → probe →
      Download → live progress → **Download complete** (Opus, 1.8 MB) through the download fallback;
      `isSecureContext` is `true` on `http://127.0.0.1:8000`. **Thorium's real save dialog is still
      unchecked** (a native window that can't be driven from here; also open from Phase 3).
- [x] Cancel in the container: worker gone in 0.27 s during a download (twice), worker + ffmpeg in
      0.32 s (MP3) and 0.30 s (FLAC) during conversion; `docker top` afterwards shows only
      `docker-init`, the server, the resource tracker and the forkserver. The POSIX path (SIGTERM to
      the process group) works: workers have their own session, found by session id.
- [x] uid/gid 10001, `ReadonlyRootfs=true` (`touch /x` fails), `CapEff 0`, `NoNewPrivs 1`; job,
      cache and Deno folders work on the volume.
- [~] Restart: killing the server process inside the container → restarted and `healthy` again
      (restart count 1). `docker kill` itself does **not** restart it (see deviations). After a reboot:
      **not checked**, and Docker Desktop's "Start when you sign in" is currently **off**
      (`AutoStart: false`): the owner has to turn it on.
- [x] `docs/perf.md` under `cpus: 1`, `mem_limit: 512m`, 3 runs: idle after one probe **67.9–69.4 MB**
      (≤ 80); job peak **152.6–167.9 MB** (≤ 300), no OOM kills; cold probe 4.5–5.2 s, cached
      3.9–10.7 ms; endpoint p95 3.3–4.4 ms from the host; worker start 0.08–0.15 s; image 699 MB
      unpacked / 267 MB compressed.
- [x] `pylib`: with `/data/pylib` present, the forkserver's `sys_path` starts with `/data/pylib`;
      unit tests show a yt-dlp in `pylib` wins and that importing the entry point doesn't import
      yt-dlp.
- [x] `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` — 528 passed
      (+ 4 integration).
- [x] Merged to `main`, tagged `v0.2.0`.

**Deviations from the spec** (written back into `00-product.md`, `phase-4.md`, `04-security.md`,
`05-ops.md`, ADR-0002)
- **Memory is measured as the cgroup working set** (`anon + kernel + shmem`), not `docker stats` /
  `memory.peak`. Those count page cache: the ffmpeg, ffprobe and Deno binaries are ~460 MB, and on
  a cold host cache `docker stats` showed 202 MiB after one probe (working set 72 MB) while
  `memory.peak` hit the 512 MB limit with no OOM kill. Both are still recorded.
- **Restart check:** `docker kill` is a manual stop, which `unless-stopped` honours by design. The
  criterion now kills the app process inside the container (what a crash, OOM kill or Phase 5's
  post-update exit does).
- The image runs `python -m ldlp serve --loop uvloop --http httptools --no-access-log`, not bare
  uvicorn, so the `pylib` path, logging and the 3 s shutdown bound apply; `serve` got those flags.
- The app is installed non-editable into the venv (no `src/` copy in the runtime image).
- Hardening beyond the spec: `PYTHONSAFEPATH=1` and `WORKDIR /app` (found: `python -m` put the
  working directory `/data` first on `sys.path`, so a file in the volume could shadow a module);
  `HOME` and `DENO_DIR` in the volume; `init: true`; `tmpfs` capped at 64 MB; compose also sets
  `LDLP_SECURE_COOKIES=false` (plain HTTP locally, used from Phase 8).
- ffmpeg is pinned to the **month-end** FFmpeg-Builds release `autobuild-2026-11-29-21-54`
  (N-129398): the project prunes daily builds but keeps month-end ones. Only master builds exist
  for Linux in dated releases. amd64 only.
- New `scripts/measure_container.py` makes the measurement repeatable (Phases 7 and 9).

**Notes for the next phase**
- **A used instance idles at ~125 MB**, not ~69: the forkserver (yt-dlp preloaded, ~35 MB) and the
  resource tracker (~12 MB) start with the first job and stay. Accepted for the 0.1 s worker start
  (importing yt-dlp takes 1.3–2.3 s under 1 CPU); ADR-0002 has the fallback.
- **Phase 5 updater:** install into `<data>/pylib`, then exit the server process (e.g. `SIGTERM`
  to itself): `restart: unless-stopped` brings it back with the new yt-dlp. Restarting must also
  restart the forkserver, which it does, since it's a child of the server. Verified: `pylib`
  reaches the forkserver.
- On shutdown with an open progress stream, uvicorn logs a `CancelledError` traceback ("timeout
  graceful shutdown exceeded"). Harmless (stop takes 3.9 s), but noisy.
- The UI over the container used the fallback path; the real save dialog in Thorium is the one
  thing left from Phases 3 and 4.
- `/data/cache/deno` stays tiny (~180 KB): yt-dlp-ejs still caches nothing between probes, so a
  cold probe in the container is ~4.5–5 s, as on Windows. Player-client tuning belongs to Phase 5.
- Building: the first build pulls ~270 MB; code-only rebuilds take seconds (dependency layer cached).

### Phase 3 — Primary-flow UI (MVP) (2026-12-13)

**Acceptance**
- [~] Chromium flow, checked in the built-in browser (Chromium 156 / Electron) at `localhost:8000`:
      `?url=…FUyIG3jXTwg&list=RDFUyIG3jXTwg&index=3` → "Cleaned: `youtube.com/watch?v=FUyIG3jXTwg`
      (removed playlist & tracking parts)" → Audio, Opus 124 kbps preselected with "★ Best quality" →
      Download → stepper (Getting info ✓ · Downloading · Converting · Saving), bar, live log →
      green **Download complete**. The built-in browser has no `showSaveFilePicker`, so the picker
      path ran against a stand-in that returns an OPFS file handle: the job's MP3 (4,823,202 bytes,
      `ID3` header) was streamed into the chosen file, then the page sent `DELETE`. **Not yet seen
      with Thorium's real save dialog** (a native dialog that can't be driven from here).
- [~] Fallback (no File System Access API): the same flow in the built-in browser ran through
      `<a download>` and finished on the `delivered` event (Opus, and a 1080p MP4 merge). Firefox
      isn't installed on this PC, so Firefox itself is unchecked; it takes this code path.
- [x] Defaults: paste (or `?url=` / Enter) + Download, plus the save dialog. With the stand-in,
      Enter on a format row starts the download too.
- [x] Save dialog cancelled (`AbortError`) → Ready, no error, no job created, focus on Download.
- [x] `scripts/check_budget.py`: **17.5 KB** compressed (gzip -6) for HTML + CSS + JS + sprite +
      favicon, budget 30 KB; a unit test runs it. External requests on the page: `i.ytimg.com` only.
- [x] Keyboard: type link + Enter → focus on the preselected row → arrows → Enter → focus on Cancel →
      Esc asks "Cancel this download?" → back to Ready; Done focuses "Download another"; errors focus
      "Try again". Focus ring 2 px accent everywhere. AA contrast: a unit test checks every token
      pair in both themes (found the light warning colour at 4.1:1; now `#966000`).
- [x] 360 px: no horizontal scrolling (`scrollWidth` 360), audio, video and WebM views checked, dark
      and light.
- [x] Errors: "hello there" → "That doesn't look like a link." (`invalid_url`); a missing video →
      "This video isn't available." (`unavailable`); Details opens itself, Copy log next to Try again.
- [x] `?url=` probes on load and is removed from the address bar; the bookmarklet in the footer is
      `javascript:location.href='http://localhost:8000/?url='+encodeURIComponent(location.href)`
      (origin from the page).
- [x] Screenshots in the built-in browser at desktop (dark) and 360 px (dark and light).
- [x] Safety baseline (`tests/unit/test_security.py`, 35 tests, and against the live server):
      `POST /api/jobs` with `Origin: https://evil.example` → 403, `Host: evil.example` → 400,
      form-encoded `POST /api/probe` → 415.
- [x] `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` — 518 passed
      (+ 4 integration).
- [x] Merged to `main`, tagged `v0.1.0`.

**Deviations from the spec** (written back into `01-architecture.md`, `02-api.md`, `03-ux.md`,
`04-security.md`)
- Assets live under `/assets/<version>/…` with **one hash over the whole set** instead of one per
  file: the ES modules import each other by relative path (`./api.js`), and an import map would
  need an inline script (CSP). The icon sprite is inlined into the page (no extra request);
  everything is gzipped in memory at startup.
- New error codes `bad_host` (400), `forbidden_origin` (403), `unsupported_media_type` (415). A
  state-changing request with neither `Origin` nor `Referer` is refused; `localhost` and
  `127.0.0.1` count as different origins.
- Tests talk to the app through `conftest.local_client` (allowed Host + matching Origin).
- Light `--warning` is `#966000` (the spec's `#a86b00` missed AA).
- Preferences are saved when a download starts (type, audio kind or container), not on each click.
- The stepper shows "Converting" for every option except `v:best:*` (audio always gets tags and
  cover art, video is merged); the live label below it says what really happens.
- Also in this phase: `serve` configures the `ldlp.*` loggers (`LDLP_LOG_LEVEL`), stops waiting for
  open event streams after 3 s on shutdown (uvicorn otherwise waits forever, which also blocked
  `--reload`), and `--reload` watches the frontend files. The job log no longer shows the absolute
  job folder when the data dir is relative.

**Notes for the next phase**
- Check the real save dialog in Thorium (and Firefox, if installed) once at
  `http://127.0.0.1:8000`; nothing else in the flow depends on it.
- Container stop: `timeout_graceful_shutdown=3` means `docker stop` ends within its 10 s default
  even with an open progress stream.
- In the container the page is still served by the app itself (no Caddy locally), gzip included.
- `--reload` on Windows sometimes misses a quick series of edits; restart the dev server if the
  asset version in the page doesn't change.
- `/favicon.ico` 404s once per visit in some browsers (the page declares `favicon.svg`); harmless.

### Phase 2 — Job engine, progress streaming & file delivery (2026-12-12)

**Acceptance**
- [x] Offline integration test (`uv run pytest -m integration`, `tests/integration/test_jobs_offline.py`):
      ffmpeg makes a 5 s tone (`Tönë 5s.wav`), a local `http.server` serves it, and an `a:mp3:320`
      job runs through yt-dlp's generic extractor. SSE yields `queued → downloading → processing →
      ready`; the file is a valid MP3 (ffprobe: mp3, 320 kb/s, 5.0 s, ID3 tags) with
      `Content-Disposition: attachment; filename="Tone 5s.mp3"; filename*=UTF-8''T%C3%B6n%C3%AB%205s.mp3`;
      `delivered` follows on the same stream; the janitor removes the folder after the (shortened)
      grace period.
- [x] Cancel on native Windows: during a (throttled) download the worker is gone in **0.18–0.24 s**;
      during the MP3 conversion of a 30-minute file the worker **and its `ffmpeg.exe`** are gone in
      **0.25–0.30 s** (3 runs each); no `ffmpeg.exe` left afterwards; state `cancelled`; folder
      removed. The POSIX path (SIGTERM to the process group → SIGKILL after 3 s → SIGKILL for
      stragglers; plain `kill` before the worker's `setsid`) is unit-tested with mocks; the container
      check is Phase 4.
- [x] Worker crash (`os._exit(1)` in a real child process) → job `error` (`internal`, "exit code
      1"); `/healthz` stays OK.
- [x] No second extraction: a unit test with a fake `YoutubeDL` asserts
      `download_with_info_file(<job>/info.json)` and no `extract_info`; the offline and live tests
      count one extraction per video (the probe's) and no "Extracting URL" line in the job log.
- [x] `Last-Event-ID` replays only the newer events; a reconnect after the end gets `204`.
- [x] `MAX_CONCURRENT_JOBS=1`: the second job reports `state: queued, position: 1`
      ("Waiting in line (1 ahead)"), and moves up when a job ahead leaves.
- [x] `params.py` unit tests for every family: `a:orig` (remux, extensions), `a:<codec>` (all 9
      conversions, bitrates equal to the size estimates), `v:<h>:<c>` (MP4/MKV/WebM), `v:best`,
      language fallback, embedding defaults, paths forced into the job folder.
- [x] `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` — 439 passed
      (+ 4 integration, + 2 live).
- Live check (`-m live`, beyond the criteria): FUyIG3jXTwg `a:orig:251` ready in 6.0 s (Opus with
  cover art + tags), `a:mp3:320` in 8.1 s (ID3 APIC + TIT2), `v:144:mp4` in 4.7 s (160 + 140
  merged, H.264 + AAC); one extraction for all three. Each includes ~2.5 s of yt-dlp import in the
  spawned worker (Windows only).

**Deviations from the spec** (written back into `01-architecture.md`, `02-api.md`, ADR-0003)
- `ytdlp/download.py` holds the yt-dlp side of a job (ADR-0009); `jobs/worker.py` is process
  plumbing and imports yt-dlp only inside `main()` (a spawned child can unpickle its spec cheaply;
  the forkserver preloads `ldlp.ytdlp.download`). `web/delivery.py` is the file response.
- An explicit FIFO waiting line instead of `asyncio.Semaphore`: it gives each job its `position`
  and lets a queued job be cancelled.
- The reader thread waits on the pipe **and** the process sentinel. On Windows the server holds a
  duplicate of the worker's pipe handle until the child has unpickled it, so a worker killed while
  starting never sent EOF (found by the queue test, which hung).
- An expired `probe_id` gets `404 probe_expired`; `preparing` is used by jobs from a bare `url`
  (the worker extracts). ADR-0003 has a note.
- Events: `state` on every state change, `stage` when the label changes, `ready`/`delivered`/
  `error`/`cancelled` after their `state`; consecutive `progress` events are kept as one in the
  buffer; the stream ends after the final event and a reconnect then gets `204`.
- New error codes `not_found` (404), `not_ready` (409), `expired` (410).
- File endpoint: whole file only (`Accept-Ranges: none`), `HEAD` doesn't count as delivered, the
  file can be fetched again during the 2-minute grace.
- Embedding defaults: audio on, video off (on request); WAV and WebM never get cover art.
- Output template `%(title,id).120B.%(ext)s`; `suggested_name` is `null` for `url` jobs.
- `DELETE` on a `ready` job discards it as `cancelled`.

**Notes for the next phase**
- UI wiring: `showSaveFilePicker()` → `POST /api/jobs` → `EventSource(events_url)`. Close the
  `EventSource` on `delivered`, `error`, `cancelled` or `state: expired` (the server ends the
  stream; a reconnect gets `204` anyway). `stage.label` is ready-to-show text; `progress.pct: null`
  means an indeterminate bar (all of `processing`).
- Chromium path: `fetch(file_url)` → the server emits `delivered` once it has sent the last byte;
  the page shows "Download complete" when its own write has finished, then sends `DELETE`.
- The save-dialog name comes from the probe (title + option extension); `suggested_name` is only a
  hint and is `null` for `url` jobs.
- The job endpoints have no Host/Origin checks yet: that baseline is Phase 3 scope.
- Native Windows dev: each worker spends ~2.5 s importing yt-dlp (spawn); the Linux forkserver
  avoids it. Measure job start latency in the container in Phase 4.
- yt-dlp's `download_with_info_file` retries once from the page URL when a download from the saved
  info fails (also after an ffmpeg error), shown as a warning in the job log. Revisit in Phase 5 if
  it doubles work on persistent failures.
- The app's own loggers (`ldlp.*`) aren't configured: `serve` sets up only uvicorn's, so the job
  and probe INFO lines (created, worker started, ready, failed) don't show. Wire `LDLP_LOG_LEVEL`
  to the `ldlp` logger (Phase 3 or 4).
- Test helpers: `tests/unit/fake_workers.py` (real child processes without yt-dlp),
  `tests/integration/e2e.py` (real server in a thread + SSE reader), `conftest.pid_alive`.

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
