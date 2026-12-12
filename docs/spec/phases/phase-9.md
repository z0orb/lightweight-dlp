# Phase 9 — VPS deployment (VPS track)

> **VPS track — run when the VPS is bought, right after Phase 8** (ADR-0010). Release: the next minor
> version at that time.

**Goal:** the image built in Phase 4 runs on the VPS behind a shared Caddy with HTTPS, deployable with
one command, and the budgets hold on the real machine.

**Depends on:** Phase 8 (and Phase 4's image). **Branch:** `phase/9-vps`.
**Read first:** `05-ops.md` (Server mode, Caddy notes, runbook), `04-security.md`, `00-product.md`
(NFR-P1, NFR-P2, NFR-P4, NFR-P6), ADR-0010.

## Scope

In:
- `deploy/compose.server.yaml` — overrides for server mode:
  - no published host port; join the external `edge` network;
  - `LDLP_AUTH=required`, `LDLP_ALLOWED_HOSTS=<domain>`, `LDLP_SECURE_COOKIES=true`;
  - uvicorn `--proxy-headers --forwarded-allow-ips=<edge network>`.
- `deploy/edge/compose.yaml` + `deploy/edge/Caddyfile.example` — the shared Caddy for all the owner's
  tools: automatic HTTPS, HSTS, `encode` limited to HTML/CSS/JS/JSON, `reverse_proxy ldlp:8000`.
- `deploy/.env.example` for server secrets (password hash, secret key, proxy, PO-token provider URL).
- The optional `pot` compose profile (bgutil PO-token provider), if Phase 5 left it for the VPS.
- Complete the server runbook in `docs/spec/05-ops.md`; re-measure on the VPS into `docs/perf.md`.

Out: changes to the image itself (Phase 4), unless the VPS reveals a problem.

## Acceptance criteria

- [ ] On the VPS: `docker compose -f deploy/compose.yaml -f deploy/compose.server.yaml up -d` brings
      the app up `healthy` behind Caddy at `https://<domain>`; the login page appears; after login the
      full primary flow works, including the immediate save dialog.
- [ ] Progress events arrive live through Caddy (not buffered); static assets are compressed;
      `text/event-stream` is not.
- [ ] The app's port isn't reachable from the internet directly; only Caddy's 80/443 are open.
- [ ] Budgets re-measured on the VPS and recorded in `docs/perf.md`: idle ≤ 80 MB, job peak ≤ 300 MB.
- [ ] If YouTube's bot check appears from the VPS's IP, the Phase 5 remedies (cookies, proxy, PO-token
      provider) are tried and the outcome is recorded in `docs/progress.md`.
- [ ] The runbook lets a first VPS deployment be done in under 30 minutes.
- [ ] Merged to `main` and tagged with the next minor version.

## Commits (suggested)

`build(deploy): add server compose overrides` · `build(deploy): add shared caddy edge configuration` ·
`docs(spec): complete server runbook` · `perf: record measurements on the vps`
