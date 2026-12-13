"""The page and its assets (ADR-0006).

At startup every asset in ``static/`` is read once, hashed and gzip-compressed in memory:

- Assets are served under ``/assets/<version>/<path>``, where ``<version>`` is a hash over all
  of them, with ``Cache-Control: public, max-age=31536000, immutable``. One version for the whole
  set keeps the ES modules' relative imports (``./api.js``) inside the same versioned folder, so a
  changed module can never be mixed with a cached older one.
- ``index.html`` refers to assets as ``/static/<path>``; those references are rewritten to the
  versioned URL, and the icon sprite (``icons.svg``) is inlined at ``<!-- icons -->``. The page is
  served with ``Cache-Control: no-cache``.
- Responses are sent gzip-compressed when the client accepts it (no proxy in local mode).
"""

import gzip
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from starlette.requests import Request
from starlette.responses import Response

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
INDEX = "index.html"
SPRITE = "icons.svg"
SPRITE_MARKER = "<!-- icons -->"
MEDIA_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".html": "text/html; charset=utf-8",
}
IMMUTABLE = "public, max-age=31536000, immutable"
# Modules imported only when needed (the Settings and All-options dialogs, the playlist view), so
# not part of the first load.
LAZY = frozenset({"js/settings.js", "js/options.js", "js/playlist.js"})
_REFERENCE = re.compile(r'(?P<attr>(?:href|src)=")/static/(?P<path>[\w./-]+)"')


@dataclass(frozen=True, slots=True)
class Asset:
    body: bytes
    gzipped: bytes
    media_type: str

    @classmethod
    def from_bytes(cls, body: bytes, suffix: str) -> Asset:
        return cls(body, gzip.compress(body, compresslevel=9, mtime=0), MEDIA_TYPES[suffix])


@dataclass(frozen=True, slots=True)
class Pages:
    version: str
    index: Asset
    assets: dict[str, Asset]

    @property
    def prefix(self) -> str:
        return f"/assets/{self.version}/"

    def first_load(self) -> dict[str, Asset]:
        """Everything a first visit downloads: the page plus every asset except lazy modules."""
        return {INDEX: self.index, **{k: v for k, v in self.assets.items() if k not in LAZY}}


def build(static_dir: Path = STATIC_DIR) -> Pages:
    """Read, hash and compress the frontend. Raises ``ValueError`` on a broken reference."""
    files = {
        path.relative_to(static_dir).as_posix(): path.read_bytes()
        for path in sorted(static_dir.rglob("*"))
        if path.is_file() and path.suffix in MEDIA_TYPES
    }
    template = files.pop(INDEX).decode("utf-8")
    sprite = files.pop(SPRITE, b"").decode("utf-8")

    digest = hashlib.sha256()
    for name, body in files.items():
        digest.update(name.encode() + b"\0" + body + b"\0")
    version = digest.hexdigest()[:12]

    def rewrite(match: re.Match[str]) -> str:
        path = match["path"]
        if path not in files:
            raise ValueError(f"{INDEX} refers to a missing asset: /static/{path}")
        return f'{match["attr"]}/assets/{version}/{path}"'

    html = _REFERENCE.sub(rewrite, template)
    if sprite:
        html = html.replace(SPRITE_MARKER, re.sub(r"<\?xml[^>]*>\s*", "", sprite).strip(), 1)
    assets = {name: Asset.from_bytes(body, Path(name).suffix) for name, body in files.items()}
    return Pages(version, Asset.from_bytes(html.encode("utf-8"), ".html"), assets)


def _respond(request: Request, asset: Asset, cache_control: str) -> Response:
    headers = {"Cache-Control": cache_control, "Vary": "Accept-Encoding"}
    if "gzip" in request.headers.get("accept-encoding", "").lower():
        headers["Content-Encoding"] = "gzip"
        return Response(asset.gzipped, media_type=asset.media_type, headers=headers)
    return Response(asset.body, media_type=asset.media_type, headers=headers)


async def index(request: Request) -> Response:
    pages: Pages = request.app.state.pages
    return _respond(request, pages.index, "no-cache")


async def asset(request: Request) -> Response:
    pages: Pages = request.app.state.pages
    found = pages.assets.get(request.path_params["path"])
    if request.path_params["version"] != pages.version or found is None:
        return Response("Not found", status_code=404, media_type="text/plain")
    return _respond(request, found, IMMUTABLE)
