"""Job spec (option ID + options) → ``YoutubeDL`` params (architecture spec, "Format option IDs").

The option tables in :mod:`ldlp.ytdlp.formats` (``CONVERSIONS``, ``VIDEO_FORMAT*``, ``VIDEO_SORT``)
are the single source for both the probe's size estimates and the download, so they agree.

The server always controls the output template and paths: every file a job writes lands in its own
job folder (``04-security.md``).
"""

import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.ffmpeg import FFmpegExtractAudioPP

from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.formats import (
    CONTAINERS,
    CONVERSIONS,
    VIDEO_FORMAT,
    VIDEO_FORMAT_WEBM,
    VIDEO_SORT,
    Conversion,
)

# "Song title.opus": the title, cut to 120 bytes so the job folder path stays well inside the
# Windows path limit and Linux's 255-byte name limit; the video ID if there is no title.
OUTTMPL = "%(title,id).120B.%(ext)s"

# Containers yt-dlp's EmbedThumbnail can write cover art into.
THUMBNAIL_EXTS = frozenset({"mp3", "m4a", "opus", "ogg", "flac", "mka", "mkv", "mp4", "m4v", "mov"})

_FORMAT_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_HEIGHT = re.compile(r"[0-9]{1,5}")
_EXT = re.compile(r"[a-z0-9]{1,5}")
_LANG = re.compile(r"[A-Za-z0-9-]{1,20}")
_CONVERSIONS = {conv.id: conv for conv in CONVERSIONS}
_CONVERSION_NAMES = {
    "mp3": "MP3",
    "m4a": "M4A",
    "opus": "Opus",
    "vorbis": "Vorbis",
    "flac": "FLAC",
    "wav": "WAV",
}
# What FFmpegExtractAudio(preferredcodec="best") turns a stream into, by codec (mirrors yt-dlp).
_KEEP_EXT = [
    ("mp4a", "m4a"),
    ("aac", "m4a"),
    ("alac", "m4a"),
    ("opus", "opus"),
    ("vorbis", "ogg"),
    ("mp3", "mp3"),
    ("flac", "flac"),
]
_OPTION_KEYS = {"embed_meta", "embed_thumb", "lang"}

Family = Literal["orig", "convert", "video", "file"]


@dataclass(frozen=True, slots=True)
class Option:
    """A parsed option ID."""

    id: str
    family: Family
    format_id: str | None = None  # orig
    conversion: Conversion | None = None  # convert
    height: int | None = None  # video
    container: str | None = None  # video: mp4/mkv/webm; file: the file's own extension

    @property
    def is_audio(self) -> bool:
        return self.family in ("orig", "convert")


@dataclass(frozen=True, slots=True)
class JobOptions:
    """The ``options`` object of ``POST /api/jobs``. ``None`` means "the default for the type"."""

    embed_meta: bool | None = None
    embed_thumb: bool | None = None
    lang: str | None = None

    @classmethod
    def from_json(cls, raw: object) -> JobOptions:
        if raw is None:
            return cls()
        if not isinstance(raw, dict):
            raise LdlpError("bad_request", "options must be a JSON object")
        unknown = sorted(set(raw) - _OPTION_KEYS)
        if unknown:
            raise LdlpError("invalid_option", f"unknown option: {unknown[0]}")
        values: dict[str, Any] = {}
        for key in ("embed_meta", "embed_thumb"):
            value = raw.get(key)
            if value is not None and not isinstance(value, bool):
                raise LdlpError("bad_request", f"{key} must be true or false")
            values[key] = value
        lang = raw.get("lang")
        if lang is not None and not (isinstance(lang, str) and _LANG.fullmatch(lang)):
            raise LdlpError("bad_request", "lang must be a language code")
        return cls(lang=lang, **values)


@dataclass(frozen=True, slots=True)
class DownloadPlan:
    """Everything a worker needs besides the base params."""

    params: dict[str, Any]
    labels: dict[str, str]  # postprocessor key → "processing" stage label
    ext: str | None  # expected extension of the final file, if known


def parse_option(option_id: object) -> Option:
    """Parse an option ID. Raises ``invalid_option`` for anything that isn't one."""
    if not isinstance(option_id, str) or len(option_id) > 100:
        raise LdlpError("invalid_option", "option_id must be a string")
    parts = option_id.split(":")
    if len(parts) == 3:
        kind, first, second = parts
        if kind == "a" and first == "orig" and _FORMAT_ID.fullmatch(second):
            return Option(option_id, "orig", format_id=second)
        if kind == "a" and option_id in _CONVERSIONS:
            return Option(option_id, "convert", conversion=_CONVERSIONS[option_id])
        if kind == "v" and first == "best" and _EXT.fullmatch(second):
            return Option(option_id, "file", container=second)
        if kind == "v" and _HEIGHT.fullmatch(first) and second in CONTAINERS:
            height = int(first)
            if 1 <= height <= 10000:
                return Option(option_id, "video", height=height, container=second)
    raise LdlpError("invalid_option", f"unknown option: {option_id}")


def check_option(option: Option, info: dict[str, Any]) -> None:
    """Make sure the option exists for this video (``invalid_option`` otherwise)."""
    formats = [f for f in info.get("formats") or [] if f.get("format_id")]
    if option.family == "orig":
        if _find_format(info, option.format_id) is None:
            raise LdlpError("invalid_option", f"format {option.format_id} isn't available")
    elif option.family == "video":
        heights = {int(f["height"]) for f in formats if _is_video(f)}
        if option.height not in heights:
            raise LdlpError("invalid_option", f"{option.height}p isn't available")
    elif option.family == "file":
        if not any(f.get("ext") == option.container for f in formats):
            raise LdlpError("invalid_option", f"no {option.container} file is available")
    elif not formats:  # convert
        raise LdlpError("invalid_option", "this video has no formats")


