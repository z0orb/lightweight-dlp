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
