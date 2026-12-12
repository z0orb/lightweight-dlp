# ADR-0003 — Reuse probe info for the download

- Status: Accepted
- Date: 2026-12-12

## Context

Extracting a YouTube video (webpage, player JS, challenge solving via Deno) takes several seconds on
a slow VPS. The probe already did this work moments before the user clicks Download.

## Decision

Keep the full sanitized info dict in the probe cache (server side, never sent to the client). When a
job is created from a `probe_id`, write it to `<job>/info.json`; the worker calls
`YoutubeDL.download_with_info_file()` instead of extracting again. If the probe expired
(`PROBE_TTL_MIN`, default 15 min), the job re-extracts and shows a `preparing` stage.

## Consequences

- Downloads start immediately after the click (NFR-P5).
- Format URLs expire after hours and are tied to the server's IP; a 15-minute TTL on the same server
  is well inside those limits.
- The probe cache must be bounded (LRU 32 entries) because info dicts are large.

## Phase 2 note

An expired `probe_id` is answered with `404 probe_expired` (the page re-probes, which the user
sees as "Getting video info"); the job itself never re-extracts silently. The `preparing` stage is
used by jobs created from a bare `url`, which extract in the worker. yt-dlp's own fallback stays:
if a download from the saved info fails, `download_with_info_file` retries once from the page URL
(logged as a warning in the job's log).
