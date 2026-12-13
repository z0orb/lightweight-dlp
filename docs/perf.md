# Performance measurements

Budgets: `docs/spec/00-product.md` (NFR-P1, NFR-P2, NFR-P4, NFR-P6). Method: `docs/spec/05-ops.md` →
Performance measurement. Re-checked in Phase 7 and on the VPS in Phase 9.

## How to measure

With the compose service running:

```powershell
uv run python scripts/measure_container.py                       # a:mp3:320 job (default)
uv run python scripts/measure_container.py --option a:orig:251   # original stream, no conversion
```

The script restarts the container (which also resets `memory.peak`), probes the music video
(`FUyIG3jXTwg`) twice, waits 5 s, reads memory, probes a second video, runs one job while sampling
the cgroup every 100 ms, fetches the file, then reads memory again.

### Two views of memory

| View | What it counts | Use |
|---|---|---|
| **Working set** = `anon + kernel + shmem` from the cgroup's `memory.stat` | Memory the processes hold and can't give back without swapping (tmpfs counts as `shmem`) | The budget figure |
| `docker stats` | `memory.current − inactive_file`, so it also counts *active page cache* | Shown for reference |
| `memory.peak` | The cgroup's highest `memory.current`, page cache included | Shown for reference |

Page cache is what makes the second and third views misleading here. The image ships ffmpeg and
ffprobe (180 MB each) and Deno (99 MB). Reading them charges their pages to the container
whenever they aren't already cached on the host, and the kernel drops those pages again under
pressure. On a cold host cache, `docker stats` showed **202 MiB** after one probe while the working
set was **72 MB**, and `memory.peak` reached the 512 MB limit without a single OOM kill. That is why
the budgets are checked against the working set (spec updated in Phase 4).

Don't use `memory.reclaim` to strip the page cache: it pushes the app's own memory into swap too
(anon fell from 65 MB to 0.3 MB in a test), so the result is meaningless.

## Phase 7 — playlists and the final check (2026-12-13)

Two runs of `measure_container.py --playlist <100-item list> --items …` on the final Phase 7 image
(yt-dlp 2026.12.12 from `/data/pylib`, 512 MB / 1 CPU), each with a 5-item playlist as MP3 320
fetched item by item like the page's folder delivery.

| Measure | Value | Budget |
|---|---|---|
| **Idle after one probe, working set** (NFR-P1) | **74.8 / 75.2 MB** (`docker stats` ~72 MiB); after five probes 60.6 MB | ≤ 80 MB ✅ |
| **Job peak, working set** (`a:mp3:320`, NFR-P2) | **154.6 / 155.1 MB**, no OOM kill | ≤ 300 MB ✅ |
| **Playlist job peak** (5 items, MP3 320) | **296.3 / 299.4 MB**, no OOM kill | ≤ 300 MB ✅ (thin, see below) |
| Playlist: server disk use, peak of `du /data/jobs` | **22.9 / 24.4 MB**; largest item 9.2 / 10.1 MB, all items 40.6 MB | ≈ one item ✅ |
| **Listing the 100-item playlist** | **1.84 / 2.20 s** (four more runs: 1.89–1.96 s and one 6.6 s) | < 5 s ✅ |
| Playlist: 5 items, list → all delivered | 100–101 s (~20 s per item: extraction ~3 s, download, MP3 conversion) | — |
| Idle after the job / after the playlist | 119–122 MB / 124–128 MB (forkserver + resource tracker) | — |
| Cold probe (first / another video) | **3.0–3.1 s / 2.8–2.9 s** (Phase 6: 6.0 / 5.2 s) | — |
| Cached probe | 5.9–18.8 ms | < 50 ms ✅ |
| First page load (`scripts/check_budget.py`) | **25.5 KB** (`playlist.js` 5.0 KB gz loads with the first playlist) | ≤ 30 KB ✅ |

Endpoints that don't call yt-dlp (NFR-P4), 300 sequential requests each from the host:

