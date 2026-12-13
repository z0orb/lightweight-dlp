"""The yt-dlp side of a job, with ``YoutubeDL`` replaced by a fake (no network, no ffmpeg)."""

import json
from pathlib import Path
from typing import ClassVar

import pytest

from conftest import load_fixture
from ldlp.config import Settings
from ldlp.ytdlp import download
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.params import JobOptions


class Report:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    def stage(self, stage, label) -> None:
        self.events.append(("stage", stage, label))

    def progress(self, data, *, force=False) -> None:
        self.events.append(("progress", data))

    def log(self, level, msg) -> None:
        self.events.append(("log", level, msg))

    def of(self, kind: str) -> list[tuple]:
        return [event[1:] for event in self.events if event[0] == kind]


class FakeYoutubeDL:
    """Plays a short, scripted download through the hooks yt-dlp would call."""

    instances: ClassVar[list[FakeYoutubeDL]] = []
    script = "ok"
    extracted = None

    def __init__(self, params) -> None:
        self.params = params
        self.calls: list[tuple] = []
        self.pps: list[tuple] = []
        FakeYoutubeDL.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass

    # Called by yt-dlp's PostProcessor wrapper around run().
    def to_console_title(self, *args, **kwargs) -> None:
        pass

    def evaluate_outtmpl(self, template, info, *args, **kwargs) -> str:
        return ""

    def add_post_processor(self, pp, when="post_process") -> None:
        self.pps.append((pp, when))

    def extract_info(self, url, download=True):
        self.calls.append(("extract_info", url, download))
        return FakeYoutubeDL.extracted

    @staticmethod
    def sanitize_info(info, remove_private_keys=False):
        return info

    def download_with_info_file(self, path):
        self.calls.append(("download_with_info_file", path))
        info = json.loads(Path(path).read_text(encoding="utf-8"))
        job_dir = Path(self.params["paths"]["home"])
        logger = self.params["logger"]
        progress = self.params["progress_hooks"][0]
        postprocess = self.params["postprocessor_hooks"][0]
        for pp, when in self.pps:
            assert when == "before_dl"
            pp.run({**info, "format_id": "251"})
        logger.debug(f"[download] Destination: {job_dir / 'Song.webm'}")
        logger.debug("[debug] invisible")
        if self.script == "too_large":
            logger.debug(
                "[download] File is larger than max-filesize (5 bytes > 1 bytes). Aborting."
            )
            return 0
        if self.script == "silent":
            return 0
        if self.script == "error_line":
            logger.error("ERROR: unable to download video data: HTTP Error 404: Not Found")
            return 1
        info_dict = {"format_id": "251"}
        progress({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100,
                  "speed": 25.0, "eta": 2, "info_dict": info_dict})  # fmt: skip
        progress({"status": "finished", "downloaded_bytes": 100, "total_bytes": 100,
                  "info_dict": info_dict})  # fmt: skip
        for key in ("ThumbnailsConvertor", "ExtractAudio", "Metadata", "MoveFiles"):
            postprocess({"status": "started", "postprocessor": key})
            postprocess({"status": "finished", "postprocessor": key})
        final = job_dir / "Song.mp3" if self.script == "ok" else job_dir.parent / "outside.mp3"
        final.write_bytes(b"ID3")
        for hook in self.params["post_hooks"]:
            hook(str(final))
        return 0


@pytest.fixture
def fake_ydl(monkeypatch):
    FakeYoutubeDL.instances = []
    FakeYoutubeDL.script = "ok"
    FakeYoutubeDL.extracted = None
    monkeypatch.setattr(download, "YoutubeDL", FakeYoutubeDL)
    return FakeYoutubeDL


@pytest.fixture
def job_dir(tmp_path) -> Path:
    path = tmp_path / "jobs" / "j_test"
    path.mkdir(parents=True)
    return path


def write_info(job_dir: Path, name: str = "youtube_music") -> None:
    (job_dir / download.INFO_FILE).write_text(json.dumps(load_fixture(name)), encoding="utf-8")


