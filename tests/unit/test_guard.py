"""The yt-dlp option guard (04-security.md → yt-dlp option guard)."""

import pytest

from ldlp.ytdlp import guard
from ldlp.ytdlp.errors import LdlpError


def errors(argv):
    return [(p.flag, p.message) for p in guard.check(argv).errors]


# --- acceptance: the examples from phase-6.md --------------------------------------------------


def test_exec_is_refused_with_a_reason():
    assert errors(["--exec", "rm -rf /"]) == [("--exec", guard.DENIED_DESTS["exec_cmd"])]


def test_output_outside_the_job_folder_is_refused():
    (problem,) = guard.check(["-o", "/etc/x"]).errors
    assert problem.flag == "--output"
    assert "not a path" in problem.message


def test_audio_quality_is_accepted():
    result = guard.check(["--audio-quality", "0"])
    assert result.ok
    assert result.argv == ["--audio-quality", "0"]


# --- denied options ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "flag"),
    [
        (["--exec-before-download", "id"], "--exec-before-download"),
        (["--no-exec"], "--no-exec"),
        (["--use-postprocessor", "Exec:exec_cmd=id"], "--use-postprocessor"),
        (["--downloader", "aria2c"], "--downloader"),
        (["--downloader-args", "aria2c:--on-download-complete=x"], "--downloader-args"),
        (["--ppa", "ffmpeg:-i /etc/passwd"], "--postprocessor-args"),
        (["--config-locations", "/etc/passwd"], "--config-locations"),
        (["--plugin-dirs", "/var/x"], "--plugin-dirs"),
        (["-P", "/var/x"], "--paths"),
        (["-a", "/etc/passwd"], "--batch-file"),
        (["--load-info-json", "/etc/passwd"], "--load-info-json"),
        (["--cookies", "/data/secrets/cookies.txt"], "--cookies"),
        (["--no-cookies"], "--no-cookies"),
        (["--cookies-from-browser", "chrome"], "--cookies-from-browser"),
        (["--cache-dir", "/var/x"], "--cache-dir"),
        (["--rm-cache-dir"], "--rm-cache-dir"),
        (["--ffmpeg-location", "/bin/sh"], "--ffmpeg-location"),
        (["--print-to-file", "title", "/etc/x"], "--print-to-file"),
        (["--download-archive", "/etc/x"], "--download-archive"),
        (["--netrc"], "--netrc"),
        (["--netrc-cmd", "id"], "--netrc-cmd"),
        (["-U"], "--update"),
        (["--update-to", "nightly"], "--update-to"),
        (["--alias", "x", "--exec {0}"], "--alias"),
        (["--version"], "--version"),
        (["-h"], "--help"),
        (["--proxy", "socks5://x:1"], "--proxy"),
        (["--js-runtimes", "node:/bin/sh"], "--js-runtimes"),
        (["--remote-components", "ejs:github"], "--remote-components"),
        (["--enable-file-urls"], "--enable-file-urls"),
        (["--client-certificate", "/etc/x"], "--client-certificate"),
        (["--write-pages"], "--write-pages"),
        (["-F"], "--list-formats"),
        (["--list-extractors"], "--list-extractors"),
        (["--no-windows-filenames"], "--no-windows-filenames"),
    ],
)
def test_denied_options(argv, flag):
    (problem,) = guard.check(argv).errors
    assert problem.flag == flag
    assert problem.message


def test_abbreviations_resolve_to_the_real_option():
    assert [flag for flag, _ in errors(["--config-loc", "x"])] == ["--config-locations"]
    assert [flag for flag, _ in errors(["--ffmpeg-loc", "x"])] == ["--ffmpeg-location"]


def test_equals_form_is_checked_too():
    assert [flag for flag, _ in errors(["--exec=rm -rf /"])] == ["--exec"]


def test_every_denied_option_is_reported():
    assert [flag for flag, _ in errors(["--exec", "x", "-v", "--cookies", "c"])] == [
        "--exec",
        "--cookies",
    ]


def test_denied_options_do_nothing_while_parsing(monkeypatch, capsys):
    """--version would print and exit; --config-locations would read a file. Neither happens."""
    import yt_dlp.utils

    opened = []
    monkeypatch.setattr(yt_dlp.utils.Config, "read_file", lambda *a, **k: opened.append(a))
    assert guard.check(["--version", "--config-locations", "/etc/passwd"]).errors
    assert opened == []
    assert capsys.readouterr().out == ""


