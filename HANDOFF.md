# Session handoff log

The baton passed from one Claude session to the next.

- **Start of every session:** read *Current state* and the newest session entry before doing anything else.
- **End of every session** (phase or not, finished or cut short): update *Current state* and add a new
  entry at the top of *Sessions*, using the template at the bottom.

`docs/progress.md` holds the phase status and acceptance records. This file says what each session
did, what it left open, and what the next session needs to know.

---

## Current state

| | |
|---|---|
| Last session | Session 8 — 2026-12-13 (Phase 7, `v1.0.0`) |
| Branch | `main`, clean, pushed to `origin` (`git@github.com:z0orb/lightweight-dlp.git`) with tags `v0.1.0`, `v0.2.0`, `v1.0.0`; `phase/7-playlists` merged (also pushed). Every session ends with a push (CLAUDE.md hard rule 6) |
| Repository | <https://github.com/z0orb/lightweight-dlp> — public, MIT license |
| Phases done | **Local track complete:** Phase 0–7 (`v0.1.0` after 3, `v0.2.0` after 4, **`v1.0.0` after 7**) |
| **Next** | **VPS track, when the VPS is bought:** Phase 8 — Access control & hardening → `docs/spec/phases/phase-8.md`, then Phase 9 (next minor tag). Until then: daily use, and the open checks below |
| How the tool runs | **Daily use: Docker Desktop**, container `lightweight-dlp-ldlp-1` (compose project `lightweight-dlp`), at <http://127.0.0.1:8000>. Start/stop with Docker Desktop's buttons or `docker compose -f deploy/compose.yaml up -d` / `down`. It is running now, **rebuilt with Phase 7**, yt-dlp 2026.12.12 from `/data/pylib` (in-app update; Settings → Reset goes back to the image's 2026.12.06). No cookies, no proxy, `pot` profile off. Dev server (`uv run python -m ldlp serve --reload`) uses the same port: stop the container first |
| Dev environment | Windows 11, uv 0.13.13, Python 3.14.10 (uv-managed, outside AppData), Deno 2.9.9, ffmpeg 9.1 (both on PATH), yt-dlp 2026.12.06, Docker Desktop 29.10.1 (WSL2, cgroup v2), Thorium installed, Firefox not installed |
| Open checks | (1) Thorium's real save dialog and **folder picker** against the container (single file, `.zip`, a playlist). (2) A playlist's ZIP in **Firefox** (not installed). (3) Docker Desktop "Start when you sign in" is **off**: the owner turns it on, then the reboot check. (4) Real cookies from a throwaway account (age-restricted video). See Session 8 → Left open |
| Blockers | None |

---

## Sessions (newest first)

### Session 8 — 2026-12-13 — Phase 7 (playlists, multi-file delivery & polish, `v1.0.0`)

**Goal:** implement Phase 7 per `docs/spec/phases/phase-7.md`: playlist listing and downloads with
per-item progress, folder delivery (Chromium) and a streamed ZIP (fallback), recent downloads, and
the final measurement of every budget plus Lighthouse. Tag `v1.0.0`.

