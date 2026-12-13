"""Staged yt-dlp updates and resets are carried out at the next start (``ldlp.pylib``)."""

from pathlib import Path

from ldlp import pylib


def _package(folder: Path, version: str) -> None:
    (folder / "yt_dlp").mkdir(parents=True)
    (folder / "yt_dlp" / "version.py").write_text(f"__version__ = {version!r}\n", encoding="utf-8")


def _version(folder: Path) -> str:
    return (folder / "yt_dlp" / "version.py").read_text(encoding="utf-8")


def test_nothing_pending(tmp_path):
    assert pylib.pending(tmp_path) is None
    assert pylib.apply_pending(tmp_path) is None


def test_a_complete_update_replaces_pylib(tmp_path):
    _package(pylib.live_dir(tmp_path), "old")
    _package(pylib.next_dir(tmp_path), "new")
    pylib.mark_complete(tmp_path)
    assert pylib.pending(tmp_path) == "update"

    assert pylib.apply_pending(tmp_path) == "update"
    live = pylib.live_dir(tmp_path)
    assert "new" in _version(live)
    assert not (live / pylib.COMPLETE).exists()
    assert not pylib.next_dir(tmp_path).exists()
    assert not (tmp_path / "pylib.old").exists()
    assert pylib.pending(tmp_path) is None


def test_a_first_update_creates_pylib(tmp_path):
    _package(pylib.next_dir(tmp_path), "new")
    pylib.mark_complete(tmp_path)
    assert pylib.apply_pending(tmp_path) == "update"
    assert "new" in _version(pylib.live_dir(tmp_path))


def test_an_interrupted_install_is_dropped(tmp_path):
    _package(pylib.live_dir(tmp_path), "old")
    _package(pylib.next_dir(tmp_path), "half")  # no .complete marker
    assert pylib.pending(tmp_path) is None
    assert pylib.apply_pending(tmp_path) is None
    assert "old" in _version(pylib.live_dir(tmp_path))
    assert not pylib.next_dir(tmp_path).exists()


def test_reset_removes_pylib_and_a_staged_update(tmp_path):
    _package(pylib.live_dir(tmp_path), "old")
    _package(pylib.next_dir(tmp_path), "new")
    pylib.mark_complete(tmp_path)
    pylib.request_reset(tmp_path)
    assert pylib.pending(tmp_path) == "reset"
    assert not pylib.next_dir(tmp_path).exists()

    assert pylib.apply_pending(tmp_path) == "reset"
    assert not pylib.live_dir(tmp_path).exists()
    assert not pylib.reset_marker(tmp_path).exists()


def test_cancel_reset(tmp_path):
    pylib.request_reset(tmp_path)
    pylib.cancel_reset(tmp_path)
    assert pylib.pending(tmp_path) is None


def test_leftover_old_folder_is_cleaned(tmp_path):
    (tmp_path / "pylib.old" / "x").mkdir(parents=True)
    pylib.apply_pending(tmp_path)
    assert not (tmp_path / "pylib.old").exists()
