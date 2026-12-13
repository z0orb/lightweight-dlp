"""Map yt-dlp exceptions and messages to the error codes in ``docs/spec/02-api.md``."""

import re
from dataclasses import dataclass

from yt_dlp.utils import DownloadError, GeoRestrictedError, UnsupportedError, UserNotLive

# code -> (HTTP status, message shown to the user, hint)
ERRORS: dict[str, tuple[int, str, str]] = {
    "bad_request": (400, "The request was malformed.", "Reload the page and try again."),
    "bad_host": (
        400,
        "This address isn't allowed.",
        "Open the tool at http://127.0.0.1:8000, or add the name to LDLP_ALLOWED_HOSTS.",
    ),
    "forbidden_origin": (
        403,
        "This request came from another website.",
        "Use the tool from its own page.",
    ),
    "unsupported_media_type": (
        415,
        "The request must be sent as JSON.",
        "Reload the page and try again.",
    ),
    "invalid_url": (
        400,
        "That doesn't look like a link.",
        "Paste a full link starting with https://",
    ),
    "unsupported": (
        422,
        "yt-dlp doesn't support this site or link.",
        "Check the link, or try the page the video is on.",
    ),
    "playlist_unsupported": (
        422,
        "This link is a playlist, not a single video.",
        "Paste the link in the link box to see the playlist's items.",
    ),
    "playlist_failed": (
        422,
        "None of the playlist's items could be downloaded.",
        "Open Details to see why each one failed.",
    ),
    "zip_busy": (
        409,
        "The ZIP is already being downloaded.",
        "Wait for that download to finish.",
    ),
    "unavailable": (422, "This video isn't available.", "It may have been removed or blocked."),
    "private": (422, "This video is private.", "Only the uploader can see it."),
    "age_restricted": (
        422,
        "YouTube requires sign-in for this video (age restricted).",
        "Add a cookies file in Settings.",
    ),
    "bot_check": (
        422,
        "YouTube wants this server to prove it isn't a bot.",
        "Add a cookies file or a proxy in Settings, or try again later.",
    ),
    "not_started": (
        422,
        "This live stream or premiere hasn't started yet.",
        "Try again once it has started.",
    ),
    "geo_blocked": (
        422,
        "This video isn't available in the server's country.",
        "Set a proxy in Settings.",
    ),
    "network": (502, "Couldn't reach the site.", "Check the server's connection and try again."),
    "too_large": (422, "The file is larger than the server's limit.", "Pick a smaller format."),
    "disk_full": (507, "The server is low on disk space.", "Try again later or free up space."),
    "busy": (503, "The server is busy getting other videos.", "Try again in a moment."),
    "probe_expired": (
        404,
        "The video info has expired.",
        "The page fetches it again automatically.",
    ),
    "invalid_option": (422, "That option isn't allowed.", "See the reason next to the option."),
    "not_found": (404, "This download doesn't exist.", "Start the download again."),
    "not_ready": (409, "The file isn't ready yet.", "Wait until the download has finished."),
    "expired": (410, "The file is no longer available.", "Start the download again."),
    "restarting": (
        503,
        "The server is restarting to finish a yt-dlp update.",
        "Try again in a few seconds.",
    ),
    "update_running": (409, "A yt-dlp update is already running.", "Wait until it has finished."),
    "update_failed": (
        502,
        "The yt-dlp update failed.",
        "The current version stays in use. Check the log and try again later.",
    ),
    "invalid_cookies": (
        422,
        "That isn't a usable cookies.txt file.",
        "Export the cookies in Netscape format (cookies.txt) and try again.",
    ),
    "invalid_proxy": (
        422,
        "That isn't a valid proxy address.",
        "Use http://, https:// or socks5:// followed by host:port.",
    ),
    "setting_locked": (
        409,
        "This setting is fixed by the server's environment.",
        "Change or remove the LDLP_* variable and restart the server.",
    ),
    "cancelled": (499, "Download cancelled.", ""),  # only sent as an SSE event, never as HTTP
    "internal": (500, "Something went wrong on the server.", "Open Details and copy the log."),
}