def run(job_dir: Path, option_id: str = "a:mp3:320", **kwargs) -> tuple[Path, Report]:
    report = Report()
    settings = Settings(data_dir=job_dir.parent.parent)
    path = download.run(settings, job_dir, option_id, JobOptions(), report, **kwargs)
    return path, report


def test_download_reuses_the_probe_info(fake_ydl, job_dir):
    write_info(job_dir)
    path, report = run(job_dir)

    assert path == job_dir / "Song.mp3"
    (ydl,) = fake_ydl.instances
    assert ydl.calls == [("download_with_info_file", str(job_dir / "info.json"))]  # no extraction
    assert ydl.params["format"] == "bestaudio/best"
    assert ydl.params["paths"]["home"] == str(job_dir)
    assert ydl.params["windowsfilenames"] is True  # from the base params
    assert report.of("stage") == [
        ("downloading", "Downloading from YouTube"),
        ("processing", "Converting to MP3"),
        ("processing", "Adding cover art & tags"),
    ]
    assert report.of("progress") == [
        ({"pct": 50.0, "bytes": 50, "total": 100, "speed": 25, "eta": 2},),
        ({"pct": 100.0, "bytes": 100, "total": 100, "speed": None, "eta": None},),
    ]


def test_log_lines_are_forwarded_without_the_job_folder(fake_ydl, job_dir):
    write_info(job_dir)
    _, report = run(job_dir)
    messages = [msg for _, msg in report.of("log")]
    assert "[download] Destination: Song.webm" in messages
    assert not [m for m in messages if "[debug]" in m]
    assert not [m for m in messages if str(job_dir) in m]


def test_job_from_a_url_extracts_first(fake_ydl, job_dir):
    fake_ydl.extracted = load_fixture("youtube_music")
    path, _ = run(job_dir, url="https://www.youtube.com/watch?v=FUyIG3jXTwg")

    extractor, downloader = fake_ydl.instances
    assert extractor.calls == [
        ("extract_info", "https://www.youtube.com/watch?v=FUyIG3jXTwg", False)
    ]
    assert extractor.params["extract_flat"] == "in_playlist"
    assert downloader.calls == [("download_with_info_file", str(job_dir / "info.json"))]
    stored = json.loads((job_dir / "info.json").read_text(encoding="utf-8"))
    assert stored["id"] == "FUyIG3jXTwg"
    assert path.name == "Song.mp3"


def test_job_from_a_playlist_url_is_refused(fake_ydl, job_dir):
    fake_ydl.extracted = {"_type": "playlist", "entries": []}
    with pytest.raises(LdlpError) as caught:
        run(job_dir, url="https://example.com/list")
    assert caught.value.code == "playlist_unsupported"


def test_option_must_exist_in_the_info(fake_ydl, job_dir):
    write_info(job_dir)
    with pytest.raises(LdlpError) as caught:
        run(job_dir, "a:orig:999")
    assert caught.value.code == "invalid_option"
    assert fake_ydl.instances == []


@pytest.mark.parametrize(
    ("script", "code"),
    [("too_large", "too_large"), ("silent", "internal"), ("error_line", "unavailable")],
)
def test_no_file_becomes_a_clear_error(fake_ydl, job_dir, script, code):
    write_info(job_dir)
    fake_ydl.script = script
    with pytest.raises(LdlpError) as caught:
        run(job_dir)
    assert caught.value.code == code


def test_a_file_outside_the_job_folder_is_refused(fake_ydl, job_dir):
    write_info(job_dir)
    fake_ydl.script = "outside"
    with pytest.raises(LdlpError) as caught:
        run(job_dir)
    assert caught.value.code == "internal"


# --- progress across merged formats ------------------------------------------------------------


