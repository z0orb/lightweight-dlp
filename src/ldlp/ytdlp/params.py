"""Job spec (option ID + options) → ``YoutubeDL`` params (architecture spec, "Format option IDs").

The option tables in :mod:`ldlp.ytdlp.formats` (``CONVERSIONS``, ``VIDEO_FORMAT*``, ``VIDEO_SORT``)
are the single source for both the probe's size estimates and the download, so they agree.

The server always controls the output template and paths: every file a job writes lands in its own
job folder (``04-security.md``).
"""

import math
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.ffmpeg import FFmpegExtractAudioPP
from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.formats import (
    BEST_AUDIO_ID,
    CONTAINERS,
    CONVERSIONS,
    VIDEO_FORMAT,
    VIDEO_FORMAT_WEBM,
    VIDEO_SORT,
    Conversion,
    select_format,
)
from ldlp.ytdlp.guard import FORMAT_KEYS, FORMAT_PPS, Checked, check_template

# "Song title.opus": the title, cut to 120 bytes so the job folder path stays well inside the
# Windows path limit and Linux's 255-byte name limit; the video ID if there is no title.
OUTTMPL = "%(title,id).120B.%(ext)s"
# "03 - Chapter title.opus" for "Split by chapters".
CHAPTER_OUTTMPL = "%(section_number)02d - %(section_title,title).110B.%(ext)s"
# "03 - Song title.opus" for playlist items (Phase 7); the number is padded to the list's length.
PLAYLIST_OUTTMPL = "%(playlist_index)0{width}d - %(title,id).110B.%(ext)s"
MAX_ITEMS = 5000  # playlist items one job may name
SPONSORBLOCK_API = "https://sponsor.ajay.app"
SPONSORBLOCK_CATEGORIES = frozenset(SponsorBlockPP.CATEGORIES)
# The order yt-dlp's own CLI puts postprocessors in (``yt_dlp.get_postprocessors``); options from
# the page and from the user's flags are merged into it. Unknown keys go before FFmpegMetadata.
PP_ORDER = (
    "MetadataParser",
    "SponsorBlock",
    "FFmpegSubtitlesConvertor",
    "FFmpegThumbnailsConvertor",
    "FFmpegExtractAudio",
    "FFmpegVideoRemuxer",
    "FFmpegVideoConvertor",
    "FFmpegEmbedSubtitle",
    "ModifyChapters",
    "FFmpegMetadata",
    "EmbedThumbnail",
    "FFmpegSplitChapters",
    "XAttrMetadata",
)
# Params the server always sets itself, whatever the user's flags say (04-security.md).
SERVER_KEYS = frozenset(
    {
        "paths",
        "cookiefile",
        "cachedir",
        "logger",
        "progress_hooks",
        "postprocessor_hooks",
        "post_hooks",
        "quiet",
        "noprogress",
        "progress_with_newline",
        "progress_template",
        "consoletitle",
        "color",
        "windowsfilenames",
        "noplaylist",
        "proxy",
        "js_runtimes",
        "remote_components",
        "ffmpeg_location",
    }
)

# Containers yt-dlp's EmbedThumbnail can write cover art into.
THUMBNAIL_EXTS = frozenset({"mp3", "m4a", "opus", "ogg", "flac", "mka", "mkv", "mp4", "m4v", "mov"})

_FORMAT_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_HEIGHT = re.compile(r"[0-9]{1,5}")
_EXT = re.compile(r"[a-z0-9]{1,5}")
_LANG = re.compile(r"[A-Za-z0-9-]{1,20}")
_SUB_LANG = re.compile(r"[A-Za-z0-9_.*+-]{1,30}")
_MAX_SECONDS = 7 * 24 * 3600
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
_OPTION_KEYS = {
    "embed_meta",
    "embed_thumb",
    "lang",
    "trim",
    "sponsorblock",
    "filename_tpl",
    "subtitles",
    "split_chapters",
    "argv",
    "override_format",
    "items",
}
# "processing" stage labels by yt-dlp's postprocessor key (without "FFmpeg"), for those the page
# doesn't label itself.
_PP_LABELS = {
    "ExtractAudio": "Converting the audio",
    "ModifyChapters": "Cutting out chapters",
    "EmbedSubtitle": "Adding subtitles",
    "SplitChapters": "Splitting into chapters",
    "VideoRemuxer": "Changing the container",
    "VideoConvertor": "Converting the video",
    "Metadata": "Adding tags",
    "EmbedThumbnail": "Adding cover art",
}

