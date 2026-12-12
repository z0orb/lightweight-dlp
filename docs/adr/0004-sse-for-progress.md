# ADR-0004 — Server-Sent Events for progress

- Status: Accepted
- Date: 2026-12-12

## Context

The browser needs live progress, stage changes and log lines while a job runs. Updates only flow from
server to browser.

## Decision

Use **SSE** (`text/event-stream`) via a small hand-written Starlette `StreamingResponse` helper (no
extra package). Each event carries an increasing `id`; a per-job ring buffer (500 events) replays
missed events on reconnect via `Last-Event-ID`. A `: ping` comment every 15 s keeps proxies from
closing idle streams. Progress events are throttled to ≤ 4 per second at the worker.

## Consequences

- Native `EventSource` in the browser with automatic reconnection; no WebSocket handling on either side.
- Works through Caddy as long as the response isn't compressed or buffered (configured in Phase 9).
- Cookie-based auth works because `EventSource` sends same-origin cookies.
