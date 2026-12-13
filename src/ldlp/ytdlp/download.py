"""Run one download with yt-dlp, inside a worker process (ADR-0002, ADR-0003).

A job from a probe already has ``<job>/info.json`` (the cached probe info), so the download starts
with ``YoutubeDL.download_with_info_file`` and no second extraction. A job from a bare URL extracts
first (the ``preparing`` stage), writes the same file and continues the same way.

A playlist job (Phase 7) runs :func:`run_playlist`: each selected item is extracted and downloaded
like a job from a URL, in a folder of its own (``item-00003``). Before the next item starts, the
worker waits until at most ``AHEAD`` finished items are still waiting for the browser, so the
server's disk holds about one item (the browser's fetch deletes a delivered item's folder). A
failing item is reported and the next one starts (what yt-dlp's ``ignoreerrors`` would do).

Progress, postprocessor and log callbacks go to a :class:`Reporter`; the worker forwards them over
its pipe. Nothing here knows about processes.
"""

import gc
import json
import shutil
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.common import PostProcessor

from ldlp.config import Settings
from ldlp.urls import site_name
from ldlp.ytdlp import guard
from ldlp.ytdlp import params as job_params
from ldlp.ytdlp.base import CollectingLogger, base_params, release_memory
from ldlp.ytdlp.errors import LdlpError, classify_message, from_exception

INFO_FILE = "info.json"
PLAYLIST_FILE = "playlist.json"  # a playlist job's selected items (written by the server)
ITEM_PREFIX = "item-"
AHEAD = 1  # finished items that may wait for the browser while the next one downloads
ROOM_POLL_S = 0.25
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


class PlaylistReporter(Reporter, Protocol):
    def send(self, message: dict[str, Any]) -> None: ...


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
    extra_info: dict[str, Any] | None = None,
) -> Path:
    """Download one job into ``job_dir`` and return the finished file (a ZIP for several).

    ``extra_info`` is merged into the video's info (a playlist item's ``playlist_index``…).
    """
    user = guard.require(list(options.argv)) if options.argv else None
    logger = _ForwardingLogger(report, job_dir, verbose=bool(user and user.params.get("verbose")))
    info_path = job_dir / INFO_FILE
    if url is not None:
        _extract(settings, url, info_path, logger)

    info = json.loads(info_path.read_text(encoding="utf-8"))
    if extra_info:
        info.update(extra_info)
        info_path.write_text(json.dumps(info, separators=(",", ":")), encoding="utf-8")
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


def item_dir(job_dir: Path, index: int) -> Path:
    return job_dir / f"{ITEM_PREFIX}{index:05d}"


def run_playlist(
    settings: Settings,
    job_dir: Path,
    option_id: str,
    options: job_params.JobOptions,
    report: PlaylistReporter,
    *,
    ahead: int = AHEAD,
    wait_s: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[int, int]:
    """Download a playlist job's items one by one; returns ``(finished, failed)``.

    Item messages: ``{"t": "item", "index": 3, "state": "preparing" | "downloading" |
    "processing", "label": …}``, then ``"ready"`` with ``path`` and ``size``, or ``"error"``
    with the error fields. Progress carries ``"item": 3``.
    """
    data = json.loads((job_dir / PLAYLIST_FILE).read_text(encoding="utf-8"))
    entries = data["entries"]
    wait_s = settings.job_ttl_min * 60 if wait_s is None else wait_s
    finished = failed = 0
    for position, entry in enumerate(entries, 1):
        index = int(entry["index"])
        _wait_for_room(job_dir, ahead, wait_s, sleep)
        if shutil.disk_usage(job_dir).free < settings.min_free_disk:
            raise LdlpError("disk_full", "The server ran low on disk space during the playlist.")
        folder = item_dir(job_dir, index)
        folder.mkdir()
        item = _ItemReporter(report, index)
        report.log(
            "info", f"[ldlp] Item {position} of {len(entries)}: {entry.get('title') or index}"
        )
        item.stage("preparing", "Getting video info")
        try:
            if not entry.get("url"):
                raise LdlpError("unavailable", "The playlist gives no link for this item.")
            extra = _playlist_fields(data, entry, position)
            path = run(
                settings, folder, option_id, options, item, url=entry["url"], extra_info=extra
            )
            _keep_only(folder, path)
            item.ready(path)
        except Exception as exc:
            error = from_exception(exc)
            report.log("error", f"[ldlp] Item {index} failed: {error.to_dict()['message']}")
            item.failed(error)
            shutil.rmtree(folder, ignore_errors=True)
            failed += 1
            continue
        finally:
            gc.collect()  # the item's info and player script; the next Deno run needs the room
            release_memory()
        finished += 1
    return finished, failed


def _keep_only(folder: Path, path: Path) -> None:
    """Delete everything in an item's folder but its finished file (info.json, leftovers).
    Compared resolved: yt-dlp reports an absolute path, the folder may be relative."""
    keep = path.resolve()
    for leftover in folder.rglob("*"):
        if leftover.is_file() and leftover.resolve() != keep:
            leftover.unlink(missing_ok=True)


def _playlist_fields(data: dict[str, Any], entry: dict[str, Any], position: int) -> dict[str, Any]:
    """The fields yt-dlp's own playlist loop adds to each item (for file name templates)."""
    return {
        "playlist": data.get("title"),
        "playlist_title": data.get("title"),
        "playlist_id": data.get("id"),
        "playlist_index": int(entry["index"]),
        "playlist_count": data.get("count"),
        "n_entries": data.get("count"),
        "playlist_autonumber": position,
    }


def _wait_for_room(
    job_dir: Path, ahead: int, wait_s: float, sleep: Callable[[float], None]
) -> None:
    """Wait while more than ``ahead`` finished items wait for the browser (their folders go when
    they are delivered). Nobody fetching for ``wait_s`` ends the job."""
    waited = 0.0
    while sum(1 for p in job_dir.glob(f"{ITEM_PREFIX}*") if p.is_dir()) > ahead:
        if waited >= wait_s:
            raise LdlpError("expired", "Nobody fetched the finished items in time.")
        sleep(ROOM_POLL_S)
        waited += ROOM_POLL_S


class _ItemReporter:
    """A job's reporter for one playlist item: stages become item states, progress gets the
    item number."""

    def __init__(self, report: PlaylistReporter, index: int) -> None:
        self._report = report
        self._index = index

    def stage(self, stage: str, label: str) -> None:
        self._report.send({"t": "item", "index": self._index, "state": stage, "label": label})

    def progress(self, data: dict[str, Any], *, force: bool = False) -> None:
        self._report.progress({**data, "item": self._index}, force=force)

    def log(self, level: str, msg: str) -> None:
        self._report.log(level, msg)

    def ready(self, path: Path) -> None:
        self._report.send(
            {
                "t": "item",
                "index": self._index,
                "state": "ready",
                "path": str(path),
                "size": path.stat().st_size,
            }
        )

    def failed(self, error: LdlpError) -> None:
        self._report.send(
            {
                "t": "item",
                "index": self._index,
                "state": "error",
                "code": error.code,
                "detail": error.detail,
                "message": error.message,
                "hint": error.hint,
            }
        )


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
