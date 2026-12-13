"""The proxy setting: checking an address and testing it through yt-dlp's networking (Phase 5)."""

import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

SCHEMES = ("http", "https", "socks5", "socks5h", "socks4", "socks4a")
TEST_URL = "https://www.youtube.com/generate_204"
TEST_TIMEOUT_S = 15
MAX_LENGTH = 500
MASK = "•••"


class ProxyError(ValueError):
    """Not a usable proxy address; ``str()`` is the reason, ready to show."""


def normalize(value: object) -> str | None:
    """Check a proxy address from the user. ``""``/``None`` mean no proxy."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProxyError("The proxy must be text.")
    text = value.strip()
    if not text:
        return None
    if len(text) > MAX_LENGTH or any(c.isspace() or ord(c) < 32 for c in text):
        raise ProxyError("The proxy address can't contain spaces.")
    parts = urlsplit(text)
    if parts.scheme.lower() not in SCHEMES:
        raise ProxyError(
            "Start the proxy with http://, https:// or socks5:// (e.g. socks5://host:1080)."
        )
    try:
        port = parts.port
    except ValueError:
        raise ProxyError("The proxy's port isn't a number between 1 and 65535.") from None
    if not parts.hostname:
        raise ProxyError("The proxy address needs a host, e.g. socks5://host:1080.")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ProxyError("The proxy address is only scheme://host:port (with an optional user).")
    del port
    return urlunsplit((parts.scheme.lower(), parts.netloc, "", "", ""))


def mask(proxy: str | None) -> str | None:
    """The address with its password hidden, for showing it in the browser."""
    if not proxy:
        return None
    parts = urlsplit(proxy)
    if parts.password is None:
        return proxy
    user, _, host = parts.netloc.rpartition("@")
    name = user.split(":", 1)[0]
    return urlunsplit((parts.scheme, f"{name}:{MASK}@{host}", "", "", ""))


def test(proxy: str, timeout: float = TEST_TIMEOUT_S) -> dict[str, Any]:
    """Reach YouTube through the proxy with yt-dlp's own request handlers (blocking).

    Returns ``{"ok": True, "ms": 123}`` or ``{"ok": False, "message": "…"}``."""
    from yt_dlp import YoutubeDL
    from yt_dlp.networking import Request

    from ldlp.ytdlp.base import CollectingLogger

    params = {
        "quiet": True,
        "no_warnings": True,
        "logger": CollectingLogger(),
        "proxy": proxy,
        "socket_timeout": timeout,
        "cachedir": False,
    }
    started = time.perf_counter()
    try:
        with YoutubeDL(params) as ydl, ydl.urlopen(Request(TEST_URL)) as response:
            status = response.status
    except Exception as exc:
        return {"ok": False, "message": _reason(exc)}
    ms = round((time.perf_counter() - started) * 1000)
    if status not in (200, 204):
        return {"ok": False, "message": f"YouTube answered with HTTP {status} through the proxy."}
    return {"ok": True, "ms": ms}


def _reason(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    text = text.removeprefix("ERROR:").strip()
    return text if len(text) <= 300 else text[:299] + "…"
