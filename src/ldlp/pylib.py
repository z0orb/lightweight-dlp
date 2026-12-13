"""The ``<data>/pylib`` folder: a yt-dlp installed by the in-app updater (Phase 5, ADR-0010).

The running server never changes the folder it imported yt-dlp from: yt-dlp loads its extractors
lazily, so files swapped under a running process could mix two versions. Instead:

- an update installs into ``pylib.next`` and marks it complete with ``.complete``;
- "Reset to bundled version" leaves a ``pylib.reset`` marker;
- the next start (:func:`apply_pending`, before yt-dlp is imported) swaps ``pylib.next`` into
  place or deletes ``pylib``, then the app loads whatever ``pylib`` now holds.

This module must not import yt-dlp.
"""

import logging
import shutil
from pathlib import Path

log = logging.getLogger("ldlp.pylib")

COMPLETE = ".complete"


def live_dir(data_dir: Path) -> Path:
    return data_dir / "pylib"


def next_dir(data_dir: Path) -> Path:
    return data_dir / "pylib.next"


def reset_marker(data_dir: Path) -> Path:
    return data_dir / "pylib.reset"


def _old_dir(data_dir: Path) -> Path:
    return data_dir / "pylib.old"


def pending(data_dir: Path) -> str | None:
    """``"update"`` or ``"reset"`` when a change waits for the next start, else ``None``."""
    if reset_marker(data_dir).exists():
        return "reset"
    if (next_dir(data_dir) / COMPLETE).is_file():
        return "update"
    return None


def mark_complete(data_dir: Path) -> None:
    (next_dir(data_dir) / COMPLETE).write_text("ok\n", encoding="utf-8")


def request_reset(data_dir: Path) -> None:
    """Drop any staged update and delete ``pylib`` at the next start."""
    discard_next(data_dir)
    reset_marker(data_dir).write_text("reset\n", encoding="utf-8")


def cancel_reset(data_dir: Path) -> None:
    reset_marker(data_dir).unlink(missing_ok=True)


def discard_next(data_dir: Path) -> None:
    shutil.rmtree(next_dir(data_dir), ignore_errors=True)


def apply_pending(data_dir: Path) -> str | None:
    """Carry out a staged update or reset. Runs at startup, before yt-dlp is imported.

    Returns what was done (``"update"``, ``"reset"``) or ``None``. An incomplete ``pylib.next``
    (an install that was interrupted) is removed and the current ``pylib`` kept.
    """
    live, staged, old = live_dir(data_dir), next_dir(data_dir), _old_dir(data_dir)
    shutil.rmtree(old, ignore_errors=True)
    if reset_marker(data_dir).exists():
        shutil.rmtree(live, ignore_errors=True)
        shutil.rmtree(staged, ignore_errors=True)
        reset_marker(data_dir).unlink(missing_ok=True)
        log.info("removed the updated yt-dlp: using the bundled version")
        return "reset"
    if not staged.is_dir():
        return None
    if not (staged / COMPLETE).is_file():
        shutil.rmtree(staged, ignore_errors=True)
        return None
    if live.exists():
        live.rename(old)
    staged.rename(live)
    (live / COMPLETE).unlink(missing_ok=True)
    shutil.rmtree(old, ignore_errors=True)
    log.info("switched to the updated yt-dlp in %s", live)
    return "update"
