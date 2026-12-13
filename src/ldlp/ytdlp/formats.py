"""Build the compact audio/video option lists from a sanitized info dict.

Rules (architecture spec, "Format option IDs", "Size estimates", "Selection rules"):

- ``best`` is the format yt-dlp itself picks for ``bestaudio``, evaluated with
  ``YoutubeDL.build_format_selector`` — never our own guess.
- YouTube ``-drc`` audio variants are hidden.
- With several audio languages, options are built for one language (the original by default) and
  the other languages are listed so the client can ask for them.
- ``group`` is ``primary`` (shown by default, at most 5) or ``more``.
"""

import threading
from dataclasses import dataclass
from typing import Any

from yt_dlp import YoutubeDL

from ldlp.ytdlp.errors import LdlpError

CONTAINERS = ("mp4", "mkv", "webm")
MAX_PRIMARY = 5

# Video format spec per container; {h} is the row height. Phase 2 uses the same table.
VIDEO_FORMAT = "bv*[height<={h}]+ba/b[height<={h}]"
VIDEO_FORMAT_WEBM = (
    "bv*[height<={h}][vcodec~='^(vp0?9|av0?1)']+ba[acodec~='^(opus|vorbis)']"
    "/b[height<={h}][ext=webm]"
)
VIDEO_SORT: dict[str, list[str]] = {
    "mp4": ["res", "fps", "vcodec:h264", "acodec:m4a"],  # plays everywhere when H.264 exists
    "mkv": [],  # yt-dlp's default order: best quality, any codec
    "webm": ["res", "fps", "vcodec:vp9", "acodec:opus"],
}

_AUDIO_EXTS = {"mp3", "m4a", "aac", "ogg", "oga", "opus", "flac", "wav", "weba", "mka", "alac"}
_CODEC_NAMES = [  # (codec prefix, display name, output extension when kept as is)
    ("opus", "Opus", "opus"),
    ("mp4a", "AAC", "m4a"),
    ("aac", "AAC", "m4a"),
    ("vorbis", "Vorbis", "ogg"),
    ("mp3", "MP3", "mp3"),
    ("flac", "FLAC", "flac"),
    ("alac", "ALAC", "m4a"),
    ("ec-3", "Dolby Digital Plus", "m4a"),
    ("ac-3", "Dolby Digital", "m4a"),
]
_VCODEC_NAMES = [
    ("avc", "H.264"),
    ("h264", "H.264"),
    ("vp09", "VP9"),
    ("vp9", "VP9"),
    ("av01", "AV1"),
    ("hev", "H.265"),
    ("hvc", "H.265"),
    ("h265", "H.265"),
]


@dataclass(frozen=True, slots=True)
class Conversion:
    codec: str
    quality: str
    ext: str
    label: str
    detail: str
    kbps: float
    group: str

    @property
    def id(self) -> str:
        return f"a:{self.codec}:{self.quality}"


# Converted audio. kbps is the target used for the size estimate (and, in Phase 2, the encoder
# setting), so the two stay in step. FLAC ≈ 55 % of WAV; WAV is exact for 44.1 kHz/16-bit/stereo.
_C = Conversion
CONVERSIONS = (
    _C("mp3", "320", "mp3", "MP3 · 320 kbps", "Converted, plays everywhere", 320, "primary"),
    _C("mp3", "192", "mp3", "MP3 · 192 kbps", "Converted, smaller", 192, "primary"),
    _C("mp3", "v0", "mp3", "MP3 · V0", "Converted, variable bitrate", 245, "more"),
    _C("mp3", "128", "mp3", "MP3 · 128 kbps", "Converted, smallest", 128, "more"),
    _C("m4a", "-", "m4a", "AAC (M4A)", "Converted, for Apple devices", 160, "more"),
    _C("opus", "-", "opus", "Opus", "Converted, small and efficient", 128, "more"),
    _C("vorbis", "-", "ogg", "Vorbis (OGG)", "Converted", 160, "more"),
    _C("flac", "-", "flac", "FLAC", "Lossless copy, large", 1411 * 0.55, "more"),
    _C("wav", "-", "wav", "WAV", "Uncompressed, very large", 1411, "more"),
)  # fmt: skip