def final_ext(option: Option, info: dict[str, Any] | None) -> str | None:
    """The extension the finished file will have, or ``None`` when it can't be known yet."""
    if option.family == "convert":
        return option.conversion.ext
    if option.family in ("video", "file"):
        return option.container
    fmt = _find_format(info, option.format_id) if info else None
    if fmt is None:
        return None
    ext = str(fmt.get("ext") or "")
    if ext in FFmpegExtractAudioPP.COMMON_AUDIO_EXTS:
        return ext  # kept as it is
    codec = str(fmt.get("acodec") or "").lower()
    for prefix, out in _KEEP_EXT:
        if codec.startswith(prefix):
            return out
    return ext or None


def build_plan(
    option: Option, options: JobOptions, job_dir: Path, info: dict[str, Any] | None
) -> DownloadPlan:
    """The ``YoutubeDL`` params for a job (merged over :func:`ldlp.ytdlp.base.base_params`)."""
    params: dict[str, Any] = {
        "paths": {"home": str(job_dir), "temp": str(job_dir)},
        "outtmpl": {"default": OUTTMPL},
        "overwrites": True,
        "updatetime": False,  # the file is streamed to the browser; its mtime doesn't matter
    }
    postprocessors: list[dict[str, Any]] = []
    labels: dict[str, str] = {}
    ext = final_ext(option, info)

    if option.family == "orig":
        params["format"] = option.format_id
        # "best" keeps the source codec: the stream is remuxed (Opus → .opus, AAC → .m4a),
        # never re-encoded.
        postprocessors.append({"key": "FFmpegExtractAudio", "preferredcodec": "best"})
        labels["ExtractAudio"] = "Extracting the audio"
    elif option.family == "convert":
        conv = option.conversion
        params["format"] = _with_lang("bestaudio/best", options.lang, audio_only=True)
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": conv.codec,
                "preferredquality": _quality(conv),
            }
        )
        labels["ExtractAudio"] = f"Converting to {_CONVERSION_NAMES[conv.codec]}"
    elif option.family == "video":
        spec = VIDEO_FORMAT_WEBM if option.container == "webm" else VIDEO_FORMAT
        params["format"] = _with_lang(spec.format(h=option.height), options.lang)
        if VIDEO_SORT[option.container]:
            params["format_sort"] = list(VIDEO_SORT[option.container])
        params["merge_output_format"] = option.container
        labels["Merger"] = "Merging video and audio"
    else:  # file: a direct link whose codecs yt-dlp doesn't know, kept as it is
        params["format"] = "best"

    embed_meta = option.is_audio if options.embed_meta is None else options.embed_meta
    embed_thumb = option.is_audio if options.embed_thumb is None else options.embed_thumb
    # Cover art only where yt-dlp can embed it (not WAV or WebM); unknown → skip rather than fail.
    embed_thumb = embed_thumb and ext in THUMBNAIL_EXTS

    if embed_thumb:
        params["writethumbnail"] = True
        postprocessors.insert(
            0, {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"}
        )
    if embed_meta:
        postprocessors.append(
            {
                "key": "FFmpegMetadata",
                "add_metadata": True,
                "add_chapters": True,
                "add_infojson": False,
            }
        )
        labels["Metadata"] = "Adding cover art & tags" if embed_thumb else "Adding tags"
    if embed_thumb:
        postprocessors.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
        labels["EmbedThumbnail"] = "Adding cover art & tags"

    params["postprocessors"] = postprocessors
    return DownloadPlan(params=params, labels=labels, ext=ext)


def suggested_name(info: dict[str, Any], ext: str | None) -> str | None:
    """The file name the job will most likely produce (the template yt-dlp itself evaluates)."""
    if not ext:
        return None
    fields = {"id": info.get("id") or "download", "title": info.get("title"), "ext": ext}
    return _name_helper().prepare_filename(fields)


# --- helpers -----------------------------------------------------------------------------------


def _quality(conv: Conversion) -> str | None:
    if conv.codec in ("flac", "wav"):
        return None  # lossless: no bitrate
    if conv.quality == "v0":
        return "0"  # ≤ 10 is a VBR quality for yt-dlp; 0 is LAME's V0
    if conv.quality.isdigit():
        return conv.quality
    return str(round(conv.kbps))  # AAC/Vorbis 160, Opus 128: the same rates as the estimate


def _with_lang(spec: str, lang: str | None, *, audio_only: bool = False) -> str:
    """Prefer the audio track in ``lang``, falling back to the default track if it's missing."""
    if not lang:
        return spec
    if audio_only:
        return f"bestaudio[language={lang}]/{spec}"
    return f"{spec.replace('+ba', f'+ba[language={lang}]', 1)}/{spec}"


def _find_format(info: dict[str, Any] | None, format_id: str | None) -> dict[str, Any] | None:
    for f in (info or {}).get("formats") or []:
        if f.get("format_id") == format_id and f.get("acodec") != "none":
            return f
    return None


def _is_video(f: dict[str, Any]) -> bool:
    return f.get("vcodec") not in (None, "none") and bool(f.get("height"))


class _QuietLogger:
    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


_local = threading.local()


def _name_helper() -> YoutubeDL:
    """One ``YoutubeDL`` per thread for evaluating the output template (no network)."""
    ydl = getattr(_local, "ydl", None)
    if ydl is None:
        ydl = _local.ydl = YoutubeDL(
            {
                "quiet": True,
                "logger": _QuietLogger(),
                "windowsfilenames": True,
                "outtmpl": {"default": OUTTMPL},
            }
        )
    return ydl