**What was done**
1. **Built on `phase/7-playlists`**, merged with `--no-ff`, tagged **`v1.0.0`**:
   - Probe: `NormalizedUrl.playlist_url` (a mix keeps `watch?v=<seed>&list=RD…`), `"playlist":
     true` in `POST /api/probe`, flat listing capped at 1000 (mix 50), compact cached entries,
     `kind: "playlist"` responses with the first 200 items, every duration and generic options
     (`a:best:orig` is new; each row has `kbps` for size estimates).
   - Jobs: `options.items`; a playlist job writes `playlist.json`; the worker's
     `download.run_playlist` runs each item like a URL job in `item-NNNNN/`, waits while more than
     one finished item waits for the browser, and reports `item` messages; failing items don't stop
     the rest; none succeeded → `playlist_failed`. Default names `NN - title.ext`.
   - API: `GET /api/jobs/{id}/items/{n}/file` (deletes the item's folder on the last byte) and
     `GET /api/jobs/{id}/zip` (`web/zipstream.py`: stored ZIP written by `zipfile` into an
     unseekable sink, streamed while items arrive). New `item` event, snapshot `items`.
   - UI: `playlist.js` (lazy, 5 KB gz): checkboxes + range, selection-sized estimates, folder picker
     at the click (subfolder named after the playlist) or the ZIP download, per-item status list,
     failures listed at the end. "Part of a playlist — Download playlist instead" under videos.
     Recent downloads (last 10, `ldlp:recent`) on the empty page.
2. **Found and fixed by measuring:** a playlist job peaked at **444 MB** (512 limit) because each
   item runs Deno over YouTube's whole player (~370 MB). ADR-0012 turns on yt-dlp's cache of the
   preprocessed player (pruned to two by the janitor): Deno 127 MB, solves ~3 s, probes ~3 s faster.
   Plus `malloc_trim` after extractions, gc between items, a socket healthcheck: **296–299 MB**.
3. **Fixed live:** with a relative data folder (dev server) the item cleanup deleted the finished
   file itself (relative vs absolute path) and the error ended the whole playlist.
4. **Verified:** live folder run (built-in browser, picker → OPFS) with a private video failing;
   live ZIP checked with `zipfile` and Windows `tar`; container budgets (`docs/perf.md` → Phase 7);
   Lighthouse 13.8.0 on Thorium: performance 99–100, accessibility 100, best practices 100;
   desktop and 360 px; README screenshots via headless Thorium.
5. **Tests:** 829 unit (43 new) + 18 integration (5 new: an RSS feed served locally is the playlist).

**Commits:** `9b8c036` feat(probe): add fast playlist listing · `c66027f` feat(jobs): download
playlist items with per-item events · `344ab40` feat(api): add per-item file and zip delivery ·
`4ffc99f` test(jobs): check playlist folder and zip delivery offline · `a057057` fix(jobs): keep a
playlist item's file when its folder path is relative · `fe8042f` feat(ui): add playlist view,
folder delivery and recent downloads · `f9360c5` perf(ytdlp): cache youtube's preprocessed player
for deno · `bcb7573` perf: measure playlist runs in the container · `0c57842` perf(ytdlp): give
freed memory back after each extraction · `b92c6a3` build(deploy): check health with a bare socket
· `20631bb` fix(ui): keep the playlist item status readable · `b4ea75d` docs(spec): record
playlists, item delivery and the zip stream · `236426b` perf: record phase 7 memory, latency and
lighthouse results · `d64bd4a` docs: add screenshots and describe playlists in the readme ·
`f7e03fd` docs: record phase 7 results · `a15397b` merge · tag `v1.0.0` · plus this handoff commit.

**Decisions by the user:** none. (Decided in the build, recorded in `docs/progress.md`: own item
loop instead of `ignoreerrors`; "about one item" = downloading + one waiting; folder runs make a
subfolder; caps 1000 / mix 50; ADR-0012.)

**Gotchas found**
- **Deno needs ~370 MB per YouTube challenge solve** without the preprocessed-player cache, and
  fails with a V8 heap cap of 128 MB or less. Earlier phases never saw it: single jobs reuse the
  probe's info, and memory was measured after probes, not during. An empty `DENO_V8_FLAGS=""`
  breaks Deno outright.
- **yt-dlp reports finished files with absolute paths**; compare resolved paths when the job
  folder may be relative.
- glibc keeps large freed blocks: the server stayed ~10 MB bigger after loading the 4.9 MB cached
  player; `malloc_trim(0)` returns it (`MALLOC_MMAP_THRESHOLD_` works too).
- YouTube's `/playlist?list=RD…` is "unviewable": mixes need the seed video; yt-dlp pages a mix to
  ~300 items. A private video in a playlist comes back flat with only its id.
- `replaceChildren(null)` inserts the text "null" (unlike the page's `h()` helper).
- The read-only container rejects `docker cp`; pipe scripts with `docker exec -i … python -`.
- The dev server's `--reload` missed asset edits again, and once reloaded mid-run (killing a
  playlist job) after an edit; restart the preview instead.
- Node 26 has a global `WebSocket`: headless Thorium can be driven over CDP without packages
  (screenshots); Lighthouse via `npm install lighthouse` in a scratch folder + `CHROME_PATH`.

**Left open**
- **Thorium by hand** (from Phases 3–6, now with playlists): open <http://127.0.0.1:8000> in
  Thorium; a single download should open the save dialog at once; a playlist (e.g. paste
  `https://www.youtube.com/playlist?list=PLHg022HMFzFCJNn0WN7UM0_0uY109bcv2`, range `1-3`) should
  open the folder picker and fill a folder named after the playlist item by item.
- **Firefox:** not installed; the ZIP fallback ran in the built-in browser and through the API.
- **Docker Desktop autostart** is still off (owner's setting), so the reboot check is open too.
- Real cookies from a throwaway account weren't tried; age-restricted videos are untested end to end.
- `pyproject.toml` still says version `0.0.1` (the tags never bumped it; Settings shows it). Bump
  it if the owner wants the app to report `1.0.0`.
- The built-in browser pane may hold test downloads (a playlist ZIP behind a save prompt, Deadfire
  Shanties files from earlier sessions); they can be deleted.
- Not done: nothing else in Phase 7's scope.

**Next session:** the local track is complete. When the VPS is bought, open a session in
`C:\Projects\Lightweight-dlp\lightweight-dlp` and prompt *"Implement Phase 8 per
docs/spec/phases/phase-8.md"*; read the Phase 7 notes in `docs/progress.md` first (Deno's memory on
the VPS, the ZIP stream through Caddy). Until then, sessions are fixes and the open checks above.

### Session 7 — 2026-12-13 — Phase 6 (advanced options, full yt-dlp coverage)

**Goal:** implement Phase 6 per `docs/spec/phases/phase-6.md`: the option catalog, the option guard,
curated More options and the searchable "All yt-dlp options" dialog with presets.

**What was done**
1. **Built on `phase/6-advanced`**, merged with `--no-ff` (no tag; `v1.0.0` comes after 7):
   - `ytdlp/guard.py`: two-pass check of user flags. Pass 1 runs yt-dlp's parser with every option
     wrapped, so a denied one (by `dest`) is refused before it does anything; output templates must
     stay in the job folder. Pass 2 `parse_options()` → params that differ from the defaults.
   - `ytdlp/catalog.py` (323 options, 57 denied, ~18 KB gz, in memory) + `python -m ldlp
     dump-options`; `web/options.py`: `GET /api/options/catalog` (ETag, 304),
     `POST /api/options/validate` (errors, notes, `changes_format`, `ext`, `extra_files`).
   - `params.py`: `JobOptions` gains `trim_*`, `sponsorblock`, `filename_tpl`, `subs_*`,
     `split_chapters`, `argv`, `override_format`; More options → yt-dlp params/PPs; the user's flags
     merged (server keys never, format only with override, cuts combined); PPs in yt-dlp's CLI order.
   - `download.py`: several files → one stored ZIP; whole file dropped after a chapter split;
     verbose flag forwards debug lines; PPs before the download don't start "processing".
   - UI: `more.js` (More options, first load) and `options.js` (dialog, lazy): chips, typed inputs,
     shell-split raw flags checked live, override switch, presets, Reset.
2. **Fix found live:** Trim through `download_ranges` came back 40 s for a 30 s cut (ffmpeg copy from
   the remote stream starts at its previous seek point) and took 130 s; now cut locally with
   ModifyChapters `remove_ranges`: exact (30.00 s) and 6 s.
3. **Verified:** offline integration tests (tags/cover via mutagen, trim, SponsorBlock cut, split →
   ZIP, file names, flags, override); live on YouTube (trim, SponsorBlock 83.3 s removed exactly,
   split into 4 tracks, subtitles embedded and as SRT files); the dialog in the built-in browser
   at desktop/360 px, dark/light (search ≤ 2.5 ms incl. layout, presets round trip); the container
   rebuilt: idle 68.0 MB, job peak ≤ 176 MB, dialog +0.5 MB; first load 22.8 KB.
4. **Tests:** 786 unit (150 new) + 13 integration (9 new).

**Commits:** `e062275` feat(ytdlp): enforce option deny-list before yt-dlp parses user flags ·
`3d35b9e` feat(ytdlp): generate option catalog from yt-dlp parser · `428de72` feat(api): add option
catalog and validate endpoints · `b632318` feat(jobs): apply more options and checked user flags to
downloads · `6a76d28` feat(ui): add curated more-options section · `9ad255c` feat(ui): add
searchable all-options dialog with presets · `a91cb9a` test(jobs): check tags, cover art, trim and
zip output offline · `257896a` fix(jobs): cut trims from the downloaded file so they are exact ·
`888e9ad` docs(spec): record option guard, catalog and more options from phase 6 · `ea0827f` perf:
record memory and search timings with advanced options · `68412cf` docs: describe more options and
the yt-dlp option dialog in the readme · `6eac635` docs: record phase 6 results · `898da63` merge ·
plus this handoff commit.

**Decisions by the user:** none. (Decided in the build, recorded in `docs/progress.md`: `--proxy`
stays denied in flags; several files arrive as one ZIP; "Split by chapters" keeps only the tracks.)

**Gotchas found**
- **`parse_options` reads `--config-locations` files and `--version`/`-h` exit while parsing**, so a
  deny check after parsing is too late. The guard wraps each `Option.process` of its own parser.
- **`--download-sections` with stream copy isn't exact** on YouTube (DASH WebM/M4A): up to ~10 s
  early. Local cutting with ModifyChapters is exact for audio.
- yt-dlp's parser raises `OptParseError` (its `error()` is overridden), not `SystemExit`.
- `--audio-quality 0` alone changes nothing (only with `-x`); `--embed-subs` + `--write-subs` keeps
  the subtitle files (extra files → ZIP), `--embed-subs` alone doesn't.
- Output templates: field values and `|fallback` texts are sanitized by yt-dlp (`/` → `⧸`); only the
  literal template text can escape the folder.
- Showing all 323 catalog rows again cost ~20 ms of layout; `content-visibility: auto` → ≤ 2.5 ms.
- The dev server's `--reload` again missed edits (Windows); restarting the preview fixed it. The
  in-app browser's network dropped once mid-session (DNS timeouts); a retry later worked.
- A `cat > file` without a heredoc in Git Bash waits on stdin forever (cost one 2-minute hang).

**Left open**
- **Thorium save dialog** (from Phases 3–4), now also with a `.zip` result: open
  <http://127.0.0.1:8000> in Thorium, turn on "Split by chapters" on a video with chapters, press
  Download: the save dialog should suggest `<title>.zip`.
- **Docker Desktop autostart** is still off (owner's setting), so the reboot check is open too.
- Real cookies from a throwaway account weren't tried; age-restricted videos are untested end to end.
- The built-in browser pane saved the test downloads (Deadfire Shanties MP3s); they can be deleted.
- Not done: nothing else in Phase 6's scope.

**Next session:** open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp` and prompt
*"Implement Phase 7 per docs/spec/phases/phase-7.md"*. Read the Phase 6 notes in `docs/progress.md`
first (one job's ZIP vs. the playlist's streamed ZIP, `outputs()`, preferences keys).

### Session 6 — 2026-12-13 — Phase 5 (YouTube resilience & yt-dlp maintenance)

**Goal:** implement Phase 5 per `docs/spec/phases/phase-5.md`: a Settings dialog with versions,
in-app yt-dlp updates (stable/nightly, reset), cookies, proxy, and an optional PO-token provider.

**What was done**
1. **Built on `phase/5-resilience`**, merged with `--no-ff` (no tag; next is `v1.0.0` after 7):
   - `usersettings.py` (`settings.json`, 0600, env wins), `system.py` (SystemService: versions,
     daily PyPI check, updater run + restart, cookies, proxy), `web/system.py` (8 routes),
     `pylib.py` (staged `pylib.next` / reset marker, applied at startup), `restart.py` (exit 3).
   - `ytdlp/update.py` (version keys, PyPI, pip command, staged-version check), `ytdlp/cookies.py`
     (Netscape validation + yt-dlp jar load, 0600/0700), `ytdlp/proxy.py` (check, mask, test via
     yt-dlp's networking); `base.py` adds the PO-token `extractor_args`.
   - `__main__.py`: applies a staged update, adds the plugin folder with `LDLP_POT_PROVIDER_URL`,
     runs `uvicorn.Server` itself and returns 3 after an update. New `LDLP_AUTO_RESTART`.
   - UI: ⚙ Settings button (+ dot when an update is out), `static/js/settings.js` (lazy-loaded
     modal dialog), error buttons "Open cookie/proxy settings".
   - Deploy: plugin wheel (SHA-256 pinned) unpacked to `/app/yt-dlp-plugins`, compose
     `LDLP_AUTO_RESTART=true`, `pot-provider` service in profile `pot`, `deploy/.env.example`.
   - ADR-0011 (PO-token plugin); specs 01–05 and `phase-5.md` updated; `docs/perf.md` Phase 5.
2. **Verified in the container** (built-in browser + API): nightly → stable → reset → stable, live
   log, automatic restart, exit code 3; cookies rejected/accepted/used/deleted, mode 600; proxy
   applied to probe and download (logging test proxy), Test ok/fail; `pot` profile → verbose log
   lists `bgutil:http-2.0.2 (external)`; dialog at desktop and 360 px, dark and light, keyboard.
3. **Tests:** 636 unit (108 new) + 4 integration. Budgets: idle 67.6 MB, job peak 164 MB, first
   load 18.8 KB.

**Commits:** `356b42f` feat(ytdlp): add version check and staged installs for yt-dlp updates ·
`f40835f` feat(ytdlp): add managed cookies file · `ca3ab42` feat(ytdlp): add proxy check and
po-token extractor args · `5383776` feat(core): apply staged yt-dlp updates at startup and exit 3
to restart · `092bf65` feat(api): add system info, settings, cookies and updater endpoints ·
`712cbff` feat(ui): add settings dialog and links from errors · `b80b3af` build(deploy): add
po-token plugin and optional provider profile · `35f6be1` fix(ytdlp): compare nightly versions
without the dev suffix · `b0233ba` fix(core): exit with code 3 after an update instead of dying by
sigterm · `24538ef` docs(spec): record settings and updater details from phase 5 · `7936aef` perf:
record memory after the in-app yt-dlp update · `5f94174` docs: describe updates, cookies and proxy
in the readme · `9081880` docs: record phase 5 results · `db6a35e` merge · plus this handoff commit.

**Decisions by the user:** none.

**Gotchas found**
- **uvicorn re-raises a caught SIGTERM** after its graceful shutdown, so a self-sent signal ends the
  process with 143, never with the app's own exit code. Stop it through `Server.should_exit`.
- **An installed nightly reports `2026.12.12.235104`**, PyPI lists `2026.12.12.235104.dev0`:
  compare numerically; the channel is `yt_dlp.version.CHANNEL`.
- uv's venv has **no pip**; the image's (and uv-managed Windows) base interpreter has pip 26.3.
  `sys._base_executable` finds it.
- `/tmp` is a 64 MB tmpfs that counts as memory: pip's `TMPDIR` points into the volume.
- yt-dlp writes refreshed cookies back into the cookies file after every run (mode is kept).
- `docker events --since … --until 0s --filter event=die --format '{{index .Actor.Attributes
  "exitCode"}}'` shows past exit codes; `.State.ExitCode` only the current run's.
