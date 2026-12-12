# ADR-0005 — No database

- Status: Accepted
- Date: 2026-12-12

## Context

There is one user. State consists of short-lived jobs, a handful of settings, and an optional
download history.

## Decision

- Jobs and probe results live in memory with expiry times.
- Settings (proxy, update channel, …) are a small JSON file, `/data/settings.json`; environment
  variables override it.
- Download history is kept in the browser's localStorage only.

## Consequences

- No database process, driver or migrations — less memory and fewer moving parts.
- Restarting the app drops in-flight jobs (acceptable for a single user; the UI shows the error and
  offers Try again).
- If multi-user or server-side history is ever needed, this ADR must be superseded.
