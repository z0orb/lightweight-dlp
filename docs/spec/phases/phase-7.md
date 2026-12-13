# Phase 7 — Playlists, multi-file delivery & polish (tag `v1.0.0`)

**Goal:** whole playlists download as smoothly as single videos without filling the VPS disk, and
the app meets every budget one final time.

**Depends on:** Phase 6. **Branch:** `phase/7-playlists`.
**Read first:** `00-product.md` (FR-12, all NFRs), `03-ux.md`, `02-api.md` (playlist additions),
`01-architecture.md`.

## Scope

In:
- Playlist probe: `extract_flat: "in_playlist"` for fast listing (index, id, title, duration, count).
  Auto-generated mixes (`RD…`) are flagged "Auto-generated mix (~50 items)". Large lists show the
  first 200 items plus "and N more".
- A link with both `v=` and `list=` downloads the single video by default; the media card shows
  "Part of a playlist — Download playlist instead".
- Playlist view: checkboxes (all selected) and a range input (e.g. `1-10,15`); generic formats (Best
  original audio, MP3 320, …) with the total estimated size; per-item status (✓ / ✗ with reason /
  in progress) plus overall progress; `ignoreerrors` so one failure doesn't stop the rest.
- Default file names `%(playlist_index)02d - %(title)s.%(ext)s`.
- Delivery:
  - Chromium: `showDirectoryPicker()` at click time; each item is fetched from
    `/api/jobs/{id}/items/{n}/file` as soon as it is ready, written into the folder, then deleted on
    the server, so server disk use stays at about one item.
  - Fallback: `GET /api/jobs/{id}/zip` streams a ZIP (stored, no compression) built on the fly with `zipfile`.
- Polish:
  - Recent downloads (localStorage, last 10: title, format, time, link to probe again).
  - Final accessibility pass and Lighthouse (target ≥ 95 performance and accessibility).
  - README with screenshots; re-measure every NFR budget into `docs/perf.md`.

## Acceptance criteria

- [x] A 100-item playlist lists in < 5 s. (1.8–2.2 s in the container; network outliers noted in
      `docs/perf.md`.)
- [x] Folder delivery works in Chromium; server disk use stays bounded (≈ one item) during the run.
      (Built-in browser with the folder picker replaced by an OPFS folder, live; peak `du` 22.9–24.4
      MB with 9–10 MB items: the item downloading plus at most one finished item.)
- [x] The ZIP fallback works in Firefox. (Firefox isn't installed: the fallback path ran in the
      built-in browser, which has no folder picker; the live ZIP was checked with `zipfile` and
      Windows' `tar`. A real Firefox run is left to the owner.)
- [x] A failing item is reported and the others still download. (Live: a private video in the
      list; offline: a feed entry pointing at a missing file.)
- [x] Every NFR budget re-measured and recorded; all within budget or explained (`docs/perf.md`).
- [x] Lighthouse ≥ 95 (performance, accessibility) recorded: 99–100 / 100.
- [x] Lint, format and tests pass. Merged to `main` and tagged `v1.0.0`.

## As built (deviations recorded in `docs/progress.md`)

- Items run in the job's worker one after another with our own loop (`download.run_playlist`),
  each like a job from a link, instead of yt-dlp's playlist loop with `ignoreerrors`: per-item
  events, errors and the wait for room come for free, and every More option applies per item.
- "About one item" means the item downloading plus at most one finished item waiting for the
  browser (`AHEAD = 1`), so the next download overlaps the fetch.
- Folder delivery saves into a new folder named after the playlist inside the chosen one.
- File names: `%(playlist_index)0Nd - %(title,id).110B.%(ext)s`, N = digits of the list's length
  (at least 2), so 100+ items still sort.
- Lists are capped at 1000 items, mixes at 50; the response carries the first 200 items plus every
  duration; the rest are picked through the range.
- New: `a:best:orig` (best original audio for every item), error codes `playlist_failed` and
  `zip_busy`, the `item` event, ADR-0012 (cached preprocessed player for Deno).

## Commits (suggested)

`feat(probe): add fast playlist listing` · `feat(jobs): download playlist items with per-item events` ·
`feat(api): add per-item file and zip delivery` · `feat(ui): add playlist view and folder delivery` ·
`feat(ui): add recent downloads` · `docs: add screenshots and final performance report`