- A compose service in a profile isn't stopped by `up -d` without the profile:
  `docker compose -f deploy/compose.yaml --profile pot rm -sf pot-provider`.
- The PyPI project JSON for yt-dlp is ~1.3 MB (280 KB gzipped); fetched at most daily.

**Left open**
- **Thorium save dialog** (from Phases 3–4): open <http://127.0.0.1:8000> in Thorium, paste a link,
  press Download; the save dialog should appear at once.
- **Docker Desktop autostart** is still off (owner's setting), so the reboot check is open too.
- Real cookies from a throwaway account weren't tried (only synthetic files); age-restricted videos
  are untested end to end.
- Not done: nothing else in Phase 5's scope.

**Next session:** open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp` and prompt
*"Implement Phase 6 per docs/spec/phases/phase-6.md"*. Read the Phase 5 notes in `docs/progress.md`
first (`--cookies`/`--proxy` in the option guard, the catalog's version key, `pylib` shadowing).

### Session 5 — 2026-12-13 — Phase 4 (container & local deployment, `v0.2.0`)

**Goal:** implement Phase 4 per `docs/spec/phases/phase-4.md`: run the tool in Docker Desktop at
`127.0.0.1:8000` under VPS-like limits, and measure the budgets there.

**What was done**
1. **Built on `phase/4-container`**, merged with `--no-ff`, tagged `v0.2.0`:
   - `deploy/Dockerfile`: multi-stage; Python 3.14.11 slim, uv 0.13.13, Deno 2.9.9, static
     ffmpeg/ffprobe from FFmpeg-Builds `autobuild-2026-11-29-21-54` (SHA-256 pinned); uid 10001,
     `HOME`/`DENO_DIR` in the volume, `PYTHONSAFEPATH=1`, urllib healthcheck; `CMD python -m ldlp
     serve --loop uvloop --http httptools --no-access-log`. `.dockerignore` allow-list.
   - `deploy/compose.yaml`: loopback port, `LDLP_AUTH=off`, `ldlp-data` volume, 512 MB / 1 CPU,
     read-only, tmpfs `/tmp` (64 MB), no caps, no-new-privileges, `unless-stopped`, `init: true`.
   - `__main__.py`: `<data>/pylib` first on `sys.path` before yt-dlp loads; `serve --loop/--http/
     --no-access-log`, always 1 worker. 10 new tests (528 unit total).
   - `scripts/measure_container.py` + `docs/perf.md`.
2. **Verified in the container:** healthy; not reachable from the LAN; uid 10001, read-only root,
   no capabilities; cancel 0.27–0.32 s with ffmpeg gone and nothing left in `docker top`; restart
   after the app process dies; `docker stop` 3.9 s with a job and stream open; startup sweep
   clears interrupted job folders; `pylib` reaches the forkserver; the full flow in the built-in
   browser (download fallback).
3. **Budgets** (3 runs): idle after one probe 68–69 MB (≤ 80), job peak 153–168 MB (≤ 300), cached
   probe 4–11 ms, endpoint p95 ≤ 4.4 ms. Idle after the first job ~125 MB (forkserver + resource
   tracker), accepted and noted in ADR-0002.
4. **Specs updated:** `00-product.md` (memory = cgroup working set), `phase-4.md` (restart check),
   `04-security.md`, `05-ops.md` (local mode, image, server command, measurement), ADR-0002,
   README "Running locally".
5. **CLAUDE.md hard rule 7** (the owner's request): stop processes left by earlier sessions without
   asking.

**Commits:** `f00f059` docs: stop leftover session processes without asking · `cf2bc73`
build(deploy): add multi-stage dockerfile · `341b9e9` build(deploy): add local compose service with
resource limits · `0bbb8b0` feat(core): load updated yt-dlp from the data folder first · `0920f05`
perf: record container memory and latency measurements · `7fd70ef` docs(spec): record container
details and memory method from phase 4 · `77dd98e` docs: describe running the tool in docker locally
· `09db66c` docs: record phase 4 results · `2f01ba9` merge · tag `v0.2.0` · plus this handoff
commit.

**Decisions by the user**
- Stop processes left over from earlier sessions (e.g. the old dev server on port 8000) without
  asking; the owner often isn't watching the app. Now CLAUDE.md hard rule 7.

**Gotchas found**
- **`docker stats` and `memory.peak` count page cache.** ffmpeg + ffprobe are 180 MB each and Deno
  99 MB; on a cold host cache they inflate both views. Use the working set (`anon + kernel +
  shmem`). `memory.reclaim` is no shortcut: it swaps the app's own memory out too.
- **`docker kill` doesn't trigger `restart: unless-stopped`** (it's a manual stop). Simulate a crash
  by killing the server process inside: `docker exec lightweight-dlp-ldlp-1 python -c "…os.kill(pid,
  9)"` (the image has no `ps` or `kill`; walk `/proc`).
