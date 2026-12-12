"""Record a yt-dlp info-JSON fixture for the contract tests (ADR-0009).

Usage::

    uv run python scripts/record_fixture.py <name> <url> [--allow-no-formats]

Writes ``tests/fixtures/<name>.info.json``: the sanitized info dict the probe would see, with stream
URLs, fragments, headers and other bulky keys removed. ``_ldlp.bestaudio`` records the format yt-dlp
itself picks for ``-f bestaudio`` (from an independent selection run) so tests can check ours
against it. ``--allow-no-formats`` records videos without formats (e.g. an upcoming live stream).
"""

import argparse
import copy
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError, ExtractorError
from yt_dlp.version import __version__ as ytdlp_version

from ldlp.config import Settings
from ldlp.ytdlp.base import CollectingLogger, base_params

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"

DROP_TOP = {
    "automatic_captions",
    "subtitles",
    "heatmap",
    "thumbnails",
    "requested_formats",
    "requested_downloads",
    "requested_subtitles",
    "url",
    "manifest_url",
    "http_headers",
    "fragments",
    "downloader_options",
    "cookies",
}
DROP_FORMAT = {
    "url",
    "manifest_url",
    "fragment_base_url",
    "fragments",
    "http_headers",
    "downloader_options",
    "__working",
    "__needs_testing",
    "cookies",
}


def strip(info: dict) -> dict:
    out = {k: v for k, v in info.items() if k not in DROP_TOP}
    if isinstance(out.get("description"), str) and len(out["description"]) > 200:
        out["description"] = out["description"][:200] + "…"
    out["formats"] = [
        {k: v for k, v in f.items() if k not in DROP_FORMAT} for f in out.get("formats") or []
    ]
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("url")
    parser.add_argument("--allow-no-formats", action="store_true")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        params = base_params(Settings(data_dir=Path(tmp)), CollectingLogger())
        if args.allow_no_formats:
            params["ignore_no_formats_error"] = True
        with YoutubeDL(params) as ydl:
            raw = ydl.extract_info(args.url, download=False, process=False)
            info = ydl.sanitize_info(ydl.process_ie_result(copy.deepcopy(raw), download=False))
        try:
            with YoutubeDL({**params, "format": "bestaudio"}) as ydl:
                best = ydl.process_ie_result(copy.deepcopy(raw), download=False).get("format_id")
        except DownloadError, ExtractorError:
            best = None  # no audio-only stream (e.g. a single combined file)

    fixture = strip(info)
    fixture["_ldlp"] = {
        "source_url": args.url,
        "recorded": dt.date.today().isoformat(),
        "ytdlp_version": ytdlp_version,
        "bestaudio": best,
    }
    FIXTURES.mkdir(parents=True, exist_ok=True)
    path = FIXTURES / f"{args.name}.info.json"
    path.write_text(json.dumps(fixture, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {path} ({path.stat().st_size} bytes, {len(fixture['formats'])} formats, "
          f"bestaudio={best})")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
