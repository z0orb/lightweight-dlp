"""Link cleanup: turn a pasted link into the plain URL yt-dlp should see (FR-02).

Pure functions, no I/O. YouTube links become ``https://www.youtube.com/watch?v=<id>``; a ``list=``
parameter is kept aside as a playlist hint (``playlist_url`` lists it, Phase 7). Other sites pass
through trimmed (http/https only).
"""

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_URL_LENGTH = 2048

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{2,64}")

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
_SHORT_HOSTS = {"youtu.be", "www.youtu.be"}

# Path prefixes that carry the video ID as the next path segment.
_ID_PATHS = {"shorts", "live", "embed", "v", "e"}

# Query parameters dropped from YouTube links. ``utm_*`` is handled by prefix.
_DROPPED_PARAMS = {
    "list",
    "index",
    "t",
    "start",
    "si",
    "pp",
    "feature",
    "ab_channel",
    "app",
    "playnext",
    "start_radio",
    "rv",
}


class InvalidUrl(ValueError):
    """The input is not a usable http(s) link."""


@dataclass(frozen=True, slots=True)
class NormalizedUrl:
    canonical: str
    site: str
    video_id: str | None = None
    playlist_id: str | None = None
    is_mix: bool = False
    removed_parts: tuple[str, ...] = field(default=())

    @property
    def is_youtube(self) -> bool:
        return self.site == "youtube"

    @property
    def is_playlist_only(self) -> bool:
        """A playlist link with no video in it (``/playlist?list=…``)."""
        return self.playlist_id is not None and self.video_id is None

    @property
    def playlist_url(self) -> str | None:
        """The link that lists the playlist (Phase 7), or ``None`` without one.

        Auto-generated mixes (``RD…``) only exist next to their seed video, so they keep the
        ``watch?v=…&list=…`` form; ``/playlist?list=RD…`` is "unviewable" on YouTube.
        """
        if not self.playlist_id:
            return None
        if self.is_mix and self.video_id:
            return f"https://www.youtube.com/watch?v={self.video_id}&list={self.playlist_id}"
        return f"https://www.youtube.com/playlist?list={self.playlist_id}"


def normalize(url: str) -> NormalizedUrl:
    """Clean a pasted link. Raises :class:`InvalidUrl` if it can't be used."""
    text = url.strip() if isinstance(url, str) else ""
    if not text:
        raise InvalidUrl("empty link")
    if len(text) > MAX_URL_LENGTH:
        raise InvalidUrl("link is too long")
    if any(ch.isspace() for ch in text):
        raise InvalidUrl("link contains spaces")

    parts = urlsplit(text)
    if not parts.scheme and _looks_like_youtube(text):
        # "youtu.be/abc" or "www.youtube.com/watch?v=…" pasted without a scheme.
        parts = urlsplit("https://" + text)

    if parts.scheme.lower() not in ("http", "https"):
        raise InvalidUrl("only http and https links are supported")
    try:
        host = (parts.hostname or "").lower()
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        raise InvalidUrl("malformed host") from None
    if not host or "." not in host.strip("."):
        raise InvalidUrl("missing host")

    if host in _YOUTUBE_HOSTS or host in _SHORT_HOSTS:
        return _normalize_youtube(parts, host)
    return NormalizedUrl(canonical=text, site=host.removeprefix("www."))


def site_name(url: str | None) -> str:
    """A short name for the site of a link, for texts like "Downloading from YouTube"."""
    try:
        site = normalize(url or "").site
    except InvalidUrl:
        return "the site"
    return "YouTube" if site == "youtube" else site


def _looks_like_youtube(text: str) -> bool:
    host = text.split("/", 1)[0].split("?", 1)[0].lower()
    return host in _YOUTUBE_HOSTS or host in _SHORT_HOSTS


def _normalize_youtube(parts, host: str) -> NormalizedUrl:
    query = parse_qsl(parts.query, keep_blank_values=True)
    params = dict(query)
    segments = [s for s in parts.path.split("/") if s]

    video_id: str | None = None
    if host in _SHORT_HOSTS:
        video_id = segments[0] if segments else None
        if video_id is None:
            raise InvalidUrl("youtu.be link without a video")
    elif segments[:1] == ["watch"]:
        video_id = params.get("v")
        if video_id is None and "list" not in params:
            raise InvalidUrl("watch link without a video")
    elif len(segments) >= 2 and segments[0] in _ID_PATHS:
        video_id = segments[1]

    if video_id is not None and not _VIDEO_ID.fullmatch(video_id):
        raise InvalidUrl("malformed video id")

    playlist_id = params.get("list") or None
    if playlist_id is not None and not _PLAYLIST_ID.fullmatch(playlist_id):
        playlist_id = None

    removed = [key for key, _ in query if key != "v" and _is_dropped(key)]
    if parts.fragment:
        removed.append("#" + parts.fragment)

    if video_id is not None:
        canonical = f"https://www.youtube.com/watch?v={video_id}"
    elif playlist_id is not None and segments[:1] in (["playlist"], ["watch"]):
        canonical = f"https://www.youtube.com/playlist?list={playlist_id}"
        removed = [key for key in removed if key != "list"]
    else:
        # Channels, handles, search pages …: keep the path, drop only the tracking extras.
        kept = [(k, v) for k, v in query if not _is_dropped(k)]
        canonical = urlunsplit(("https", "www.youtube.com", parts.path, urlencode(kept), ""))
        playlist_id = None

    return NormalizedUrl(
        canonical=canonical,
        site="youtube",
        video_id=video_id,
        playlist_id=playlist_id,
        is_mix=bool(playlist_id and playlist_id.startswith("RD")),
        removed_parts=tuple(removed),
    )


def _is_dropped(key: str) -> bool:
    return key in _DROPPED_PARAMS or key.startswith("utm_")
