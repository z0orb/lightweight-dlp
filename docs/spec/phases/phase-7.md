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

- [ ] A 100-item playlist lists in < 5 s.
- [ ] Folder delivery works in Chromium; server disk use stays bounded (≈ one item) during the run.
- [ ] The ZIP fallback works in Firefox.
- [ ] A failing item is reported and the others still download.
- [ ] Every NFR budget re-measured and recorded; all within budget or explained.
- [ ] Lighthouse ≥ 95 (performance, accessibility) recorded.
- [ ] Lint, format and tests pass. Merged to `main` and tagged `v1.0.0`.

## Commits (suggested)

`feat(probe): add fast playlist listing` · `feat(jobs): download playlist items with per-item events` ·
`feat(api): add per-item file and zip delivery` · `feat(ui): add playlist view and folder delivery` ·
`feat(ui): add recent downloads` · `docs: add screenshots and final performance report`