- **`python -m` puts the working directory on `sys.path`**; with `WORKDIR /data` the writable
  volume was first. Fixed with `PYTHONSAFEPATH=1` + `WORKDIR /app`.
- Forked workers keep the forkserver's command line, so find job processes by **session id**
  (workers `setsid`), not by name.
- Killing a `docker exec` client leaves its process running in the container (the sampler in
  `measure_container.py` stops itself through a flag file).
- FFmpeg-Builds keeps only month-end releases long-term; dated releases carry only master builds
  for Linux.
- Git Bash rewrites `/data/...` paths given to `docker exec`: prefix `MSYS_NO_PATHCONV=1`.
- `docker image inspect .Size` on Docker Desktop's containerd store is disk usage (unpacked +
  compressed: 967 MB); the layers add up to 699 MB.
- The old dev server from Session 4 (PID 17124) was still holding port 8000; stopped it.

**Left open**
- **Thorium save dialog:** open <http://127.0.0.1:8000> in Thorium, paste a link, press Download;
  the save dialog should appear at once, before the progress. Not checkable from here.
- **Docker Desktop autostart:** Settings → General → "Start Docker Desktop when you sign in" is off.
  Once the owner turns it on, check after a reboot that <http://127.0.0.1:8000> answers.
- uvicorn prints a `CancelledError` traceback when shutdown times out with an open stream
  (harmless, noisy).