Family = Literal["orig", "bestaudio", "convert", "video", "file"]


@dataclass(frozen=True, slots=True)
class Option:
    """A parsed option ID."""

    id: str
    family: Family
    format_id: str | None = None  # orig (bestaudio: the best audio of each video, for playlists)
    conversion: Conversion | None = None  # convert
    height: int | None = None  # video
    container: str | None = None  # video: mp4/mkv/webm; file: the file's own extension

    @property
    def is_audio(self) -> bool:
        return self.family in ("orig", "bestaudio", "convert")


@dataclass(frozen=True, slots=True)
class JobOptions:
    """The ``options`` object of ``POST /api/jobs``. ``None`` means "the default for the type".

    Flat fields only: a worker gets them as a plain dict (``dataclasses.asdict``).
    """

    embed_meta: bool | None = None
    embed_thumb: bool | None = None
    lang: str | None = None
    trim_start: float | None = None  # seconds
    trim_end: float | None = None
    sponsorblock: tuple[str, ...] = ()  # SponsorBlock categories to cut out
    filename_tpl: str | None = None  # yt-dlp output template for the file name
    subs_langs: tuple[str, ...] = ()
    subs_mode: Literal["embed", "file"] | None = None
    split_chapters: bool = False
    argv: tuple[str, ...] = ()  # the user's yt-dlp flags (checked by ldlp.ytdlp.guard)
    override_format: bool = False  # the flags may change the format chosen on the page
    items: tuple[int, ...] = ()  # playlist jobs: the 1-based items to download (empty: all)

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
        for key in ("embed_meta", "embed_thumb", "split_chapters", "override_format"):
            value = raw.get(key)
            if value is not None and not isinstance(value, bool):
                raise LdlpError("bad_request", f"{key} must be true or false")
            if value is not None:
                values[key] = value
        lang = raw.get("lang")
        if lang is not None and not (isinstance(lang, str) and _LANG.fullmatch(lang)):
            raise LdlpError("bad_request", "lang must be a language code")
        values["lang"] = lang
        values.update(_trim(raw.get("trim")))
        values["sponsorblock"] = _sponsorblock(raw.get("sponsorblock"))
        values["filename_tpl"] = _filename_tpl(raw.get("filename_tpl"))
        values.update(_subtitles(raw.get("subtitles")))
        argv = raw.get("argv")
        if argv is not None:
            if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
                raise LdlpError("bad_request", "argv must be a list of strings")
            values["argv"] = tuple(argv)
        values["items"] = _items(raw.get("items"))
        return cls(**values)

    @property
    def multi_file(self) -> bool:
        """Whether the page's own choices make more than one file (delivered as a ZIP)."""
        return self.split_chapters or self.subs_mode == "file"


def _seconds(value: object, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise LdlpError("bad_request", f"trim.{name} must be a number of seconds")
    if not 0 <= value <= _MAX_SECONDS:
        raise LdlpError("invalid_option", f"trim.{name} is out of range")
    return float(value)


def _trim(raw: object) -> dict[str, float | None]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - {"start", "end"}:
        raise LdlpError("bad_request", "trim must be {start, end}")
    start, end = _seconds(raw.get("start"), "start"), _seconds(raw.get("end"), "end")
    if start == 0:
        start = None
    if start is not None and end is not None and end <= start:
        raise LdlpError("invalid_option", "The trim end must come after its start.")
    return {"trim_start": start, "trim_end": end}


def _items(raw: object) -> tuple[int, ...]:
    if raw is None:
        return ()
    if (
        not isinstance(raw, list)
        or not raw
        or len(raw) > MAX_ITEMS
        or not all(isinstance(n, int) and not isinstance(n, bool) for n in raw)
    ):
        raise LdlpError("bad_request", f"items must be a list of 1 to {MAX_ITEMS} item numbers")
    if not all(1 <= n <= 100_000 for n in raw):
        raise LdlpError("invalid_option", "Item numbers start at 1.")
    return tuple(sorted(set(raw)))


def playlist_template(count: int) -> str:
    """The playlist file name template, numbered with as many digits as the list needs (at least
    two), so the files sort in playlist order."""
    return PLAYLIST_OUTTMPL.format(width=max(2, len(str(count))))


def _sponsorblock(raw: object) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(c, str) for c in raw):
        raise LdlpError("bad_request", "sponsorblock must be a list of categories")
    unknown = sorted(set(raw) - SPONSORBLOCK_CATEGORIES)
    if unknown:
        raise LdlpError("invalid_option", f"unknown SponsorBlock category: {unknown[0][:40]}")
    return tuple(sorted(set(raw)))


