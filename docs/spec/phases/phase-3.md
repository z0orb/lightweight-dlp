# Phase 3 — Primary-flow UI (MVP, tag `v0.1.0`)

**Goal:** the user's eight-step flow works end to end in the browser, fast and clear.

**Depends on:** Phases 1–2. **Branch:** `phase/3-ui`.
**Read first:** `03-ux.md` (all of it), `00-product.md` (FR-01–FR-10, NFR-P3, NFR-U*), `02-api.md`,
ADR-0006, ADR-0007.

## Scope

In:
- `static/index.html` (semantic markup, no inline scripts/styles), `static/app.css` (tokens from
  `03-ux.md`, dark + light), `static/icons.svg` (sprite).
- `static/js/`:
  - `main.js` — boot, global paste listener, `?url=` handling, keyboard shortcuts.
  - `state.js` — UI state machine: `idle → probing → ready → saving → working → transferring → done | error`.
  - `api.js` — fetch wrappers, error shape handling, `EventSource` with reconnect.
  - `ui.js` — rendering of each state (format rows, badge, stepper, progress, log).
  - `save.js` — `showSaveFilePicker` path (called first in the click handler to keep user activation;
    `fetch(file_url)` → byte-counting `TransformStream` → `pipeTo(writable)`) and the `<a download>`
    fallback that waits for the `delivered` event.
- `web/pages.py` — serve `index.html` with content-hashed asset URLs computed at startup; assets
  with `immutable` caching, `index.html` `no-cache`.
- Preferences in localStorage (type, preferred audio option kind, container).
- Footer bookmarklet ("Drag to bookmarks bar").
- `scripts/check_budget.py` — gzip size of the first-load assets; fails above 30 KB.

Out: Settings panel (P6), More options/catalog (P7), playlist UI (P8), login page (P4).

## Acceptance criteria

- [ ] In Chromium (Thorium or the built-in browser): paste
      `https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg&index=3` → cleaned link shown →
      Audio selected, best option preselected with "★ Best quality" → Download → **save dialog appears
      immediately** → stepper + bar + live Details log → green **Download complete** ✓.
- [ ] The same flow works in Firefox via the fallback (save dialog when the file is ready).
- [ ] With defaults the flow takes 2 interactions (paste + Download) plus the save dialog.
- [ ] Cancelling the save dialog returns to Ready without an error.
- [ ] `scripts/check_budget.py` reports ≤ 30 KB compressed; the only external request is the thumbnail.
- [ ] Keyboard-only run-through works (Tab/Enter/Esc); focus is always visible; AA contrast in both themes.
- [ ] Layout works at 360 px width without horizontal scrolling.
- [ ] Error states shown for an invalid link and an unavailable video, with Details auto-opened and Copy log.
- [ ] `?url=` and the bookmarklet open the tool with the link already probed.
- [ ] Verified with built-in browser screenshots at desktop and mobile widths.
- [ ] Merged to `main` and tagged `v0.1.0`.

## Commits (suggested)

`feat(ui): add page shell, design tokens and icon sprite` · `feat(ui): add link input with global paste` ·
`feat(ui): render media preview and format list` · `feat(ui): add download flow with save picker and fallback` ·
`feat(ui): show staged progress with live log` · `feat(ui): add completion and error states` ·
`feat(ui): remember preferences and add bookmarklet` · `build: add frontend size budget check`
