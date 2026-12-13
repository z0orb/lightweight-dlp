"""Run one download with yt-dlp, inside a worker process (ADR-0002, ADR-0003).

A job from a probe already has ``<job>/info.json`` (the cached probe info), so the download starts
with ``YoutubeDL.download_with_info_file`` and no second extraction. A job from a bare URL extracts
first (the ``preparing`` stage), writes the same file and continues the same way.

Progress, postprocessor and log callbacks go to a :class:`Reporter`; the worker forwards them over
its pipe. Nothing here knows about processes.
"""

import json
import time
import zipfile
from pathlib import Path
from typing import Any, Protocol

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.common import PostProcessor

from ldlp.config import Settings
from ldlp.urls import site_name
from ldlp.ytdlp import guard
from ldlp.ytdlp import params as job_params
from ldlp.ytdlp.base import CollectingLogger, base_params
from ldlp.ytdlp.errors import LdlpError, classify_message

INFO_FILE = "info.json"
_MAX_LOG_LEN = 1000
# Postprocessors that run before the download or are bookkeeping: they don't start "processing".
_QUIET_PPS = {
    "ThumbnailsConvertor",
    "SubtitlesConvertor",
    "SponsorBlock",
    "MetadataParser",
    "MoveFiles",
    "MoveFilesAfterDownload",
    "_Plan",
    "_DropUnsplit",
}
# Leftovers of an unfinished download, never delivered.
_PARTIAL_SUFFIXES = (".part", ".ytdl", ".temp", ".tmp")


class Reporter(Protocol):
    def stage(self, stage: str, label: str) -> None: ...
    def progress(self, data: dict[str, Any], *, force: bool = False) -> None: ...
    def log(self, level: str, msg: str) -> None: ...


def download_label(info: dict[str, Any]) -> str:
    return f"Downloading from {site_name(info.get('webpage_url'))}"


def run(
    settings: Settings,
    job_dir: Path,
    option_id: str,
    options: job_params.JobOptions,
    report: Reporter,
    *,
    url: str | None = None,
) -> Path:
    """Download one job into ``job_dir`` and return the finished file (a ZIP for several)."""
    user = guard.require(list(options.argv)) if options.argv else None
    logger = _ForwardingLogger(report, job_dir, verbose=bool(user and user.params.get("verbose")))
    info_path = job_dir / INFO_FILE
    if url is not None:
        _extract(settings, url, info_path, logger)

    info = json.loads(info_path.read_text(encoding="utf-8"))
    option = job_params.parse_option(option_id)
    job_params.check_option(option, info)
    job_params.check_options(option, options, info)
    plan = job_params.build_plan(option, options, job_dir, info, user)
    tracker = _Tracker(report, plan.labels)

    params = merge_params(base_params(settings, logger), plan.params)
    params["progress_hooks"] = [tracker.on_progress]
    params["postprocessor_hooks"] = [tracker.on_postprocess]
    params["post_hooks"] = [tracker.on_finished]

    report.stage("downloading", download_label(info))
    started = time.perf_counter()
    with YoutubeDL(params) as ydl:
        ydl.add_post_processor(_PlanPP(ydl, tracker), when="before_dl")
        if plan.drop_unsplit:
            ydl.add_post_processor(_DropUnsplitPP(ydl), when="post_process")
        ydl.download_with_info_file(str(info_path))
    logger.info(f"[ldlp] Finished in {time.perf_counter() - started:.1f}s")

    if plan.multi_file:
        return _pack(job_dir, info, plan, report, logger)
    if tracker.final is None:
        raise _missing_file_error(logger)
    path = Path(tracker.final)
    if not path.is_file() or not path.resolve().is_relative_to(job_dir.resolve()):
        raise LdlpError("internal", f"yt-dlp reported an unexpected file: {path.name}")
    return path