| Endpoint | p50 / p95 |
|---|---|
| `GET /healthz` | 2.9 / 4.2 ms |
| `GET /` (index) | 3.0 / 4.2 ms |
| `GET /assets/<version>/js/main.js` (gzip) | 3.8 / 6.2 ms |
| `GET /api/jobs/<unknown>` (404) | 3.7 / 6.2 ms |
| `POST /api/probe` with an invalid link (400) | 3.7 / 5.5 ms |
| `POST /api/probe`, cached 100-item playlist (15 KB) | 4.0 / 5.4 ms |
| `POST /api/probe`, cached video | 3.9 / 6.1 ms |

All < 20 ms ✅.

**Lighthouse 13.8.0** (Thorium 158, headless; mobile preset with its CPU and network throttling
unless noted):

| Page | Performance | Accessibility | Best practices | LCP / TBT / CLS |
|---|---|---|---|---|
| Empty page | 100 | 100 | 100 | 0.8 s / 80 ms / 0 |
| Empty page, desktop preset | 100 | 100 | 100 | 0.2 s / 0 ms / 0 |
| A video, ready (`?url=`) | 100 | 100 | 100 | 1.4 s / 50 ms / 0.013 |
| A 100-item playlist, ready (`?url=`) | 99 | 100 | 100 | 1.6 s / 70 ms / 0.058 |
| The playlist, desktop preset | 99 | 100 | 100 | 0.4 s / 0 ms / 0.063 |

All ≥ 95 ✅.

### What the playlist measurement found: Deno's memory

The first playlist run peaked at **443.6 MB** of the 512 MB limit (and `memory.peak` hit 512). The
largest process was Deno at **320–360 MB**: every playlist item is extracted inside the job, and
each extraction solves YouTube's JavaScript challenge by preprocessing its whole player (~2.5 MB
of JavaScript) in Deno. Probes do the same; a single-video job doesn't (it reuses the probe's
info), which is why earlier phases never saw it — they measured memory after a probe, not during.

Deno's peak RSS per solve, in the container:

| Setting | Deno peak | Solve |
|---|---|---|
| As shipped (player preprocessed every time) | 362–378 MB | 6–8 s |
| `DENO_V8_FLAGS=--optimize-for-size` | ~276 MB | ~7.5 s |
| `--max-old-space-size=200` / `160` | 359 / 277 MB | ~7 s |
| `--max-old-space-size=128` or lower | — | **fails** |
| Preprocessed player cached (ADR-0012), later solves | **127 MB** | **~3 s** |

With the cache (and `malloc_trim` after each extraction, a gc pass between items, and a lighter
healthcheck): 443.6 → 311.7 → **296–299 MB**. The first solve after YouTube ships a new player
version (every few days) still costs ~370 MB once; a playlist item that happens to hit it, or a
probe running at the same moment as an item, can pass 300 MB — the 512 MB limit still holds, and an
OOM kill would hit Deno (the solve fails, the server stays up, NFR-R1).

The idle figure rose from 65–68 MB to ~75 MB after the *first* probe in a process (the solver's
cached player is a 4.9 MB JSON read in the server; `malloc_trim` gives most of it back, and after a
few probes the server settles at ~61 MB). A fixed `MALLOC_MMAP_THRESHOLD_=131072` did as well
(61–65 MB) at the same CPU cost per probe (1.3–1.4 s), but isn't needed.

## Phase 6 — advanced options (2026-12-13)

Two runs of `measure_container.py`, same setup as Phase 5 (yt-dlp 2026.12.12 from `/data/pylib`),
after Phase 6's server code (option guard, catalog, More options).