def test_progress_covers_both_parts_of_a_video():
    report = Report()
    tracker = download._Tracker(report, {"Merger": "Merging video and audio"})
    tracker.plan({"requested_formats": [{"format_id": "137", "filesize": 1000},
                                        {"format_id": "140", "filesize_approx": 500}]})  # fmt: skip

    def hook(status, fid, done, total):
        tracker.on_progress({"status": status, "downloaded_bytes": done, "total_bytes": total,
                             "speed": 100.0, "info_dict": {"format_id": fid}})  # fmt: skip

    hook("downloading", "137", 500, 1000)
    hook("finished", "137", 1000, 1000)
    hook("downloading", "140", 250, 500)
    hook("finished", "140", 500, 500)
    tracker.on_postprocess({"status": "started", "postprocessor": "Merger"})

    progress = [data for (data,) in report.of("progress")]
    assert [(p["bytes"], p["total"], p["pct"]) for p in progress] == [
        (500, 1500, 33.3),
        (1000, 1500, 66.7),
        (1250, 1500, 83.3),
        (1500, 1500, 100.0),
    ]
    assert progress[0]["eta"] == 10  # (1500 - 500) / 100 B/s
    assert report.of("stage") == [("processing", "Merging video and audio")]


def test_progress_without_known_sizes():
    report = Report()
    tracker = download._Tracker(report, {})
    tracker.on_progress({"status": "downloading", "downloaded_bytes": 300,
                         "info_dict": {"format_id": "x"}})  # fmt: skip
    ((data,),) = report.of("progress")
    assert data == {"pct": None, "bytes": 300, "total": None, "speed": None, "eta": None}


def test_estimated_total_is_used():
    report = Report()
    tracker = download._Tracker(report, {})
    tracker.on_progress({"status": "downloading", "downloaded_bytes": 10,
                         "total_bytes_estimate": 40, "info_dict": {"format_id": "x"}})  # fmt: skip
    ((data,),) = report.of("progress")
    assert data["pct"] == 25.0


@pytest.mark.parametrize(
    ("key", "label"),
    [
        ("FixupM4a", "Fixing up the file"),
        ("FixupM3u8", "Fixing up the file"),
        ("SomethingNew", "Finishing up"),
        ("ThumbnailsConvertor", None),
        ("MoveFiles", None),  # the key yt-dlp really reports
        ("MoveFilesAfterDownload", None),
        ("_Plan", None),
        ("SponsorBlock", None),
        ("SubtitlesConvertor", None),
        ("_DropUnsplit", None),
    ],
)
def test_postprocessor_labels(key, label):
    report = Report()
    tracker = download._Tracker(report, {})
    tracker.on_progress(
        {"status": "finished", "downloaded_bytes": 1, "info_dict": {"format_id": "x"}}
    )
    tracker.on_postprocess({"status": "started", "postprocessor": key})
    tracker.on_postprocess({"status": "finished", "postprocessor": key})
    assert report.of("stage") == ([("processing", label)] if label else [])


def test_postprocessors_before_the_download_are_not_processing():
    """SponsorBlock, MetadataParser and the like run before the download (when="after_filter",
    "pre_process"): they must not move the job to "processing" while it still downloads."""
    report = Report()
    tracker = download._Tracker(report, {"ModifyChapters": "Removing non-music parts"})
    tracker.on_postprocess({"status": "started", "postprocessor": "ModifyChapters"})
    assert report.of("stage") == []
    tracker.on_progress(
        {"status": "finished", "downloaded_bytes": 1, "info_dict": {"format_id": "x"}}
    )
    tracker.on_postprocess({"status": "started", "postprocessor": "ModifyChapters"})
    assert report.of("stage") == [("processing", "Removing non-music parts")]


def test_download_label():
    assert download.download_label({"webpage_url": "https://youtu.be/FUyIG3jXTwg"}) == (
        "Downloading from YouTube"
    )
    assert download.download_label({"webpage_url": "https://www.example.org/a.mp3"}) == (
        "Downloading from example.org"
    )
    assert download.download_label({}) == "Downloading from the site"


