# ADR-0006 — Plain HTML/CSS/JS frontend without a build step

- Status: Accepted
- Date: 2026-12-12

## Context

The UI is one screen with a handful of states, plus a settings dialog and an options dialog. The
Performance driver asks for a tiny frontend; the Usability driver asks for a clear, fast UI.

## Decision

Plain HTML, one CSS file and a few native ES modules; an inline SVG icon sprite; the system font
stack. No framework, no bundler, no node_modules. At startup the server computes a content hash for
each asset and writes it into the asset URLs in `index.html`; assets are served with
`Cache-Control: public, max-age=31536000, immutable`, `index.html` with `no-cache`.

## Consequences

- First load ≤ 30 KB compressed (NFR-P3); repeat visits download only the ~2 KB page.
- No toolchain to install or keep updated; what is in the repo is what is served.
- State management is hand-written (a small state machine in `state.js`); the code must stay
  disciplined as the advanced options grow (Phase 6 lazy-loads its own module).
- No minification; gzip/zstd at Caddy keeps transfer sizes small.