| Measure | Value | Budget |
|---|---|---|
| **Idle after one probe, working set** (NFR-P1) | **68.0 MB** (`docker stats` 65.0 MiB) | ≤ 80 MB ✅ |
| **Job peak, working set** (`a:mp3:320`, NFR-P2) | **159.8 / 175.8 MB**, no OOM kill | ≤ 300 MB ✅ |
| Idle after the job | 131–135 MB (forkserver + resource tracker) | — |
| Cold probe (first / another video) | 6.0 s / 5.2 s | — |
| Cached probe | 4.9 ms | < 50 ms ✅ |
| Job: created → running / → ready | 0.1 s / 7.2–8.6 s | — |
| After opening the options dialog (catalog + 3 validations), fresh container | 67.8 → **68.3 MB** | — |
| First page load (`scripts/check_budget.py`, gzip -6) | **22.8 KB** (`more.js` 2.6 KB added; `options.js` and the 18 KB catalog load on first open) | ≤ 30 KB ✅ |
| Catalog build / `POST /api/options/validate` | ~8 ms once / 3–12 ms | — |
| Search over all 323 options, including re-layout (built-in browser) | ≤ 2.5 ms (27 searches) | < 16 ms ✅ |

## Phase 5 — after the in-app update (2026-12-13)

One run, same setup as Phase 4, after Phase 5's server code (Settings service) and with yt-dlp
**2026.12.12** loaded from `/data/pylib` by the in-app updater (no PO-token provider).

| Measure | Value | Budget |
|---|---|---|
| **Idle after one probe, working set** (NFR-P1) | **67.6 MB** (`docker stats` 65.3 MiB) | ≤ 80 MB ✅ |
| **Job peak, working set** (`a:mp3:320`, NFR-P2) | **164.2 MB**, no OOM kill | ≤ 300 MB ✅ |
| Idle after the job | 122.9 MB (forkserver + resource tracker, as in Phase 4) | — |
| Cold probe (first in the process / another video) | 6.8 s / 5.9 s | — |
| Cached probe | 3.9 ms | < 50 ms ✅ |
| Job: created → running / → ready | 0.1 s / 9.7 s | — |

Optional PO-token provider (`pot` profile, ADR-0011): its container idles at **84 MiB**
(`docker stats`), on top of the app.

The update itself: pip installs `yt-dlp[default]` (11 packages, ~9 MB of wheels) in ~25–30 s in
the container; with the restart the switch takes ~40 s in total.

## Phase 4 — local container (2026-12-13)

Setup: Docker Desktop 29.10.1 on Windows 11 (WSL2 kernel 6.18, cgroup v2), compose limits
`cpus: 1.0`, `mem_limit: 512m`. Image: Python 3.14.11, yt-dlp 2026.12.06, Deno 2.9.9, ffmpeg
N-129398 (2026-11-29). Three runs after a container restart each, home broadband.

### Memory

| Measure | Run 1 | Run 2 | Run 3 | Budget |
|---|---|---|---|---|
| Just started, working set | 40.8 MB | 44.4 MB | 44.4 MB | — |
| **Idle after one probe, working set** (NFR-P1) | **67.9 MB** | **69.4 MB** | **69.0 MB** | ≤ 80 MB ✅ |
| Idle after one probe, `docker stats` | 65.3 MiB | 66.3 MiB | 66.3 MiB | — |
| Job | `a:mp3:320` | `a:mp3:320` | `a:orig:251` | — |
| **Job peak, working set** (NFR-P2, sampled every 100 ms) | **167.9 MB** | **159.0 MB** | **152.6 MB** | ≤ 300 MB ✅ |
| Job, `memory.peak` (page cache included) | 349.0 MB | 354.7 MB | 351.9 MB | — |
| OOM kills | 0 | 0 | 0 | 0 |
| Idle after the first job, working set | 122.3 MB | 130.5 MB | 133.3 MB | — |

(MB here = MiB, 2^20 bytes, as the cgroup counts.)

**Idle after the first job is ~125 MB**, ~55 MB above idle after one probe. NFR-P1 is defined
before any job, but the steady state of a used instance is this one. Where it goes (private
memory from `smaps_rollup` after a job):