# Checked in order; the first match wins. More specific patterns come first ("Private video. Sign
# in …" is private, not a sign-in problem; "not available in your country" is geo, not unavailable).
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (code, re.compile(pattern, re.IGNORECASE))
    for code, pattern in [
        ("disk_full", r"No space left on device|\[Errno 28\]|disk full"),
        ("too_large", r"larger than max-filesize|File is larger than"),
        ("bot_check", r"not a bot|captcha|HTTP Error 429|Too Many Requests|rate-limited|"
                      r"content isn't available, try again later"),
        ("private", r"private video|video is private"),
        ("age_restricted", r"confirm your age|age[- ]restricted|inappropriate for some users"),
        ("geo_blocked", r"in your country|from your location|geo[- ]?restrict"),
        ("not_started", r"live event will begin|premieres? (?:in|will begin)|"
                        r"scheduled to (?:start|begin)|waiting for (?:scheduled )?(?:stream|video)|"
                        r"is not currently live|not live yet|stream (?:has not|hasn't) started"),
        ("unsupported", r"Unsupported URL|is not a valid URL|"
                        r"no suitable (?:extractor|InfoExtractor)"),
        ("unavailable", r"video unavailable|video is (?:no longer available|unavailable)|"
                        r"has been removed|been terminated|no longer available|members[- ]only|"
                        r"join this channel|HTTP Error 404|HTTP Error 410|requested format is not "
                        r"available|no video formats found|This video is DRM protected"),
        ("network", r"Unable to download (?:webpage|API page|JSON)|urlopen error|timed out|"
                    r"getaddrinfo failed|Name or service not known|name resolution|"
                    r"Failed to resolve|Connection (?:refused|reset|aborted)|"
                    r"Remote end closed|SSL: |CERTIFICATE_VERIFY_FAILED|TransportError|"
                    r"Network is unreachable|No route to host|HTTP Error 5\d\d"),
    ]
]  # fmt: skip

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_MAX_DETAIL = 500


@dataclass(frozen=True, slots=True)
class LdlpError(Exception):
    """An error with a code from the API contract, ready to be sent to the client."""

    code: str
    detail: str = ""
    message: str | None = None
    hint: str | None = None

    @property
    def status(self) -> int:
        return ERRORS[self.code][0]

    def to_dict(self) -> dict[str, str]:
        _, message, hint = ERRORS[self.code]
        body = {"code": self.code, "message": self.message or message, "hint": self.hint or hint}
        if self.detail:
            body["detail"] = self.detail
        return body

    def __str__(self) -> str:
        return f"{self.code}: {self.detail}" if self.detail else self.code


def classify_message(message: str) -> str:
    """Return the error code for a yt-dlp error message (``internal`` if nothing matches)."""
    for code, pattern in _PATTERNS:
        if pattern.search(message):
            return code
    return "internal"


def from_exception(exc: BaseException) -> LdlpError:
    """Turn an exception raised by yt-dlp (or around it) into an :class:`LdlpError`."""
    if isinstance(exc, LdlpError):
        return exc
    detail = _detail(exc)
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return LdlpError("disk_full", detail)

    # DownloadError wraps the original exception in exc_info.
    cause = exc
    if isinstance(exc, DownloadError) and exc.exc_info and exc.exc_info[1] is not None:
        cause = exc.exc_info[1]
    if isinstance(cause, GeoRestrictedError):
        return LdlpError("geo_blocked", detail)
    if isinstance(cause, UnsupportedError):
        return LdlpError("unsupported", detail)
    if isinstance(cause, UserNotLive):
        return LdlpError("not_started", detail)
    return LdlpError(classify_message(detail), detail)


def _detail(exc: BaseException) -> str:
    text = _ANSI.sub("", str(exc)).strip()
    if text.startswith("ERROR:"):
        text = text.removeprefix("ERROR:").strip()
    return text if len(text) <= _MAX_DETAIL else text[: _MAX_DETAIL - 1] + "…"
