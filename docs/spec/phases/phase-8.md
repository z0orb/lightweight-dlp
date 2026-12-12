# Phase 8 — Access control & hardening (VPS track)

> **VPS track — run when the VPS is bought** (ADR-0010). Until then the tool runs in local mode
> (Docker, loopback only) without login. This phase can be slotted in any time after Phase 4.

**Goal:** the app is safe to expose on a public VPS: only the owner can use it, and it can't be
turned against the host or its network.

**Depends on:** Phase 4 (plus whichever local-track phases are already done). **Branch:** `phase/8-auth`.
**Read first:** `04-security.md` (all except the option guard), `02-api.md` (conventions), FR-13, ADR-0010.

## Scope

In:
- `web/auth.py` — scrypt hashing helpers; `python -m ldlp hash-password` (prompts twice, prints the
  hash); HMAC-signed stateless session cookie; `GET/POST /login`, `POST /logout`; per-IP login
  throttling; auth middleware (pages → redirect to `/login`, API/SSE → `401`).
- `static/login.html` (+ CSS reuse, no inline script) — password field, "Remember me for 30 days"
  (checked by default), clear error text.
- `web/security.py` (extends Phase 3's Host/Origin baseline) — security headers middleware (CSP etc.),
  request body size limits, SSRF guard used by `/api/probe` and `/api/jobs` (resolve host, reject
  private/loopback/link-local/multicast/reserved/metadata addresses for IPv4 and IPv6).
- Config: `LDLP_AUTH` (`required` by default, or `off`), `LDLP_PASSWORD_HASH`, `LDLP_SECRET_KEY`,
  `LDLP_SECURE_COOKIES`, `LDLP_SSRF_GUARD`.
  - With `LDLP_AUTH=required` the app **refuses to start** without a password hash and secret.
  - Local compose already sets `LDLP_AUTH=off` (Phase 4), so local mode stays login-free.
- Test configuration allow-lists the local test server so the Phase 2 integration test still passes.

Out: cookies.txt/proxy settings (P5), option guard (P6).

## Acceptance criteria

- [ ] Without a session: `GET /` → `302 /login`; `POST /api/probe` and the SSE endpoint → `401`.
- [ ] Correct password → session cookie with `HttpOnly`, `Secure`, `SameSite=Lax`, 30-day expiry;
      sessions survive a server restart and are invalidated when the secret changes; logout clears it.
- [ ] The 6th wrong password within 15 minutes → `429` with `Retry-After`.
- [ ] With `LDLP_AUTH=required` and no password hash, startup fails with a clear message; with
      `LDLP_AUTH=off` (local compose) the app runs without login.
- [ ] A `POST` with a foreign `Origin` → `403`, also when logged in (Phase 3 baseline still enforced).
- [ ] The full UI works under the CSP (no console CSP violations).
- [ ] The SSRF guard rejects `http://127.0.0.1/`, `http://169.254.169.254/`, `http://10.0.0.1/`,
      `http://[::1]/`, and hostnames resolving to them; YouTube links pass.
- [ ] Tests cover all of the above. Lint, format and tests pass.

## Commits (suggested)

`feat(auth): add password hashing and hash-password command` · `feat(auth): add signed session cookie and login page` ·
`feat(auth): throttle failed logins` · `feat(core): add security headers and origin check` ·
`feat(core): add ssrf guard for submitted links` · `test(auth): cover login, session and guard behaviour`