def merge_params(base: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """The job's params over the base params. Extractor args are merged per extractor (the
    PO-token provider's stay), and a user's ``max_filesize`` can only lower the server's."""
    params = base | plan
    if "extractor_args" in base and "extractor_args" in plan:
        params["extractor_args"] = {**base["extractor_args"], **plan["extractor_args"]}
    if base.get("max_filesize") and plan.get("max_filesize"):
        params["max_filesize"] = min(base["max_filesize"], plan["max_filesize"])
    return params


def outputs(job_dir: Path) -> list[Path]:
    """The files a finished job made: everything in its folder except the probe info and the
    leftovers of unfinished downloads, sorted by path."""
    files = []
    for path in sorted(job_dir.rglob("*")):
        if not path.is_file() or path == job_dir / INFO_FILE:
            continue
        if path.name.endswith(_PARTIAL_SUFFIXES) or ".part-Frag" in path.name:
            continue
        files.append(path)
    return files


def _pack(
    job_dir: Path,
    info: dict[str, Any],
    plan: job_params.DownloadPlan,
    report: Reporter,
    logger: CollectingLogger,
) -> Path:
    """Put every file the job made into one ZIP (stored: media doesn't compress) and remove
    the originals, so the disk holds each byte once."""
    files = outputs(job_dir)
    if not files:
        raise _missing_file_error(logger)
    name = job_params.suggested_name(info, "zip", plan.template) or "download.zip"
    target = job_dir / name
    if target in files:
        target = job_dir / f"{target.stem} (files).zip"
    count = len(files)
    report.stage("processing", f"Packing {count} file{'s' if count != 1 else ''} into a ZIP")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
        for path in files:
            archive.write(path, path.relative_to(job_dir).as_posix())
    for path in files:
        path.unlink(missing_ok=True)
    logger.info(f"[ldlp] Packed {count} file{'s' if count != 1 else ''} into {target.name}")
    return target


def _extract(settings: Settings, url: str, info_path: Path, logger: CollectingLogger) -> None:
    """The ``preparing`` stage of a job that has no probe info: extract and save it."""
    params = base_params(settings, logger)
    params["extract_flat"] = "in_playlist"  # a playlist comes back cheaply and is rejected
    with YoutubeDL(params) as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("_type") == "playlist":
            raise LdlpError("playlist_unsupported")
        info = ydl.sanitize_info(info)
    info_path.write_text(json.dumps(info, separators=(",", ":")), encoding="utf-8")


def _missing_file_error(logger: CollectingLogger) -> LdlpError:
    """yt-dlp returned without an error but also without a file (e.g. over ``max_filesize``)."""
    for line in reversed(logger.lines):
        if classify_message(line) == "too_large":
            return LdlpError("too_large", line)
    if logger.errors:
        return LdlpError(classify_message(logger.errors[-1]), logger.errors[-1])
    return LdlpError("internal", "yt-dlp finished without producing a file")


class _ForwardingLogger(CollectingLogger):
    """Collects like the probe's logger and forwards every line as a ``log`` event.

    The job folder is cut from paths in messages: the log shows ``Song.webm``, not the server's
    directory layout.
    """

    def __init__(self, report: Reporter, job_dir: Path, *, verbose: bool = False) -> None:
        super().__init__()
        self._report = report
        self._verbose = verbose  # the user's -v: forward yt-dlp's debug lines too
        folders = {str(job_dir), str(job_dir.resolve())}  # yt-dlp logs both forms
        self._prefixes = sorted(
            {folder + sep for folder in folders for sep in ("\\", "/")}, key=len, reverse=True
        )

    def _send(self, level: str, msg: str) -> None:
        text = str(msg)
        for prefix in self._prefixes:
            text = text.replace(prefix, "")
        if len(text) > _MAX_LOG_LEN:
            text = text[: _MAX_LOG_LEN - 1] + "…"
        self._report.log(level, text)

    def debug(self, msg: str) -> None:
        super().debug(msg)
        if self._verbose or not msg.startswith("[debug] "):
            self._send("info", msg)

    def info(self, msg: str) -> None:
        super().info(msg)
        self._send("info", msg)

    def warning(self, msg: str) -> None:
        super().warning(msg)
        self._send("warning", self.lines[-1].removeprefix("WARNING: "))

    def error(self, msg: str) -> None:
        super().error(msg)
        self._send("error", self.errors[-1])


class _PlanPP(PostProcessor):
    """Runs right before the download and tells the tracker which formats will be fetched."""

    def __init__(self, downloader: YoutubeDL, tracker: _Tracker) -> None:
        super().__init__(downloader)
        self._tracker = tracker

    def run(self, information: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        self._tracker.plan(information)
        return [], information


class _DropUnsplitPP(PostProcessor):
    """After "Split by chapters": delete the whole file once its chapters exist."""

    def run(self, information: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        if information.get("chapters") and information.get("filepath"):
            return [information["filepath"]], information
        return [], information


class _Tracker:
    """Turns yt-dlp's hooks into stage and progress reports.

    A video download fetches two formats (video, then audio) and merges them; progress covers both,
    so the bar runs once from 0 to 100 %.
    """

    def __init__(self, report: Reporter, labels: dict[str, str]) -> None:
        self._report = report
        self._labels = labels
        self._expected: dict[str, int | None] = {}  # format ID → expected size
        self._finished: dict[str, int] = {}  # format ID → bytes, for parts already done
        self._downloaded = False  # postprocessors before that (SponsorBlock…) aren't "processing"
        self.final: str | None = None

    def plan(self, info: dict[str, Any]) -> None:
        parts = info.get("requested_formats") or [info]
        self._expected = {
            str(part.get("format_id")): _int(part.get("filesize") or part.get("filesize_approx"))
            for part in parts
        }
        self._finished.clear()

    def on_progress(self, status: dict[str, Any]) -> None:
        state = status.get("status")
        if state not in ("downloading", "finished"):
            return
        format_id = str((status.get("info_dict") or {}).get("format_id"))
        if format_id not in self._expected:
            self._expected = {format_id: None}  # no plan: treat it as the only part
            self._finished.clear()
        current = _int(status.get("downloaded_bytes")) or 0
        current_total = _int(status.get("total_bytes")) or _int(status.get("total_bytes_estimate"))
        if state == "finished":
            self._finished[format_id] = current or current_total or 0
            self._downloaded = True

        done = sum(self._finished.values())
        total: int | None = done
        for part, expected in self._expected.items():
            if part in self._finished:
                continue
            size = current_total if part == format_id else expected
            total = None if size is None or total is None else total + size
        downloaded = done if format_id in self._finished else done + current

        speed = status.get("speed")
        eta = status.get("eta")
        if total and speed:
            eta = max(0, (total - downloaded) / speed)
        pct = min(100.0, round(downloaded * 100 / total, 1)) if total else None
        data = {
            "pct": pct,
            "bytes": downloaded,
            "total": total,
            "speed": round(speed) if speed else None,
            "eta": round(eta) if eta is not None else None,
        }
        self._report.progress(data, force=state == "finished")

    def on_postprocess(self, status: dict[str, Any]) -> None:
        if status.get("status") != "started":
            return
        key = str(status.get("postprocessor") or "")
        if key in _QUIET_PPS or not self._downloaded:
            return
        label = self._labels.get(key)
        if label is None:
            label = "Fixing up the file" if key.startswith("Fixup") else "Finishing up"
        self._report.stage("processing", label)

    def on_finished(self, filepath: str) -> None:
        self.final = filepath


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except TypeError, ValueError:
        return None