_local = threading.local()


class _QuietLogger:
    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


def _helper() -> YoutubeDL:
    """One ``YoutubeDL`` per thread, used only for sorting and format selection (no network)."""
    ydl = getattr(_local, "ydl", None)
    if ydl is None:
        ydl = _local.ydl = YoutubeDL({"quiet": True, "logger": _QuietLogger()})
    return ydl


def _sorted(ydl: YoutubeDL, formats: list[dict], info: dict, format_sort: list[str]) -> list[dict]:
    copies = [dict(f) for f in formats]
    saved = ydl.params.get("format_sort")
    ydl.params["format_sort"] = format_sort
    try:
        fields = info.get("_format_sort_fields")
        ydl.sort_formats({"formats": copies, "_format_sort_fields": fields})
    finally:
        ydl.params["format_sort"] = saved
    return copies


def _select(ydl: YoutubeDL, spec: str, formats: list[dict]) -> dict | None:
    if not formats:
        return None
    selector = ydl.build_format_selector(spec)
    ctx = {
        "formats": formats,
        "has_merged_format": any("none" not in (f.get("acodec"), f.get("vcodec")) for f in formats),
        "incomplete_formats": all(f.get("vcodec") == "none" for f in formats)
        or all(f.get("acodec") == "none" for f in formats),
    }
    try:
        return next(iter(selector(ctx)), None)
    except Exception:  # yt-dlp raises for specs that match nothing in some versions
        return None


# --- helpers -----------------------------------------------------------------------------------


def _is_audio_only(f: dict) -> bool:
    return f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")


def _is_video(f: dict) -> bool:
    return f.get("vcodec") not in (None, "none") and bool(f.get("height"))


def _is_unknown(f: dict) -> bool:
    """A format yt-dlp knows nothing about (typical for direct file links)."""
    return f.get("vcodec") is None and f.get("acodec") is None


def _is_drc(f: dict) -> bool:
    return str(f.get("format_id", "")).endswith("-drc") or "DRC" in str(f.get("format_note") or "")


def _codec(acodec: str | None) -> tuple[str, str] | None:
    text = (acodec or "").lower()
    for prefix, name, ext in _CODEC_NAMES:
        if text.startswith(prefix):
            return name, ext
    return None


def _vcodec_name(vcodec: str | None) -> str:
    text = (vcodec or "").lower()
    for prefix, name in _VCODEC_NAMES:
        if text.startswith(prefix):
            return name
    return (vcodec or "?").split(".")[0].upper()


def _bitrate(f: dict) -> float | None:
    return f.get("abr") or f.get("tbr")


def _size(f: dict, duration: float | None) -> tuple[int | None, bool]:
    """(bytes, estimated): filesize, else filesize_approx, else bitrate * duration."""
    if f.get("filesize"):
        return int(f["filesize"]), False
    if f.get("filesize_approx"):
        return int(f["filesize_approx"]), True
    rate = f.get("tbr") or ((f.get("vbr") or 0) + (f.get("abr") or 0)) or None
    if rate and duration:
        return int(rate * 1000 / 8 * duration), True
    return None, True


def _merged_size(selected: dict, duration: float | None) -> tuple[int | None, bool]:
    parts = selected.get("requested_formats") or [selected]
    total, estimated = 0, False
    for part in parts:
        size, est = _size(part, duration)
        if size is None:
            return None, True
        total += size
        estimated = estimated or est
    return total, estimated


def _language_label(f: dict) -> str:
    note = str(f.get("format_note") or "").split(",")[0]
    label = note.replace("(default)", "").replace(" original", "").strip()
    return label or str(f.get("language"))


def _is_original_language(f: dict) -> bool:
    return (f.get("language_preference") or 0) >= 10 or "original" in str(f.get("format_note"))


# --- builders ----------------------------------------------------------------------------------


