# ADR-0002 — Hybrid process model: probes in-process, downloads in workers

- Status: Accepted
- Date: 2026-12-12

## Context

Running yt-dlp inside the web server is fast (it is imported once) but risky: a stuck extraction or
ffmpeg run can't be cancelled cleanly, a crash could take the server down, and a long-running Python
process tends to keep memory it allocated for large info dicts.

## Decision

- **Probes** (`extract_info(download=False)`) run in the server process on a thread pool of
  `MAX_PROBES` (2) threads. They are short, mostly network-bound, and benefit from yt-dlp already
  being loaded.
- **Downloads** run in **child worker processes**: `multiprocessing` with the `forkserver` context on
  Linux, preloading `yt_dlp` so a fork starts instantly and shares memory copy-on-write; `spawn` on
  Windows for development. Each worker starts its own process group (`os.setsid`) so cancel can kill
  it together with ffmpeg and Deno children.
- Workers report events over a `multiprocessing` Pipe; a reader thread per job hands them to the
  event loop with `call_soon_threadsafe`.
- One uvicorn process only (`--workers 1`); job state lives in memory.

## Consequences

- Real cancellation, crash isolation (NFR-R1), and memory returned to the OS after every job.
- Slightly more code than threads (pipe protocol, reader threads).
- Native Windows development uses `spawn` (slower worker start; cancel kills the tree with `taskkill /T`) —
  acceptable for dev only; daily use runs in the Linux container (ADR-0010).
- If idle memory exceeds NFR-P1 when measured in Phase 4, probes can also move into workers.
- Note (Phase 4, `docs/perf.md`): idle after one probe is ~69 MB, within NFR-P1, so probes stay
  in-process. The forkserver (with yt-dlp preloaded, ~35 MB) and multiprocessing's resource
  tracker (~12 MB) start with the first job and stay, so a used instance idles at ~125 MB. That
  buys a worker start of ~0.1 s instead of 1.3–2.3 s of yt-dlp import under one CPU, and is
  accepted. Stopping the forkserver after some idle minutes is the fallback if memory gets tight.
