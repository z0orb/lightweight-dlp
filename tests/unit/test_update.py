"""yt-dlp version handling and the pip command (``ldlp.ytdlp.update``)."""

import sys
from pathlib import Path

import pytest

from ldlp.ytdlp import update


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("2026.12.06", "2026.12.12"),
        ("2026.9.30", "2026.10.1"),
        ("2026.12.12", "2026.12.12.235104.dev0"),
        ("2026.12.10.232943.dev0", "2026.12.12"),
        ("2026.12.12.1.dev0", "2026.12.12.235104.dev0"),
    ],
)
def test_version_order(older, newer):
    assert update.version_key(older) < update.version_key(newer)


def test_leading_zeros_compare_equal():
    assert update.version_key("2026.12.06") == update.version_key("2026.12.6")


def test_channel_of():
    assert update.channel_of("2026.12.12") == "stable"
    assert update.channel_of("2026.12.12.235104.dev0") == "nightly"


def test_latest_from_releases_skips_yanked_and_empty():
    data = {
        "releases": {
            "2026.12.06": [{"yanked": False}],
            "2026.12.12": [{"yanked": False}],
            "2026.12.13": [{"yanked": True}],
            "2026.12.14": [],
            "2026.12.10.232943.dev0": [{"yanked": False}],
            "2026.12.12.235104.dev0": [{"yanked": False}],
        }
    }
    assert update.latest_from_releases(data) == {
        "stable": "2026.12.12",
        "nightly": "2026.12.12.235104.dev0",
    }


def test_latest_from_releases_nightly_includes_a_newer_stable():
    data = {"releases": {"2026.12.10.1.dev0": [{}], "2026.12.12": [{}]}}
    assert update.latest_from_releases(data) == {"stable": "2026.12.12", "nightly": "2026.12.12"}


def test_latest_from_releases_empty():
    assert update.latest_from_releases({}) == {"stable": None, "nightly": None}


LATEST = {"stable": "2026.12.12", "nightly": "2026.12.12.235104.dev0"}


@pytest.mark.parametrize(
    ("running", "running_channel", "channel", "expected"),
    [
        ("2026.12.06", "stable", "stable", True),
        ("2026.12.12", "stable", "stable", False),
        ("2026.12.06", "stable", "nightly", True),
        # an installed nightly reports itself without PyPI's ".dev0"
        ("2026.12.12.235104", "nightly", "nightly", False),
        ("2026.12.10.232943", "nightly", "nightly", True),
        # back to stable after a nightly: an update, although the release is "older"
        ("2026.12.12.235104", "nightly", "stable", True),
        ("2026.12.13", "stable", "stable", False),  # newer than PyPI's (a check from yesterday)
    ],
)
def test_update_available(running, running_channel, channel, expected):
    assert update.update_available(running, running_channel, channel, LATEST) is expected


def test_update_available_without_a_check():
    assert update.update_available("2026.12.06", "stable", "stable", {"stable": None}) is False


def test_same_version_ignores_the_dev_suffix():
    assert update.same_version("2026.12.12.235104", "2026.12.12.235104.dev0")
    assert not update.same_version("2026.12.12", "2026.12.12.235104.dev0")


def test_pip_command_stable(tmp_path):
    command = update.pip_command(tmp_path / "pylib.next", "stable")
    assert command[1:4] == ["-m", "pip", "install"]
    assert command[command.index("--target") + 1] == str(tmp_path / "pylib.next")
    assert "--upgrade" in command
    assert "--no-cache-dir" in command
    assert "--pre" not in command
    assert command[-1] == "yt-dlp[default]"


def test_pip_command_nightly_allows_pre_releases(tmp_path):
    assert "--pre" in update.pip_command(tmp_path, "nightly")


def test_pip_python_has_pip():
    import subprocess

    result = subprocess.run(  # noqa: S603 - the interpreter the updater will use
        [update.pip_python(), "-m", "pip", "--version"], capture_output=True, timeout=60
    )
    assert result.returncode == 0


def test_pip_env_keeps_temporary_files_in_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PIP_INDEX_URL", "https://evil.example/simple")
    monkeypatch.setenv("PYTHONPATH", "/somewhere")
    env = update.pip_env(tmp_path)
    assert env["TMPDIR"] == env["TEMP"] == str(tmp_path)
    assert "PIP_INDEX_URL" not in env
    assert "PYTHONPATH" not in env


def _fake_ytdlp(target: Path, version: str = "2099.1.1", *, broken: bool = False) -> None:
    package = target / "yt_dlp"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("raise ImportError('boom')\n" if broken else "", "utf-8")
    (package / "version.py").write_text(f"__version__ = {version!r}\n", encoding="utf-8")


def test_staged_version_reads_the_installed_package(tmp_path):
    _fake_ytdlp(tmp_path)
    assert update.staged_version(tmp_path) == "2099.1.1"


def test_staged_version_rejects_a_broken_install(tmp_path):
    _fake_ytdlp(tmp_path, broken=True)
    with pytest.raises(RuntimeError, match="doesn't import"):
        update.staged_version(tmp_path)


def test_staged_version_rejects_an_empty_folder(tmp_path):
    # Without yt_dlp in the folder, the venv's copy would load: that must not count.
    with pytest.raises(RuntimeError):
        update.staged_version(tmp_path)


def test_running_reports_the_bundled_version(tmp_path):
    info = update.running(tmp_path / "pylib")
    assert info["source"] == "bundled"
    assert info["channel"] == "stable"
    assert info["version"] == sys.modules["yt_dlp.version"].__version__