def _filename_tpl(raw: object) -> str | None:
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise LdlpError("bad_request", "filename_tpl must be a string")
    template = raw.strip()
    if not template.endswith("%(ext)s"):
        template += ".%(ext)s"
    problem = check_template(template, folders=False)
    if problem:
        raise LdlpError("invalid_option", problem)
    return None if template == OUTTMPL else template


def _subtitles(raw: object) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - {"langs", "mode"}:
        raise LdlpError("bad_request", "subtitles must be {langs, mode}")
    mode, langs = raw.get("mode"), raw.get("langs")
    if mode not in ("embed", "file"):
        raise LdlpError("bad_request", "subtitles.mode must be embed or file")
    if (
        not isinstance(langs, list)
        or not 1 <= len(langs) <= 10
        or not all(isinstance(lang, str) and _SUB_LANG.fullmatch(lang) for lang in langs)
    ):
        raise LdlpError("invalid_option", "Give one to ten subtitle languages, e.g. en, de.")
    if "all" in langs:
        raise LdlpError("invalid_option", "Name the subtitle languages instead of “all”.")
    return {"subs_langs": tuple(dict.fromkeys(langs)), "subs_mode": mode}


@dataclass(frozen=True, slots=True)
class DownloadPlan:
    """Everything a worker needs besides the base params."""

    params: dict[str, Any]
    labels: dict[str, str]  # postprocessor key → "processing" stage label
    ext: str | None  # expected extension of the final file, if known ("zip" for several files)
    multi_file: bool = False  # deliver every file the job makes as one ZIP
    drop_unsplit: bool = False  # "Split by chapters": keep only the chapter files
    template: str = OUTTMPL  # the output template the media file is named with


def parse_option(option_id: object) -> Option:
    """Parse an option ID. Raises ``invalid_option`` for anything that isn't one."""
    if not isinstance(option_id, str) or len(option_id) > 100:
        raise LdlpError("invalid_option", "option_id must be a string")
    parts = option_id.split(":")
    if option_id == BEST_AUDIO_ID:
        return Option(option_id, "bestaudio")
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
    elif not formats:  # bestaudio, convert
        raise LdlpError("invalid_option", "this video has no formats")


def check_options(option: Option, options: JobOptions, info: dict[str, Any] | None) -> None:
    """Cross-checks between the format and the More options (``invalid_option`` otherwise)."""
    if options.subs_mode and option.is_audio:
        raise LdlpError("invalid_option", "Subtitles are only for video downloads.")
    duration = (info or {}).get("duration")
    known = isinstance(duration, int | float) and duration > 0
    if options.trim_start is not None and known and options.trim_start >= duration:
        raise LdlpError("invalid_option", "The trim start is past the end of the video.")


def final_ext(option: Option, info: dict[str, Any] | None) -> str | None:
    """The extension the finished file will have, or ``None`` when it can't be known yet."""
    if option.family == "convert":
        return option.conversion.ext
    if option.family in ("video", "file"):
        return option.container
    if option.family == "bestaudio":
        fmt = select_format(info, "bestaudio/best") if info else None
    else:
        fmt = _find_format(info, option.format_id) if info else None
    if fmt is None or fmt.get("acodec") == "none":
        return None
    ext = str(fmt.get("ext") or "")
    if ext in FFmpegExtractAudioPP.COMMON_AUDIO_EXTS:
        return ext  # kept as it is
    codec = str(fmt.get("acodec") or "").lower()
    for prefix, out in _KEEP_EXT:
        if codec.startswith(prefix):
            return out
    return ext or None