def build_options(info: dict[str, Any], lang: str | None = None) -> dict[str, Any]:
    """Return ``{audio, video, containers, languages, lang}`` for the probe response."""
    if info.get("live_status") == "is_upcoming":
        raise LdlpError("not_started", "This live stream or premiere hasn't started yet.")
    formats = [f for f in info.get("formats") or [] if f.get("format_id")]
    formats = [f for f in formats if f.get("ext") != "mhtml"]  # storyboards
    if not formats:
        raise LdlpError("unavailable", "No downloadable formats were found.")

    ydl = _helper()
    duration = info.get("duration")
    default_order = _sorted(ydl, formats, info, [])

    audio_only = [f for f in default_order if _is_audio_only(f) and not _is_drc(f)]
    languages, lang = _languages(audio_only, default_order, ydl, lang)
    if languages:
        audio_only = [f for f in audio_only if f.get("language") == lang]

    audio = _audio_options(ydl, default_order, audio_only, duration, lang if languages else None)
    video, containers = _video_options(ydl, formats, info, duration)
    return {
        "audio": audio,
        "video": video,
        "containers": containers,
        "languages": languages,
        "lang": lang if languages else None,
    }


def _languages(
    audio_only: list[dict], ordered: list[dict], ydl: YoutubeDL, lang: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    found: dict[str, dict[str, Any]] = {}
    for f in reversed(audio_only):  # best first, so labels come from the best stream
        code = f.get("language")
        if code and code not in found:
            found[code] = {"code": code, "label": _language_label(f), "original": False}
        if code and _is_original_language(f):
            found[code]["original"] = True
    if len(found) < 2:
        return [], None

    best = _select(ydl, "bestaudio", ordered)
    default = (best or {}).get("language")
    if default not in found:
        default = next((c for c, v in found.items() if v["original"]), next(iter(found)))
    chosen = lang if lang in found else default
    items = sorted(found.values(), key=lambda v: (not v["original"], v["label"].lower()))
    return items, chosen


def _audio_options(
    ydl: YoutubeDL,
    ordered: list[dict],
    audio_only: list[dict],
    duration: float | None,
    lang: str | None,
) -> list[dict[str, Any]]:
    spec = f"bestaudio[language={lang}]" if lang else "bestaudio"
    best = _select(ydl, spec, ordered)
    if best is not None and _is_drc(best):
        # Prefer the regular stream of the same itag when yt-dlp picked a DRC variant.
        base = str(best["format_id"]).removesuffix("-drc")
        best = next((f for f in audio_only if f["format_id"] == base), audio_only[-1:] or [None])[0]

    rows: list[dict[str, Any]] = []
    originals = list(reversed(audio_only))  # best first
    if not originals:
        # No separate audio stream: offer the audio of the best single file, if its codec is known
        # or the file looks like audio (direct links).
        single = _select(ydl, "best", ordered)
        if single is not None and (_codec(single.get("acodec")) or _looks_like_audio(single)):
            originals = [single]
            best = single

    best_id = best.get("format_id") if best else None
    kept_codecs: set[str] = set()
    aac_shown = False
    for f in originals:
        row = _original_row(f, duration, is_best=f.get("format_id") == best_id)
        if row["best"]:
            row["group"] = "primary"
        elif row["_codec"] == "AAC" and not aac_shown and best_id is not None:
            row["group"] = "primary"  # the AAC stream suits Apple devices without conversion
        aac_shown = aac_shown or row["_codec"] == "AAC"
        kept_codecs.add(row.pop("_codec"))
        rows.append(row)

    rows.sort(key=lambda r: (not r["best"], r["group"] != "primary"))
    for conv in CONVERSIONS:
        if (conv.codec == "m4a" and "AAC" in kept_codecs) or (
            conv.codec == "opus" and "Opus" in kept_codecs
        ):
            continue  # the original stream already is this codec
        size = int(conv.kbps * 1000 / 8 * duration) if duration else None
        rows.append(
            {
                "id": conv.id,
                "label": conv.label,
                "detail": conv.detail,
                "ext": conv.ext,
                "size": size,
                "size_estimated": True,
                "best": False,
                "group": conv.group,
            }
        )

    if best_id is None and rows:
        rows[0]["best"] = True  # nothing to compare against: the top conversion is the pick
    _limit_primary(rows)
    rows.sort(key=lambda r: r["group"] != "primary")  # stable: keeps order within groups
    return rows


def _looks_like_audio(f: dict) -> bool:
    return _is_unknown(f) and str(f.get("ext", "")).lower() in _AUDIO_EXTS


def _original_row(f: dict, duration: float | None, *, is_best: bool) -> dict[str, Any]:
    codec = _codec(f.get("acodec"))
    rate = _bitrate(f)
    if codec:
        name, ext = codec
        label = f"{name} · {round(rate)} kbps" if rate else name
    else:
        name, ext = "", str(f.get("ext") or "audio")
        label = f"Original file · {ext.upper()}"
    if _is_audio_only(f) or _looks_like_audio(f):
        size, estimated = _size(f, duration)
    else:  # audio track of a combined file: only the bitrate tells us its share
        size = int(rate * 1000 / 8 * duration) if rate and duration else None
        estimated = True
    return {
        "id": f"a:orig:{f['format_id']}",
        "label": label,
        "detail": f"Original {'quality' if is_best else 'stream'}, no conversion",
        "ext": ext,
        "size": size,
        "size_estimated": estimated,
        "best": is_best,
        "group": "more",
        "_codec": name,
    }


def _video_options(
    ydl: YoutubeDL, formats: list[dict], info: dict, duration: float | None
) -> tuple[list[dict[str, Any]], list[str]]:
    videos = [f for f in formats if _is_video(f)]
    if not videos:
        unknown = [f for f in formats if _is_unknown(f) and not _looks_like_audio(f)]
        if not unknown:
            return [], []
        f = unknown[-1]
        size, estimated = _size(f, duration)
        ext = str(f.get("ext") or "mp4")
        row = {
            "id": f"v:best:{ext}",
            "label": "Original file",
            "detail": ext.upper(),
            "ext": ext,
            "size": size,
            "size_estimated": estimated,
            "best": True,
            "group": "primary",
        }
        return [row], [ext]

    by_container = {c: _sorted(ydl, formats, info, VIDEO_SORT[c]) for c in CONTAINERS}
    heights = sorted({int(f["height"]) for f in videos}, reverse=True)
    rows = []
    for height in heights:
        variants = {}
        for container in CONTAINERS:
            spec = VIDEO_FORMAT_WEBM if container == "webm" else VIDEO_FORMAT
            picked = _select(ydl, spec.format(h=height), by_container[container])
            if picked is not None and int(picked.get("height") or 0) == height:
                variants[container] = picked
        if "mp4" not in variants:
            continue
        rows.append(_video_row(height, variants, duration))

    for index, row in enumerate(rows):
        row["best"] = index == 0
        row["group"] = "primary" if index < MAX_PRIMARY else "more"
    return rows, list(CONTAINERS)


def _video_row(height: int, variants: dict[str, dict], duration: float | None) -> dict[str, Any]:
    main = variants["mp4"]
    parts = main.get("requested_formats") or [main]
    video_part = next((p for p in parts if p.get("vcodec") not in (None, "none")), main)
    short_side = min(height, int(video_part.get("width") or height))
    fps = video_part.get("fps") or 0
    label = f"{short_side}p{round(fps)}" if fps > 32 else f"{short_side}p"
    if str(video_part.get("dynamic_range") or "SDR") != "SDR":
        label += " HDR"

    def describe(selected: dict) -> tuple[str, int | None, bool]:
        sel_parts = selected.get("requested_formats") or [selected]
        vcodec = next((p.get("vcodec") for p in sel_parts if p.get("vcodec") != "none"), None)
        acodec = next((p.get("acodec") for p in sel_parts if p.get("acodec") != "none"), None)
        audio_name = (_codec(acodec) or ("?",))[0]
        size, estimated = _merged_size(selected, duration)
        return f"{_vcodec_name(vcodec)} + {audio_name}", size, estimated

    detail, size, estimated = describe(main)
    alternatives: dict[str, Any] = {}
    for container in CONTAINERS[1:]:
        if container in variants:
            alt_detail, alt_size, alt_est = describe(variants[container])
            alternatives[container] = {
                "detail": alt_detail,
                "size": alt_size,
                "size_estimated": alt_est,
            }
        else:
            alternatives[container] = None  # not available at this resolution
    return {
        "id": f"v:{height}:mp4",
        "label": label,
        "detail": detail,
        "ext": "mp4",
        "size": size,
        "size_estimated": estimated,
        "best": False,
        "group": "more",
        "alt": alternatives,
    }


def _limit_primary(rows: list[dict[str, Any]]) -> None:
    primary = 0
    for row in rows:
        if row["group"] == "primary":
            primary += 1
            if primary > MAX_PRIMARY and not row["best"]:
                row["group"] = "more"


# --- playlists (Phase 7) ------------------------------------------------------------------------

BEST_AUDIO_ID = "a:best:orig"
BEST_AUDIO_KBPS = 140  # YouTube's best audio is Opus ~130-160 kbps or AAC 128 kbps
# Generic video rows for playlists: (height, estimated kbps of an MP4 with audio, group). Each item
# gets the best format up to that height, so the size is only a rough guide.
PLAYLIST_HEIGHTS = (
    (1080, 3500, "primary"),
    (720, 2000, "primary"),
    (480, 1100, "primary"),
    (360, 700, "primary"),
    (2160, 18000, "more"),
    (1440, 9000, "more"),
)
_PLAYLIST_VIDEO_DETAIL = {
    "mp4": "H.264 + AAC where available",
    "mkv": "Best codec (AV1 or VP9) + Opus",
    "webm": "VP9 + Opus",
}


def playlist_options(durations: list[float | None]) -> dict[str, Any]:
    """Generic audio/video rows for a playlist: the same choice for every item.

    Sizes cover every item whose duration is known (always estimated); ``kbps`` lets the page
    estimate the size of the items it selects.
    """
    known = sum(d for d in durations if isinstance(d, int | float) and d > 0)

    def size(kbps: float) -> int | None:
        return round(kbps * 1000 / 8 * known) if known else None

    def row(id: str, label: str, detail: str, ext: str | None, kbps: float, group: str, best=False):
        return {
            "id": id,
            "label": label,
            "detail": detail,
            "ext": ext,
            "size": size(kbps),
            "size_estimated": True,
            "best": best,
            "group": group,
            "kbps": round(kbps),
        }

    audio = [
        row(
            BEST_AUDIO_ID,
            "Best original audio",
            "Opus or AAC as uploaded, no conversion",
            None,
            BEST_AUDIO_KBPS,
            "primary",
            best=True,
        )
    ]
    audio += [row(c.id, c.label, c.detail, c.ext, c.kbps, c.group) for c in CONVERSIONS]
    video = []
    for height, kbps, group in PLAYLIST_HEIGHTS:
        video.append(
            row(
                f"v:{height}:mp4",
                f"{height}p",
                f"Up to {height}p · {_PLAYLIST_VIDEO_DETAIL['mp4']}",
                "mp4",
                kbps,
                group,
                best=height == PLAYLIST_HEIGHTS[0][0],
            )
            | {
                "alt": {
                    c: {
                        "detail": f"Up to {height}p · {_PLAYLIST_VIDEO_DETAIL[c]}",
                        "size": size(kbps),
                        "size_estimated": True,
                    }
                    for c in ("mkv", "webm")
                }
            }
        )
    return {
        "audio": audio,
        "video": video,
        "containers": list(CONTAINERS),
        "languages": [],
        "lang": None,
    }


def select_format(info: dict[str, Any], spec: str) -> dict | None:
    """The format yt-dlp's own selector picks for ``spec`` (formats in yt-dlp's sorted order)."""
    formats = [f for f in info.get("formats") or [] if f.get("format_id")]
    return _select(_helper(), spec, formats)