def test_log_lines_drop_the_absolute_form_of_a_relative_job_folder(tmp_path, monkeypatch):
    """With a relative data dir (native dev), yt-dlp still logs absolute paths (MoveFiles)."""
    monkeypatch.chdir(tmp_path)
    relative = Path("data") / "jobs" / "j_x"
    relative.mkdir(parents=True)
    lines: list[str] = []

    class Report:
        def log(self, level, msg):
            lines.append(msg)

    logger = download._ForwardingLogger(Report(), relative)
    logger.info(
        f'[MoveFiles] Moving file "{relative / "a.opus"}" to "{relative.resolve() / "a.opus"}"'
    )
    assert lines == ['[MoveFiles] Moving file "a.opus" to "a.opus"']


# --- several files: one ZIP (Phase 6) ----------------------------------------------------------


def test_outputs_skip_probe_info_and_partial_files(tmp_path):
    for name in ("info.json", "a.opus", "a.opus.part", "b.ytdl", "c.part-Frag3", "d.temp"):
        (tmp_path / name).write_text("x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "e.srt").write_text("x")
    assert download.outputs(tmp_path) == [tmp_path / "a.opus", tmp_path / "sub" / "e.srt"]


def test_pack_puts_every_file_into_one_zip(tmp_path):
    import zipfile

    from ldlp.ytdlp import params as job_params

    (tmp_path / "info.json").write_text("{}")
    (tmp_path / "01 - Intro.opus").write_bytes(b"one")
    (tmp_path / "02 - Song.opus").write_bytes(b"two")
    plan = job_params.DownloadPlan(params={}, labels={}, ext="zip", multi_file=True)
    report = Report()
    path = download._pack(
        tmp_path, {"id": "x", "title": "Album"}, plan, report, download.CollectingLogger()
    )
    assert path == tmp_path / "Album.zip"
    with zipfile.ZipFile(path) as archive:
        assert archive.namelist() == ["01 - Intro.opus", "02 - Song.opus"]
        assert archive.read("02 - Song.opus") == b"two"
        assert all(i.compress_type == zipfile.ZIP_STORED for i in archive.infolist())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Album.zip", "info.json"]
    assert report.of("stage") == [("processing", "Packing 2 files into a ZIP")]


def test_pack_without_files_fails(tmp_path):
    from ldlp.ytdlp import params as job_params

    plan = job_params.DownloadPlan(params={}, labels={}, ext="zip", multi_file=True)
    with pytest.raises(LdlpError):
        download._pack(tmp_path, {"id": "x"}, plan, Report(), download.CollectingLogger())


def test_drop_unsplit_only_with_chapters():
    pp = download._DropUnsplitPP(None)
    assert pp.run({"filepath": "a.opus", "chapters": [{"title": "x"}]})[0] == ["a.opus"]
    assert pp.run({"filepath": "a.opus", "chapters": None})[0] == []


def test_merge_params_keeps_server_extractor_args_and_lowest_size():
    base = {"extractor_args": {"youtubepot-bgutilhttp": {"base_url": ["u"]}}, "max_filesize": 100}
    plan = {"extractor_args": {"youtube": {"player_client": ["web"]}}, "max_filesize": 500}
    merged = download.merge_params(base, plan)
    assert merged["extractor_args"] == {
        "youtubepot-bgutilhttp": {"base_url": ["u"]},
        "youtube": {"player_client": ["web"]},
    }
    assert merged["max_filesize"] == 100
    assert download.merge_params(base, {"max_filesize": 50})["max_filesize"] == 50


def test_verbose_flag_forwards_debug_lines(tmp_path):
    report = Report()
    logger = download._ForwardingLogger(report, tmp_path, verbose=True)
    logger.debug("[debug] yt-dlp version x")
    quiet = download._ForwardingLogger(report, tmp_path)
    quiet.debug("[debug] hidden")
    assert report.of("log") == [("info", "[debug] yt-dlp version x")]