def is_multi_file(options: JobOptions, user: Checked | None) -> bool:
    return options.multi_file or (user is not None and user.extra_files)


def job_ext(
    option: Option, options: JobOptions, info: dict[str, Any] | None, user: Checked | None = None
) -> str | None:
    """The extension the delivered file will have: ``zip`` for several files, else the media's."""
    if is_multi_file(options, user):
        return "zip"
    if user is not None and options.override_format and user.changes_format:
        return user.ext  # None: only known once the file exists
    return final_ext(option, info)


def build_plan(
    option: Option,
    options: JobOptions,
    job_dir: Path,
    info: dict[str, Any] | None,
    user: Checked | None = None,
) -> DownloadPlan:
    """The ``YoutubeDL`` params for a job (merged over :func:`ldlp.ytdlp.base.base_params`).

    ``user`` is the result of checking the user's own yt-dlp flags (``ldlp.ytdlp.guard``).
    """
    params: dict[str, Any] = {
        "paths": {"home": str(job_dir), "temp": str(job_dir)},
        "outtmpl": {"default": options.filename_tpl or OUTTMPL},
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
    elif option.family == "bestaudio":
        params["format"] = _with_lang("bestaudio/best", options.lang, audio_only=True)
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

    _more_options(options, params, postprocessors, labels)
    if user is not None:
        _merge_user(params, postprocessors, user, options.override_format)
    postprocessors.sort(key=_pp_rank)
    for pp in postprocessors:
        name = pp["key"].removeprefix("FFmpeg")
        labels.setdefault(name, _PP_LABELS.get(name, ""))
    labels = {key: label for key, label in labels.items() if label}

    params["postprocessors"] = postprocessors
    return DownloadPlan(
        params=params,
        labels=labels,
        ext=job_ext(option, options, info, user),
        multi_file=is_multi_file(options, user),
        drop_unsplit=options.split_chapters,
        template=name_template(options, user),
    )


def _more_options(
    options: JobOptions,
    params: dict[str, Any],
    postprocessors: list[dict[str, Any]],
    labels: dict[str, str],
) -> None:
    """The curated "More options" (``03-ux.md``), as yt-dlp's CLI would set them.

    Trim and SponsorBlock both cut the downloaded file with yt-dlp's ModifyChapters (stream copy,
    so no re-encode): exact to the audio frame, while video cuts land on the nearest keyframe.
    (``--download-sections`` would fetch less, but ffmpeg's copy from the remote stream starts at
    the stream's previous seek point, up to ~10 s early; it stays available as a flag.)
    """
    ranges = _trim_ranges(options)
    if options.sponsorblock:
        postprocessors.append(
            {
                "key": "SponsorBlock",
                "categories": set(options.sponsorblock),
                "api": SPONSORBLOCK_API,
                "when": "after_filter",
            }
        )
    if ranges or options.sponsorblock:
        postprocessors.append(
            {
                "key": "ModifyChapters",
                "remove_chapters_patterns": [],
                "remove_sponsor_segments": set(options.sponsorblock),
                "remove_ranges": ranges,
                "sponsorblock_chapter_title": "[SponsorBlock]: %(category_names)l",
                "force_keyframes": False,
            }
        )
        labels["ModifyChapters"] = (
            "Trimming and removing non-music parts"
            if ranges and options.sponsorblock
            else "Trimming"
            if ranges
            else "Removing non-music parts"
        )
    if options.subs_mode:
        params["writesubtitles"] = True
        params["writeautomaticsub"] = True  # YouTube's own captions when nobody uploaded any
        params["subtitleslangs"] = list(options.subs_langs)
        if options.subs_mode == "embed":
            postprocessors.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})
        else:  # separate files, as SRT: every player reads it
            postprocessors.append(
                {"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"}
            )
    if options.split_chapters:
        params["outtmpl"]["chapter"] = CHAPTER_OUTTMPL
        postprocessors.append({"key": "FFmpegSplitChapters", "force_keyframes": False})