def test_preset_aliases_are_expanded_and_checked():
    result = guard.check(["-t", "mp3"])
    assert result.ok
    assert result.argv == ["--preset-alias", "mp3"]  # the expansion isn't repeated
    assert result.format_flags == ["--format", "--extract-audio", "--audio-format"]
    assert result.ext == "mp3"


# --- other problems ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "text"),
    [
        (["--no-such-option"], "No such option"),
        (["--socket-timeout", "soon"], "invalid floating-point value"),
        (["--exe", "x"], "Ambiguous option"),
        (["https://www.youtube.com/watch?v=x"], "link goes in the link box"),
        (["-O", "title"], "no file to download"),
        (["--skip-download"], "no file to download"),
        (["--simulate"], "no file to download"),
        ("--exec x", "list of strings"),
        ([1, 2], "list of strings"),
        (["x" * 3000], "Too many or too long"),
        (["-v"] * 201, "Too many or too long"),
    ],
)
def test_problems(argv, text):
    result = guard.check(argv)
    assert not result.ok
    assert text in result.errors[0].message


@pytest.mark.parametrize(
    "template",
    ["/etc/x", "\\\\server\\share\\x", "C:\\x", "c:x", "~/x", "../x", "a/../../x", "a\\..\\x", ""],
)
def test_bad_templates(template):
    assert guard.check_template(template) is not None


@pytest.mark.parametrize(
    "template",
    ["%(title)s.%(ext)s", "sub/%(title)s.%(ext)s", "%(title|../x)s.%(ext)s", "a..b.%(ext)s"],
)
def test_good_templates(template):
    assert guard.check_template(template) is None


def test_templates_without_folders():
    assert guard.check_template("a/b.%(ext)s", folders=False) is not None
    assert guard.check_template("a - b.%(ext)s", folders=False) is None


def test_every_output_template_type_is_checked():
    (problem,) = guard.check(["-o", "thumbnail:../x"]).errors
    assert problem.flag == "--output thumbnail:"


def test_require_raises_invalid_option():
    with pytest.raises(LdlpError) as caught:
        guard.require(["--exec", "x"])
    assert caught.value.code == "invalid_option"
    assert caught.value.detail.startswith("--exec: ")
    assert guard.require([]).params == {}


# --- what the flags change ---------------------------------------------------------------------


def test_only_changed_params_are_kept():
    result = guard.check(["--extractor-args", "youtube:player_client=web", "-N", "4"])
    assert result.params == {
        "extractor_args": {"youtube": {"player_client": ["web"]}},
        "concurrent_fragment_downloads": 4,
    }
    assert result.postprocessors == []  # yt-dlp's default FFmpegConcat is dropped
    assert not result.changes_format
    assert not result.extra_files


def test_format_flags():
    result = guard.check(["-x", "--audio-format", "flac"])
    assert result.changes_format
    assert result.ext == "flac"
    assert [pp["key"] for pp in result.postprocessors] == ["FFmpegExtractAudio"]
    assert not guard.check(["--audio-quality", "0"]).changes_format  # no effect without -x


@pytest.mark.parametrize(
    ("argv", "extra"),
    [
        (["--write-info-json"], True),
        (["--write-thumbnail"], True),
        (["--embed-thumbnail"], False),
        (["--write-thumbnail", "--embed-thumbnail"], True),  # yt-dlp keeps the image then
        (["--write-subs"], True),
        (["--embed-subs"], False),
        (["--write-subs", "--embed-subs"], True),
        (["--split-chapters"], True),
        (["-k"], True),
        (["--embed-metadata"], False),
    ],
)
def test_extra_files(argv, extra):
    assert guard.check(argv).extra_files is extra


def test_summary_shape():
    summary = guard.check(["--embed-thumbnail"]).summary()
    assert summary == {
        "ok": True,
        "argv": ["--embed-thumbnail"],
        "errors": [],
        "warnings": [],
        "changes_format": False,
        "format_flags": [],
        "ext": None,
        "extra_files": False,
    }
