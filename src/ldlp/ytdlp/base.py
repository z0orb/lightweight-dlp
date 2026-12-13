"""Base ``YoutubeDL`` parameters and the logger adapter shared by probes and jobs."""

import logging
import re
from pathlib import Path
from typing import Any

from ldlp.config import Settings

log = logging.getLogger("ldlp.ytdlp")

SOCKET_TIMEOUT_S = 20
# The bgutil PO-token provider's HTTP plugin reads its server address from these extractor args.
POT_EXTRACTOR = "youtubepot-bgutilhttp"
_MAX_WARNINGS = 5
_MAX_WARNING_LEN = 300
_PREFIX = re.compile(r"^(?:WARNING|ERROR):\s*")


class CollectingLogger:
    """A yt-dlp ``logger`` that forwards to :mod:`logging` and keeps warnings and errors.

    yt-dlp calls ``debug`` for both debug and ordinary screen output (prefixed ``[debug] `` for
    real debug lines), ``warning`` and ``error``.
    """

    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self.lines: list[str] = []

    def debug(self, msg: str) -> None:
        if not msg.startswith("[debug] "):
            self.lines.append(msg)
        log.debug("%s", msg)

    def info(self, msg: str) -> None:
        self.lines.append(msg)
        log.debug("%s", msg)

    def warning(self, msg: str) -> None:
        text = _clean(msg)
        self.lines.append("WARNING: " + text)
        if len(self.warnings) < _MAX_WARNINGS and text not in self.warnings:
            self.warnings.append(text)
        log.info("yt-dlp warning: %s", text)

    def error(self, msg: str) -> None:
        text = _clean(msg)
        self.lines.append("ERROR: " + text)
        self.errors.append(text)
        log.info("yt-dlp error: %s", text)


def _clean(msg: str) -> str:
    text = _PREFIX.sub("", str(msg).strip())
    return text if len(text) <= _MAX_WARNING_LEN else text[: _MAX_WARNING_LEN - 1] + "…"


def cache_dir(settings: Settings) -> Path:
    return settings.data_dir / "cache"


def cookie_file(settings: Settings) -> Path:
    return settings.data_dir / "secrets" / "cookies.txt"


def base_params(
    settings: Settings, logger: CollectingLogger, *, playlist: bool = False
) -> dict[str, Any]:
    """Parameters every ``YoutubeDL`` instance starts from (architecture spec, base parameters).

    Output template and paths are not set here: jobs always set them themselves.
    """
    params: dict[str, Any] = {
        "quiet": True,
        "noprogress": True,
        "color": {"stdout": "no_color", "stderr": "no_color"},
        "logger": logger,
        "cachedir": str(cache_dir(settings)),
        "windowsfilenames": True,
        "noplaylist": not playlist,
        "max_filesize": settings.max_filesize,
        "socket_timeout": SOCKET_TIMEOUT_S,
        # Deno solves YouTube's JavaScript challenges through yt-dlp-ejs (yt-dlp's default too,
        # spelled out so a changed default can't silently disable it).
        "js_runtimes": {"deno": {}},
    }
    if settings.proxy:
        params["proxy"] = settings.proxy
    if settings.pot_provider_url:
        params["extractor_args"] = {POT_EXTRACTOR: {"base_url": [settings.pot_provider_url]}}
    cookies = cookie_file(settings)
    if cookies.is_file():
        params["cookiefile"] = str(cookies)
    return params