- Not done: nothing else in Phase 4's scope.

**Next session:** open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp` and prompt
*"Implement Phase 5 per docs/spec/phases/phase-5.md"*. Read the Phase 4 notes in `docs/progress.md`
first (updater restart via the restart policy, idle memory after a job, cold probe time).

### Session 4 — 2026-12-13 — Phase 3 (primary-flow UI, `v0.1.0`)

**Goal:** implement Phase 3 per `docs/spec/phases/phase-3.md`: the browser UI for the whole
primary flow, plus the local safety baseline.

**What was done**
1. **Built on `phase/3-ui`**, merged with `--no-ff`, tagged `v0.1.0`:
   - `web/security.py`: a plain ASGI middleware with the `Host` allow-list (+ `LDLP_ALLOWED_HOSTS`,
     new setting), the `Origin`/`Referer` check and JSON-only API `POST`s (400 / 403 / 415).
   - `web/pages.py`: assets read, hashed and gzipped once at startup, served under
     `/assets/<version>/…` (immutable); `index.html` no-cache, with the icon sprite inlined.
   - `static/`: `index.html`, `app.css` (tokens, dark + light), `icons.svg`, `favicon.svg`, and
     `js/` `state.js`, `api.js`, `ui.js`, `save.js`, `main.js`.
   - `scripts/check_budget.py` (17.5 KB of 30 KB).
   - `serve` now shows the `ldlp.*` log lines, has a 3 s graceful-shutdown limit and reloads on
     frontend edits. Fixed the job log showing the absolute job folder.
2. **Tests:** 518 unit tests (79 new: security, pages, budget, contrast of every token pair in both
   themes) + 4 integration. Existing tests use `conftest.local_client` (local Host + Origin).
3. **Checked in the built-in browser** at desktop and 360 px, dark and light: idle, probing, ready
   (audio, video, WebM with unavailable rows), working with live progress, done, both error
   states, cancel, Esc + confirm, save-dialog cancel, global paste, `?url=`, preferences. Records in
   `docs/progress.md` → Phase 3.
4. **Specs updated:** `01-architecture.md`, `02-api.md` (safety checks, three new error codes),
   `03-ux.md` (settled interaction rules, light warning token), `04-security.md`.

**Commits:** `38369d0` feat(core): add host allow-list and origin check · `b10392b` fix(ytdlp): cut
the absolute job folder from log paths · `a492a92` feat(ui): add page shell, design tokens and icon
sprite · `6c46888` feat(ui): add the download flow with save picker and fallback · `55dbaf8` build:
add frontend size budget check · `a20e82b` test(ui): check aa contrast of the design tokens ·
`f1c6293` feat(core): show app log lines and bound graceful shutdown · `a58d6ae` docs(spec): record
ui and safety details from phase 3 · `2389e46` docs: record phase 3 results · `f8d82bc` merge ·
tag `v0.1.0` · plus this handoff commit. Each commit passes tests and lint on its own.

**Decisions by the user:** none.

**Gotchas found**
- **The built-in browser has no `showSaveFilePicker`** (Electron), so it always takes the fallback.
  The picker path was tested by setting `window.showSaveFilePicker` to a function that returns an
  OPFS file handle (`navigator.storage.getDirectory()`), which supports `createWritable()`.
- **uvicorn waits forever for open SSE streams on shutdown**, so `--reload` hung while a progress
  stream was open. Fixed with `timeout_graceful_shutdown=3`.
- `--reload` on Windows sometimes misses a quick series of edits: restart the dev server when the
  page's asset version doesn't change.
- The spec's light `--warning` (`#a86b00`) missed AA on the page background; now `#966000`.
- Per-file asset hashes break ES module imports (`./api.js` would load unversioned); hence one
  version for the whole set.
