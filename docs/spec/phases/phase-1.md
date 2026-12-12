# Phase 1 — Link cleanup & probe API

**Goal:** `POST /api/probe` turns any pasted link into a cleaned URL plus a compact, ready-to-render
list of audio and video options with sizes and the best option marked.

**Depends on:** Phase 0. **Branch:** `phase/1-probe`.
**Read first:** `00-product.md` (FR-02, FR-03, FR-05, FR-06), `01-architecture.md` (format option IDs,
size estimates, selection rules, base parameters), `02-api.md` (`/api/probe`, error codes), ADR-0002,
ADR-0003, ADR-0009.

## Scope

In:
- `urls.py` — pure functions:
  - `normalize(url) -> NormalizedUrl(canonical, site, video_id, playlist_id, is_mix, removed_parts)`.
  - YouTube rules: `watch?v=`, `youtu.be/<id>`, `m.`/`music.`/`www.`, `/shorts/<id>`, `/live/<id>`,
    `/embed/<id>`, `/v/<id>`, `youtube-nocookie.com`; drop `list`, `index`, `t`, `start`, `si`, `pp`,
    `feature`, `ab_channel`, `app`, `utm_*`. Pure playlist URLs (`/playlist?list=`) are kept as
    playlists. Mix lists (`RD…`) flagged `is_mix`.
  - Non-YouTube: trim, require http/https, keep as is.
- `ytdlp/base.py` — base params (see architecture spec), a logger adapter that collects warnings,
  JS runtime/cache/proxy wiring.
- `ytdlp/probe.py` — `extract_info(download=False)` in a `ThreadPoolExecutor(max_workers=MAX_PROBES)`,
  `sanitize_info`, then reduce to the response DTO. Cache: LRU 32 entries + TTL; in-flight dedupe of
  the same canonical URL. The full sanitized info stays in the cache (server side only) for Phase 2.
- `ytdlp/formats.py` — build audio/video options, size estimates, `best` via
  `YoutubeDL.build_format_selector("bestaudio")`; hide `-drc` variants; language list when several
  audio languages exist; `group: primary|more`.
- `ytdlp/errors.py` — map `DownloadError`/`ExtractorError` messages to the error codes in `02-api.md`.
- `web/api.py` — `POST /api/probe`, validation, error responses.
- Fixtures in `tests/fixtures/` — recorded `yt-dlp -J` output with `url`, `fragments`,
  `http_headers`, `downloader_options` and other bulky keys stripped: a music video, a video with
  several audio languages, a Short, an upcoming live stream, a generic direct-file link.
  Record with a small script `scripts/record_fixture.py` (committed).

Out: downloading, UI, playlist listing (only the hint).

## Acceptance criteria

- [ ] ≥ 25 table-driven link cleanup tests, including
      `https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg&index=3` →
      `https://www.youtube.com/watch?v=FUyIG3jXTwg` with playlist hint `RDFUyIG3jXTwg` (`is_mix: true`).
- [ ] For every YouTube fixture: exactly one audio option has `best: true`, and it equals yt-dlp's own
      `bestaudio` choice.
- [ ] Every option has a `size` and the right `size_estimated` flag.
- [ ] Response for a typical video < 8 KB.
- [ ] Every error code that can come from extraction is mapped and tested with a sample message.
- [ ] Manual live check (`-m live`): probe of a real video < 5 s on the dev machine; repeat call < 50 ms
      (cache hit).
- [ ] Lint, format and tests pass.

## Commits (suggested)

`feat(urls): add youtube link normalization` · `test(urls): cover link normalization cases` ·
`feat(ytdlp): add base params and logger adapter` · `feat(probe): add probe service with cache` ·
`feat(probe): build audio and video options with size estimates` · `feat(api): add probe endpoint` ·
`test(probe): add recorded fixtures and contract tests`