def _trim_ranges(options: JobOptions) -> list[tuple[float, float]]:
    """What a trim removes: the part before the start and the part after the end."""
    ranges = []
    if options.trim_start:
        ranges.append((0.0, options.trim_start))
    if options.trim_end is not None:
        ranges.append((options.trim_end, math.inf))
    return ranges


def _merge_user(
    params: dict[str, Any],
    postprocessors: list[dict[str, Any]],
    user: Checked,
    override_format: bool,
) -> None:
    """Merge the user's flags into the plan.

    The server's own keys are never taken. The format chosen on the page wins over format flags
    unless ``override_format``. A postprocessor the page already adds is kept as the page set it,
    except the cut (ModifyChapters, SponsorBlock), whose removals are combined.
    """
    extra = {key: value for key, value in user.params.items() if key not in SERVER_KEYS}
    user_pps = list(user.postprocessors)
    if not override_format:
        extra = {key: value for key, value in extra.items() if key not in FORMAT_KEYS}
        user_pps = [pp for pp in user_pps if pp.get("key") not in FORMAT_PPS]
    elif any(pp.get("key") in FORMAT_PPS for pp in user_pps):
        # The flags convert the file themselves: the page's conversion goes. Format keys the
        # flags don't set (the page's sort order, container) stay.
        postprocessors[:] = [pp for pp in postprocessors if pp["key"] not in FORMAT_PPS]
    templates = extra.pop("outtmpl", None)
    if templates:
        params["outtmpl"] = {**params["outtmpl"], **templates}
    cut = next((pp for pp in postprocessors if pp["key"] == "ModifyChapters"), None)
    if cut is not None:
        if "download_ranges" in extra:
            cut["remove_ranges"] = []  # --download-sections replaces the page's Trim
        if extra.get("force_keyframes_at_cuts"):
            cut["force_keyframes"] = True
    params.update(extra)
    for pp in user_pps:
        mine = next((p for p in postprocessors if p["key"] == pp.get("key")), None)
        if mine is None:
            postprocessors.append(pp)
        elif mine["key"] == "ModifyChapters":  # the page's cut and the flags' cut become one
            mine["remove_chapters_patterns"] = [
                *mine["remove_chapters_patterns"],
                *(pp.get("remove_chapters_patterns") or []),
            ]
            mine["remove_sponsor_segments"] = set(mine["remove_sponsor_segments"]) | set(
                pp.get("remove_sponsor_segments") or ()
            )
            mine["remove_ranges"] = [*mine["remove_ranges"], *(pp.get("remove_ranges") or [])]
            mine["force_keyframes"] = mine["force_keyframes"] or bool(pp.get("force_keyframes"))
        elif mine["key"] == "SponsorBlock":
            mine["categories"] = set(mine["categories"]) | set(pp.get("categories") or ())


def _pp_rank(pp: dict[str, Any]) -> int:
    key = pp.get("key")
    if key in PP_ORDER:
        return PP_ORDER.index(key)
    return PP_ORDER.index("FFmpegMetadata") - 1


def name_template(options: JobOptions, user: Checked | None = None) -> str:
    """The output template the media file is named with: the user's ``-o``, the page's choice
    or the default."""
    if user is not None:
        template = (user.params.get("outtmpl") or {}).get("default")
        if template:
            return str(template)
    return options.filename_tpl or OUTTMPL


def suggested_name(
    info: dict[str, Any], ext: str | None, template: str | None = None
) -> str | None:
    """The file name the job will most likely produce (the template yt-dlp itself evaluates)."""
    if not ext:
        return None
    fields = {**_name_fields(info), "ext": ext}
    return _name_helper().prepare_filename(fields, outtmpl=template or OUTTMPL)


def _name_fields(info: dict[str, Any]) -> dict[str, Any]:
    """The info fields file name templates use, without formats and other bulk."""
    skip = {"formats", "thumbnails", "subtitles", "automatic_captions", "requested_formats"}
    fields = {key: value for key, value in info.items() if key not in skip}
    fields.setdefault("id", "download")
    return fields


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
