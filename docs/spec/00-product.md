# 00 — Product requirements

Status: **Accepted** (2026-12-12). Changes go through a `docs(spec): ...` commit.

## Vision

A personal, self-hosted web GUI for yt-dlp that runs comfortably on a cheap, low-spec VPS next to
other tools, and gets audio out of YouTube in two interactions. Every yt-dlp capability stays
reachable, but out of the way.

## User

One person (the owner), using a Chromium-based browser (Thorium) on desktop, occasionally a phone.
The browser is set to *ask where to save each file*.

## Operating modes (ADR-0010)

- **Now — local mode:** until the VPS is bought, the tool runs in Docker (Docker Desktop) on the
  owner's Windows PC, published only on `http://127.0.0.1:8000`. No login.
- **Later — server mode:** the same image on a low-spec VPS with Docker Compose behind Caddy, with login.
- Development happens natively on Windows (`uv run`), which isn't the daily way to use the tool.

Phases run in two tracks: the **local track** (Phases 0–7, in order) now, and the **VPS track**
(Phases 8–9) when the VPS is bought.

## Primary flow (the user's words, kept as the reference scenario)

1. Find a video whose audio should be downloaded.
2. Copy its link — including extras like `&list=RDFUyIG3jXTwg&index=3` — and the tool reduces it to
   the plain video link.
3. Choose Video or Audio.
4. Choose the format, with the expected file size shown.
5. The best possible audio quality is highlighted.
6. Press Download; the browser asks where to save.
7. A progress bar with details of what is happening (to debug when something goes wrong).
8. On completion: **Download complete** with a green checkmark.

## Architectural drivers

1. **Performance** — lightweight and fast on a slow VPS: low idle memory, no heavy frameworks, a tiny
   frontend without unnecessary visual effects.
2. **Usability** — every button, option and interaction is clear at a glance; as few interactions as
   possible to get a result, without flooding the screen with controls.

When the two conflict, prefer the option that keeps the primary flow fast *and* simple; push
complexity into collapsed advanced sections.

## Functional requirements