- This session was opened in the parent folder, where the preview tool found no launch config. A
  `C:\Projects\Lightweight-dlp\.claude\launch.json` (outside the repo) now runs the same
  `ldlp-dev` server with `uv run --directory lightweight-dlp`, so either folder works.

**Left open**
- **Real save dialog in Thorium:** open <http://127.0.0.1:8000> in Thorium, paste a link, press
  Download: the save dialog should appear at once, before the progress. Not checkable from here.
- **Firefox:** not installed; its path (the download fallback) was checked in the built-in browser.
- The fallback test runs started real downloads in the built-in browser pane (Deadfire Shanties
  `.opus` and `.mp4`); they're test files and can be deleted.
- Not done: nothing else in Phase 3's scope.

**Next session:** open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp` and prompt
*"Implement Phase 4 per docs/spec/phases/phase-4.md"*. Read the Phase 3 notes in
`docs/progress.md` first (graceful shutdown, the page served by the app itself, POSIX cancel check).

### Session 3 — 2026-12-12 — Phase 2 (job engine, progress streaming, file delivery)

**Goal:** implement Phase 2 per `docs/spec/phases/phase-2.md`: download jobs in isolated worker
processes, live progress over SSE, and delivery of the finished file.

**What was done**
1. **Built on `phase/2-jobs`**, merged with `--no-ff`:
   - `jobs/models.py` (state machine, 500-event ring buffer), `ytdlp/params.py` (option id → yt-dlp
     params), `ytdlp/download.py` (the yt-dlp side of a job), `jobs/worker.py` (child process,
     pipe protocol, process-tree kill), `jobs/manager.py` (slots, FIFO line, reader threads,
     cancel), `jobs/janitor.py`.
   - `web/sse.py`, `web/delivery.py`, and the five job endpoints in `web/api.py`.
2. **Tests:** 439 unit tests (225 new). New offline integration tests (`-m integration`): an MP3
   job, a job from a url, and cancel during download and during conversion. A live job test
   (`-m live`).
3. **Every acceptance criterion met.** Records are in `docs/progress.md` → Phase 2. Cancel on
   Windows stops the worker and `ffmpeg.exe` in 0.2–0.3 s.
4. **Specs updated** where the build added detail: `02-api.md` (jobs contract, event rules, new
   error codes), `01-architecture.md`, and a note in ADR-0003.
5. Smoke-tested a real YouTube job through `python -m ldlp serve --reload`; it worked.

**Commits:** `1567aa8` feat(jobs): add job model and state machine · `f6e25bd` feat(ytdlp): map job
options to yt-dlp params · `2dd0e06` feat(ytdlp): run a download from the cached probe info ·
`9318b17` feat(jobs): add janitor and disk guard · `db17645` feat(jobs): run downloads in isolated
worker processes · `6f740da` feat(api): add job endpoints with sse progress and file delivery ·
`c73217e` test(jobs): add offline end-to-end download test · `89682bf` docs(spec): record job engine
details from phase 2 · `fd938a8` docs: record phase 2 results · `278cd52` merge · plus this
handoff commit. Each commit passes tests and lint on its own.

**Decisions by the user:** always push to GitHub at the end of every session, without asking. It's
the off-site backup of this PC. Added as hard rule 6 in `CLAUDE.md`.

**Gotchas found**
- **Windows pipe-handle quirk:** CPython keeps a duplicate of a pipe handle in the parent until the
  spawned child unpickles it. A worker killed during startup therefore never produced EOF, and
  cancel/stop hung. Fixed: the reader thread waits on the pipe *and* `process.sentinel`.
- **Importing yt-dlp takes ~2.5 s** in a fresh Windows process. `worker.py` imports it only
  inside `main()`, so fake-worker tests spawn in ~0.4 s. In the container the forkserver preloads it.
- yt-dlp reports the final move step as `MoveFiles`, not `MoveFilesAfterDownload`.
- At 360p the music video's best MP4 is format 18, a single file with no merge. The live test
  uses 144p (`160+140`) to exercise merging.
- Ruff targets Python 3.14 and writes `except A, B:` without parentheses (PEP 758).
- Python's `write_text` on Windows writes CRLF. `.gitattributes` normalizes on commit; keep
  edits LF.
- Under pytest, a second `conftest.py` in `tests/integration` would collide with
  `from conftest import …`. Shared helpers live in `tests/integration/e2e.py` instead.

**Left open**
- The app's own loggers (`ldlp.*`) aren't configured, so job and probe INFO lines don't show in the
  server output (pre-existing; noted for Phase 3/4).
- The POSIX cancel path is only unit-tested; verify it in the container in Phase 4.
- Not done: nothing else in Phase 2's scope.

**Next session:** open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp` and prompt
*"Implement Phase 3 per docs/spec/phases/phase-3.md"*. Read the Phase 2 notes in `docs/progress.md`
first (event rules, when to close the `EventSource`, `stage.label`, `DELETE` after the save).