| Process | Private memory | Why |
|---|---|---|
| Server (`python -m ldlp serve`) | ~74–76 MB | 44 MB at start; the first probe imports yt-dlp's YouTube extractor, creates the helper `YoutubeDL` and fills the probe cache |
| Forkserver | ~35 MB | Starts with the first job and stays, with yt-dlp preloaded (ADR-0002) |
| multiprocessing resource tracker | ~12 MB | Started together with the forkserver |

The preload is the price of a fast job start: importing yt-dlp in a fresh process takes **1.25–2.3 s**
under `cpus: 1`, while a forked worker is running **0.08–0.15 s** after the request. The extra
~47 MB is accepted: it leaves ~880 MB of a 1 GB VPS for jobs, and job start time is the
usability driver. Options if a later phase needs the memory back: stop the forkserver after some
idle minutes, or drop the preload (both trade back the start time).

`MALLOC_ARENA_MAX=2` was tried and made no difference (server 74 MB vs 76 MB), so it isn't set.

### Latency

| Measure | Run 1 | Run 2 | Run 3 | Budget |
|---|---|---|---|---|
| Cold probe, first in a fresh server | 4.89 s | 5.20 s | 4.46 s | — |
| Cold probe, second video (warm server) | 5.68 s | 4.18 s | 3.86 s | — |
| **Cached probe, same link** (NFR-P4) | **4.3 ms** | **10.7 ms** | **3.9 ms** | < 50 ms ✅ |
| Job request → worker running | 0.15 s | 0.09 s | 0.08 s | — |
| Job request → ready | 12.5 s | 8.5 s | 3.9 s | — |

Endpoints that don't call yt-dlp (NFR-P4: p95 < 20 ms on 1 vCPU), 300 sequential requests each
over one keep-alive connection:

| Endpoint | p50 / p95 from the host | p50 / p95 inside the container |
|---|---|---|
| `GET /healthz` | 2.2 / 3.6 ms | 0.8 / 1.5 ms |
| `GET /` (index) | 2.1 / 3.5 ms | 0.9 / 1.5 ms |
| `GET /assets/<version>/js/main.js` (gzip) | 2.7 / 4.4 ms | 0.9 / 2.1 ms |
| `GET /api/jobs/<unknown>` (404) | 2.3 / 3.3 ms | 0.8 / 1.6 ms |
| `POST /api/probe` with an invalid link (400) | 2.4 / 4.0 ms | 0.9 / 1.8 ms |

All pass ✅. From the host, ~1.4 ms of each request is Docker Desktop's port forwarding.

Native Windows (Phase 1) measured cold probes at 4.06–4.93 s; the container under 1 CPU is in the
same range. Most of a cold probe is still Deno solving YouTube's player JavaScript, plus network.
Job times are mostly network (run 1 had a slow download); run 3 needed no conversion.

### Cancel

Cancelling the 34-minute `q6fgVVmdpgY` (times include ~0.1 s of `docker exec` polling):

| When | Processes stopped | Gone after |
|---|---|---|
| During download (`v:2160:mp4`), twice | worker | 0.27 s, 0.27 s |
| During MP3 conversion (`a:mp3:320`) | worker + `ffmpeg` | 0.32 s |
| During FLAC conversion (`a:flac:-`) | worker + `ffmpeg` | 0.30 s |

Afterwards `docker top` lists only `docker-init`, the server, the resource tracker and the
forkserver; the job folders are gone.

### Image

| | Size |
|---|---|
| Unpacked layers (sum of `docker history`) | **699 MB** |
| Compressed content (what a pull downloads) | 267 MB |
| Disk usage in Docker Desktop (containerd keeps both) | 967 MB |
| ffmpeg + ffprobe layer | 359 MB |
| Deno layer | 99 MB |
| Python venv layer | 80 MB |
| Python 3.14 slim base | 161 MB |

The static ffmpeg builds are most of it. yt-dlp's FFmpeg-Builds only publish static builds for
Linux; a smaller build is a possible later improvement, not a budget item.
