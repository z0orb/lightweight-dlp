"""Base ``YoutubeDL`` parameters and the logger adapter shared by probes and jobs.

Importing this module also turns on yt-dlp's cache of YouTube's *preprocessed player* for the
JavaScript challenge solver (ADR-0012): without it every solve parses the whole player in Deno
(~370 MB, ~6 s); with it only the first solve per player version does (~127 MB, ~3 s after).
The janitor keeps the newest :data:`PLAYER_CACHE_KEEP` cached players.
"""

import ctypes
import ctypes.util
import functools
import logging
import re
import sys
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
PLAYER_CACHE_DIR = "challenge-solver"  # yt-dlp's cache section for the solver
PLAYER_CACHE_KEEP = 2  # ~5 MB each; YouTube rotates its player every few days


def enable_player_cache() -> bool:
    """Let yt-dlp keep YouTube's preprocessed player in its cache folder (off upstream only
    because yt-dlp never deletes old ones; :func:`prune_player_cache` does). ``False`` when this
    yt-dlp version has no such switch: then nothing changes."""
    try:
        from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
    except ImportError:
        return False
    if not hasattr(EJSBaseJCP, "_ENABLE_PREPROCESSED_PLAYER_CACHE"):
        return False
    EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE = True
    return True


def prune_player_cache(settings: Settings, keep: int = PLAYER_CACHE_KEEP) -> int:
    """Delete all but the newest ``keep`` cached players; returns how many went."""
    folder = cache_dir(settings) / PLAYER_CACHE_DIR
    try:
        players = sorted(
            (p for p in folder.glob("player*") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return 0
    removed = 0
    for old in players[keep:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


PLAYER_CACHE = enable_player_cache()


@functools.cache
def _malloc_trim():
    if not sys.platform.startswith("linux"):
        return None
    try:
        return ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6").malloc_trim
    except OSError, AttributeError:
        return None  # not glibc (musl has no malloc_trim)


def release_memory() -> None:
    """Give memory freed by an extraction back to the system (glibc only; a no-op elsewhere).

    An extraction handles a few large strings (the page, YouTube's ~5 MB cached player); glibc
    keeps such freed blocks in the heap, which kept the idle server ~10 MB larger after a probe.
    """
    trim = _malloc_trim()
    if trim is not None:
        trim(0)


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