### Session 2 — 2026-12-12 — GitHub repository, license, Phase 1

**Goal:** publish the repo on GitHub (public, open-source license), then build Phase 1 (link cleanup
and probe API).

**What was done**
1. **GitHub.** No `lightweight-dlp` repo existed, so created `z0orb/lightweight-dlp` (public) and
   pushed `main`. Added the **MIT** license (`LICENSE`, `license` in `pyproject.toml`, README section);
   GitHub detects it as MIT.
2. **Commit e-mail.** The local commits used the owner's personal Gmail, while their other public
   repos commit with the GitHub noreply address. Before the first push, all 10 existing commits were
   rewritten (`git filter-branch`, dates kept) to `z0orb <131649028+z0orb@users.noreply.github.com>`,
   and the repo's local `user.email` is set to that address. All hashes from Session 1 changed.
3. **Phase 1 built** on `phase/1-probe`, merged with `--no-ff`:
   - `urls.py` — link cleanup (59 table-driven tests).
   - `ytdlp/base.py` (base params, collecting logger), `ytdlp/errors.py` (message/exception → error
     code), `ytdlp/formats.py` (option lists, sizes, best via yt-dlp's selector, languages, per-container
     video sizes), `ytdlp/probe.py` (thread pool, LRU 32 + TTL cache, in-flight dedupe as a shared
     task, `busy` limit), `web/api.py` (`POST /api/probe`).
   - `scripts/record_fixture.py` + 5 fixtures; contract, service and API tests; a `-m live` test.
   - Specs updated where the build added detail (`lang`, `alt`, `size: null`, new error codes).
   - Acceptance records and deviations: `docs/progress.md` → Phase 1.

**Commits:** `926a88d` chore: add mit license · `408aeb0` feat(urls): add youtube link normalization ·
`9a35336` test(urls): cover link normalization cases · `ba06159` feat(ytdlp): add base params and logger
adapter · `456971e` feat(ytdlp): map yt-dlp errors to api error codes · `392c949` test(probe): add
fixture recorder and recorded fixtures · `14d1ac4` feat(probe): build audio and video options with size
estimates · `8c722ea` feat(probe): add probe service with cache · `20a1d1b` feat(api): add probe
endpoint · `e520486` docs(spec): record probe response details from phase 1 · `717a1f1` docs: record
phase 1 results · `583064c` merge · plus this handoff commit.

**Decisions by the user:** repo name `lightweight-dlp`, public, open-source license (MIT picked as the
standard permissive choice; it matches yt-dlp's Unlicense and Starlette/uvicorn's BSD).

**Gotchas found**
- **Probe time is mostly Deno** (~2–2.5 s of ~4.5 s). yt-dlp-ejs ships its preprocessed-player cache
  disabled, so nothing is cached between probes; the `cachedir` stays empty. The live check passed
  5 of 6 runs (4.06–4.93 s), one run went over 5 s on network variance.
- `YoutubeDL.process_ie_result` raises `ExtractorError` directly (only `extract_info` wraps errors in
  `DownloadError`) — handle both.
