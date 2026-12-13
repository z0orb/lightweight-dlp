"""The managed cookies file, ``<data>/secrets/cookies.txt`` (Phase 5, ``04-security.md``).

An upload is checked line by line (Netscape format: 7 tab-separated fields), then loaded with
yt-dlp's own cookie jar before it replaces the current file. The file is written with mode
``0600`` in a ``0700`` folder and is never sent back to the browser; only a summary is.
"""

import contextlib
import os
import time
from dataclasses import dataclass
from pathlib import Path

from ldlp.config import Settings
from ldlp.ytdlp.base import cookie_file

MAX_SIZE = 1024 * 1024
HEADER = "# Netscape HTTP Cookie File"
_HTTPONLY = "#HttpOnly_"
_BOOL = ("TRUE", "FALSE")
_YOUTUBE = ("youtube.com", "google.com")


class CookieFileError(ValueError):
    """The upload isn't a usable cookies.txt; ``str()`` is the reason, ready to show."""


@dataclass(frozen=True, slots=True)
class CookieSummary:
    count: int
    youtube: bool
    uploaded_at: float

    def to_json(self) -> dict:
        return {"count": self.count, "youtube": self.youtube, "uploaded_at": self.uploaded_at}


def parse(raw: bytes) -> tuple[str, int, bool]:
    """Check a Netscape cookies file. Returns ``(text to store, cookie count, has YouTube
    cookies)``; raises :class:`CookieFileError` with a reason the user can act on."""
    if len(raw) > MAX_SIZE:
        raise CookieFileError("The file is larger than 1 MB; a cookies.txt is much smaller.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CookieFileError("The file isn't text. Export the cookies as cookies.txt.") from None
    stripped = text.lstrip()
    if not stripped:
        raise CookieFileError("The file is empty.")
    if stripped[0] in "[{":
        raise CookieFileError(
            "This looks like a JSON export. Export the cookies in Netscape format (cookies.txt)."
        )
    count = 0
    youtube = False
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        if line.startswith(_HTTPONLY):
            line = line[len(_HTTPONLY) :]
        elif not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 7:
            raise CookieFileError(
                f"Line {number} isn't a cookie: it needs 7 fields separated by tabs, "
                f"it has {len(fields)}. Export the cookies in Netscape format (cookies.txt)."
            )
        domain, flag, path, secure, expires, name, _value = fields
        if (
            not domain
            or flag.upper() not in _BOOL
            or not path.startswith("/")
            or secure.upper() not in _BOOL
            or not expires.strip().lstrip("-").isdigit()
            or not name
        ):
            raise CookieFileError(f"Line {number} isn't a valid cookie (Netscape format).")
        count += 1
        host = domain.lstrip(".").lower()
        youtube = youtube or any(host == d or host.endswith("." + d) for d in _YOUTUBE)
    if count == 0:
        raise CookieFileError("The file has no cookies in it.")
    if not lines[0].startswith("# ") or "Cookie File" not in lines[0]:
        text = HEADER + "\n" + text  # yt-dlp (like Python's cookie jar) expects the header
    return text, count, youtube


def _load_with_ytdlp(path: Path) -> None:
    from yt_dlp.cookies import YoutubeDLCookieJar

    try:
        YoutubeDLCookieJar(str(path)).load()
    except Exception as exc:
        raise CookieFileError(f"yt-dlp can't read this file: {exc}") from None


def _write_private(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(text.encode("utf-8"))
    with contextlib.suppress(OSError):  # no-op on Windows
        os.chmod(path, 0o600)


def store(settings: Settings, raw: bytes, clock=time.time) -> CookieSummary:
    """Validate an upload and make it the cookies file. Raises :class:`CookieFileError`."""
    text, count, youtube = parse(raw)
    target = cookie_file(settings)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(target.parent, 0o700)
    staged = target.with_name(target.name + ".new")
    try:
        _write_private(staged, text)
        _load_with_ytdlp(staged)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return CookieSummary(count=count, youtube=youtube, uploaded_at=clock())


def delete(settings: Settings) -> bool:
    """Remove the cookies file. Returns whether there was one."""
    target = cookie_file(settings)
    existed = target.is_file()
    target.unlink(missing_ok=True)
    return existed


def present(settings: Settings) -> bool:
    return cookie_file(settings).is_file()
