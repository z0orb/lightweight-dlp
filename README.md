# lightweight-dlp

A lightweight, self-hosted web GUI for [yt-dlp](https://github.com/yt-dlp/yt-dlp), built for a
low-spec VPS and focused on getting audio out of YouTube with as few clicks as possible:

1. Paste a link (Ctrl+V anywhere on the page) — it is cleaned to the plain video URL.
2. Audio is selected and the best-quality stream is preselected and highlighted.
3. Click **Download** — your browser asks where to save, progress is shown live, and you get a green
   **Download complete** check at the end.

Everything else yt-dlp can do is available behind *More options* and *All yt-dlp options*.

> **Status:** under construction — see [`docs/progress.md`](docs/progress.md).

## Stack

Python 3.14 · Starlette + uvicorn · yt-dlp (as a library) · ffmpeg · Deno · plain HTML/CSS/JS
(no build step) · Docker. It runs in Docker Desktop on a local PC at `http://127.0.0.1:8000` for now,
and later on a VPS behind Caddy. Reasons are recorded in [`docs/adr/`](docs/adr/).

## Development

Requirements: [uv](https://docs.astral.sh/uv/), ffmpeg and Deno on `PATH`.

```powershell
uv sync
uv run python -m ldlp serve --reload
```

Then open <http://127.0.0.1:8000>.

```powershell
uv run pytest
uv run ruff check
```

## Documentation

- [Product requirements](docs/spec/00-product.md)
- [Architecture](docs/spec/01-architecture.md)
- [API contract](docs/spec/02-api.md)
- [UX spec](docs/spec/03-ux.md)
- [Security](docs/spec/04-security.md)
- [Operations](docs/spec/05-ops.md)
- [Phase plan](docs/spec/phases/)
- [Session handoff log](HANDOFF.md)
- [Contributing](CONTRIBUTING.md)

## License

[MIT](LICENSE). yt-dlp itself is released under the Unlicense; ffmpeg and Deno keep their own
licenses.