- Direct-file fixtures can carry cookies from the site (`formats[].cookies`); the recorder strips them.
- Building a `YoutubeDL` costs ~65 ms (~0.4 s the first time); `formats.py` keeps one per thread for
  sorting/selection and swaps `format_sort` around each sort.
- `tests/conftest.py` is importable from tests (`from conftest import load_fixture`).

**Left open**
- Live-probe margin is thin on this PC (see above); re-measure in the container in Phase 4.
- Not done: nothing else in Phase 1's scope.

**Next session:** open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp` and prompt
*"Implement Phase 2 per docs/spec/phases/phase-2.md"*. Read the Phase 1 notes in `docs/progress.md`
first (option tables in `formats.py`, `ProbeService.get_info`, `options.lang`).

### Session 1 — 2026-12-12 — Planning, Phase 0, local-first spec change

**Goal:** turn the idea (a lightweight, audio-first web GUI for yt-dlp) into a phased SDD plan, then
build Phase 0.

**What was done**
1. **Stack chosen.**
   - Compared three stacks: Go + plain JS; Python with yt-dlp as a library; Bun/Node + Svelte.
   - The user chose **Python (Starlette) + yt-dlp as a library**, **built-in password login** and
     **Docker Compose + Caddy** (ADR-0001).
   - Research showed that yt-dlp now needs **Deno ≥ 2.3 + yt-dlp-ejs** for YouTube, and that YouTube
     often blocks **datacenter IPs** with bot checks (handled in Phase 5).
2. **SDD plan approved.** The plan file lives outside the repo
   (`~/.claude/plans/create-an-sdd-style-stateless-eclipse-…md`). It was written into the repo as
   `docs/spec/` (00–05 + per-phase specs) and `docs/adr/`, which are authoritative from now on.
3. **Phase 0 built:**
   - Repo at `C:\Projects\Lightweight-dlp\lightweight-dlp`, plus a one-line pointer `CLAUDE.md` in the
     parent folder (outside the repo).
   - `.githooks/commit-msg`, which enforces Conventional Commits and rejects AI attribution
     (12/12 test cases pass).
   - uv project (Python 3.14 pinned), app skeleton (`config.py`, `app.py` with `/healthz`, `python -m ldlp serve`).
   - 26 tests passing, ruff clean.
4. **Dev tools installed via winget:** Deno 2.9.9 and ffmpeg 9.1. yt-dlp's debug header detects both.
5. **Spec change — local-first in Docker (ADR-0010).**
   - The user decided that until a VPS is bought, the tool runs on their own PC at localhost, and that
     the local run also uses Docker "to keep things tidy".
   - Result: a new **Phase 4 — Container & local deployment**; login and VPS deployment became the
     **VPS track (Phases 8–9)**; login is switched by `LDLP_AUTH`; a Host/Origin safety baseline moved
     into Phase 3.
   - Phases were renumbered: 0–3 unchanged, new 4, old 6→5, old 7→6, old 8→7, old 4→8, old 5→9.
6. Created this handoff log and made reading/updating it mandatory in `CLAUDE.md`.

**Commits:** `135e129` chore: initialize repository · `e993562` chore: add commit-msg hook enforcing
conventional commits · `7509306` docs(spec): add SDD specification and ADRs · `bcc337a` build: add uv
project and tooling · `467d36a` feat(core): add app skeleton with health check · `eba51a5` docs(spec):
use httpx2 for the starlette test client · `78dd97a` docs: record phase 0 results · `f6802dd`
docs(spec): run locally in docker until the vps exists · `da4e52a` docs: record tool installs and the
new phase order · plus the commit adding this file.

**Decisions by the user**
- Conventional Commits; **no AI attribution anywhere** (commits, pushes, PRs).
- One session per phase.
- Local use until the VPS is bought, in Docker.

**Gotchas found**
- **uv + the Claude desktop app:** uv-managed Pythons under `%APPDATA%` get a broken junction because
  the app keeps a private copy of AppData. Python lives in `%USERPROFILE%\.local\share\uv\python`.
  Set `UV_PYTHON_INSTALL_DIR` to that path before any uv command that might install a Python; the
  existing `.venv` needs nothing.
- **`httpx2`:** Starlette 1.10 deprecates `httpx` for `TestClient`; the dev dependency is `httpx2`.
- **PATH:** winget added Deno and ffmpeg to the *user* PATH as package folders, not via the WinGet
  `Links` folder. Already-running apps need a restart to see them.
- **Browser preview:** the preview tool only reads `.claude/launch.json` from the session's *starting*
  folder. The repo has one (`ldlp-dev`), so open sessions in the repo folder to use it.

**Left open:** nothing in scope. Phase 0's acceptance criteria are all met (see `docs/progress.md`).

**Next session:** restart the Claude app, open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp`,
prompt *"Implement Phase 1 per docs/spec/phases/phase-1.md"*. Phase 1 needs network access for the
live YouTube check and for recording the fixtures.

---

## Entry template

```markdown
### Session N — YYYY-MM-DD — <phase or topic>

**Goal:** <what this session set out to do>

**What was done**
1. …

**Commits:** `<hash>` <subject> · …

**Decisions by the user:** <anything the user decided or changed; "none">

**Gotchas found:** <surprises, workarounds, environment quirks; "none">

**Left open:** <unfinished items, failing checks, known bugs — or "nothing">

**Next session:** <exact next step and prompt>
```
