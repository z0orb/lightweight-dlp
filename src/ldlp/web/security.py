"""Local safety baseline (``docs/spec/04-security.md`` → Local mode). Phase 8 extends this module.

Checks, in this order, on every HTTP request:

1. ``Host`` must be ``127.0.0.1``, ``localhost`` (any port) or a name in ``LDLP_ALLOWED_HOSTS``,
   else ``400 bad_host``. This blocks DNS rebinding.
2. ``POST``/``PUT``/``PATCH``/``DELETE`` must carry an ``Origin`` (fallback ``Referer``) whose
   host matches the ``Host`` header, else ``403 forbidden_origin``. This blocks CSRF.
3. ``POST`` to ``/api/`` must have ``Content-Type: application/json``, else
   ``415 unsupported_media_type``. Foreign pages can't send that without a CORS preflight, and the
   app never answers preflights.

A plain ASGI middleware, so streamed responses (SSE, file delivery) pass through untouched.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from ldlp.web.api import error_response
from ldlp.ytdlp.errors import LdlpError

LOCAL_HOSTS = ("127.0.0.1", "localhost")
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def split_host(value: str) -> tuple[str, str]:
    """``"Example.com:8000"`` → ``("example.com", "8000")``; IPv6 brackets are kept."""
    value = value.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return "", ""
        name, rest = value[: end + 1], value[end + 1 :]
        return name, rest[1:] if rest.startswith(":") else ""
    name, _, port = value.partition(":")
    return name, port


def _origin_host(headers: Headers) -> str | None:
    """The ``host[:port]`` of ``Origin`` (or ``Referer``), or ``None`` if neither is usable."""
    origin = headers.get("origin")
    if origin is None:
        origin = headers.get("referer")
    if not origin or origin == "null":
        return None
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc or "@" in parts.netloc:
        return None
    return parts.netloc.lower()


def _same_host(a: str, b: str) -> bool:
    """Compare two ``host[:port]`` values. Browsers build ``Origin`` and ``Host`` from the same
    URL, so both leave out a default port the same way."""
    return split_host(a) == split_host(b)


class LocalSafety:
    """ASGI middleware enforcing the Host allow-list, Origin check and JSON-only API POSTs."""

    def __init__(self, app: ASGIApp, allowed_hosts: Iterable[str] = ()) -> None:
        self.app = app
        self.allowed = frozenset((*LOCAL_HOSTS, *(h.lower() for h in allowed_hosts)))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        error = self.check(scope)
        if error is not None:
            await error_response(error)(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def check(self, scope: Scope) -> LdlpError | None:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        name, port = split_host(host)
        if name not in self.allowed or not (port == "" or port.isdigit()):
            return LdlpError("bad_host", f"Host {host!r} is not allowed")
        method = scope["method"]
        if method in UNSAFE_METHODS:
            origin = _origin_host(headers)
            if origin is None or not _same_host(origin, host):
                return LdlpError("forbidden_origin", "Origin doesn't match the host")
        if method == "POST" and scope["path"].startswith("/api/"):
            media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
            if media_type != "application/json":
                return LdlpError("unsupported_media_type", "Content-Type must be application/json")
        return None