| ID | Requirement | Phase |
|---|---|---|
| FR-01 | A link can enter by the input box, a **global Ctrl+V anywhere on the page**, or a `?url=` query parameter (bookmarklet). Pasting or pressing Enter starts the probe automatically; there is no "Fetch" button | P3 |
| FR-02 | **Link cleanup.** YouTube links become `https://www.youtube.com/watch?v=<id>`, dropping `list`, `index`, `t`, `si`, `pp`, `feature` and other extras. Handled forms: `youtu.be`, `m.`, `music.`, `/shorts/`, `/live/`, `/embed/`, `/v/`, `youtube-nocookie.com`. The cleaned link is shown to the user. A `list=` parameter is remembered as a playlist hint (FR-12). Non-YouTube links pass through trimmed (http/https only) | P1 |
| FR-03 | Media preview: thumbnail (`mqdefault`, loaded straight from i.ytimg.com), title, channel, duration | P1/P3 |
| FR-04 | Type toggle **Audio \| Video**. Defaults to Audio; the last choice is remembered | P3 |
| FR-05 | Format list with **estimated file size**. Audio: original streams (no re-encode) plus conversions (MP3 320/V0/192/128, M4A, FLAC, WAV, Vorbis, Opus). Video: one row per resolution plus a container choice (MP4 / MKV / WebM). Estimated sizes are prefixed "~" | P1/P3 |
| FR-06 | **Best audio quality highlighted** with a "★ Best quality" badge on the stream yt-dlp itself would choose for `bestaudio` (computed with yt-dlp's format selector). Preselected unless the user has a saved preference; the badge always stays on the best option | P1/P3 |
| FR-07 | The Download button shows type and size ("Download audio · 3.9 MB") and opens the save dialog (ADR-0007) | P3 |
| FR-08 | Progress view: stage stepper (Getting info → Downloading → Converting → Saving to device), current stage's bar, % / bytes / speed / ETA, a **live "Details" log** (opens on its own on error), and Cancel | P2/P3 |
| FR-09 | On completion: **"Download complete" with a green check**, file name and size, and "Download another" (resets and focuses the input) | P3 |
| FR-10 | Errors: plain-language message, suggested fix, raw log, "Try again" and "Copy log" | P1–P3 |
| FR-11 | Advanced: curated "More options", searchable "All yt-dlp options" catalog, validated raw-flags box | P6 |
| FR-12 | Playlists: item list, selection or range, per-item progress, saved into a chosen folder (Chromium) or as a streamed ZIP (fallback) | P7 |
| FR-13 | Single-user password login with 30-day "remember me". Required in server mode; off in local mode (`LDLP_AUTH=off`) | P8 (VPS track) |
| FR-14 | Settings: versions, in-app yt-dlp update (stable/nightly, rollback), cookies.txt management, proxy, optional PO-token provider | P5 |
| FR-15 | Audio gets **cover art and metadata embedded by default** (can be turned off). File names are always valid on Windows (`windowsfilenames`) | P2/P6 |

## Non-functional requirements (budgets)

| ID | Budget | Verified in |
|---|---|---|
| NFR-P1 | App container memory while idle (after one probe) **≤ 80 MB**, as the cgroup's working set (`anon + kernel + shmem`) | P4, P7, P9 |
| NFR-P2 | Peak memory for one audio job (server + worker + ffmpeg + deno) **≤ 300 MB**, as the peak of the cgroup's working set sampled during the job | P4, P7, P9 |
| NFR-P3 | First page load **≤ 30 KB compressed** (HTML+CSS+JS+icons); 0 web fonts; 0 third-party scripts; option catalog loaded only when opened | P3, P6, P7 |
| NFR-P4 | Endpoints that don't call yt-dlp: p95 < 20 ms on 1 vCPU. Cached probe of the same link < 50 ms | P1, P4 |
| NFR-P5 | No second extraction for a download within the probe cache lifetime (15 min) | P2 |
| NFR-P6 | Target VPS: 1 vCPU / 1 GB RAM / 10–20 GB disk. Tested locally under `cpus: 1, mem_limit: 512m` | P4, P9 |
| NFR-U1 | Primary flow with defaults: **2 interactions** (paste + Download) plus the save dialog | P3 |
| NFR-U2 | Every control has a visible text label; each screen state has exactly one primary (filled) button | P3 |
| NFR-U3 | At most ~7 choices visible in the primary flow; advanced options collapsed by default | P3, P6 |
| NFR-U4 | Fully keyboard-operable; WCAG AA contrast; progress announced via `aria-live`; `prefers-reduced-motion` respected; works at 360 px width | P3, P7 |
| NFR-R1 | A failed or crashed job never brings the server down | P2 |
| NFR-M1 | yt-dlp can be updated without rebuilding the image | P5 |

The memory budgets (NFR-P1, NFR-P2) and the VPS profile (NFR-P6) are first measured in Phase 4, in the
local container under the same `cpus: 1, mem_limit: 512m` limits the VPS will use. They are re-checked
in Phase 7 and on the real VPS in Phase 9.

Memory means the cgroup's *working set* (`anon + kernel + shmem` from `memory.stat`): what the
processes hold and can't give back without swapping. `docker stats` and `memory.peak` also count page
cache (the ffmpeg, ffprobe and Deno binaries alone are ~460 MB), which the kernel drops under pressure,
so they overstate it; `docs/perf.md` records both views (changed in Phase 4).

## Out of scope

- Multiple users, sharing links with other people, public access.
- A server-side download history or media library (history lives in the browser only).
- Native mobile apps; browser extensions (a bookmarklet covers the quick-launch need).
- Transcoding farms, scheduling or subscriptions to channels.
