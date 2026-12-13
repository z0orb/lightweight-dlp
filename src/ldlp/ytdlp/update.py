"""yt-dlp versions and the in-app updater's yt-dlp side (Phase 5, ADR-0009).

- :func:`running` — the yt-dlp this process imported, and whether it came from ``<data>/pylib``.
- :func:`latest_from_pypi` — newest stable and nightly versions from PyPI's JSON API.
- :func:`pip_command` — ``pip install --upgrade --target <dir> [--pre] "yt-dlp[default]"``.
- :func:`staged_version` — the version an install put into a folder, read in a clean interpreter.

yt-dlp itself is imported only inside :func:`running`, so the entry point can import this module.
"""

import gzip
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
PACKAGE = "yt-dlp[default]"
PYPI_TIMEOUT_S = 15
_NUMBERS = re.compile(r"\d+")
_DEV = re.compile(r"\.dev\d*$")


def version_key(version: str) -> tuple[int, ...]:
    """Sortable key for yt-dlp versions: ``2026.12.12`` < ``2026.12.12.235104.dev0``.

    yt-dlp versions are dates, with nightlies adding a build time and ``.devN``. A nightly built
    after a stable release of the same day counts as newer, which matches how they're made.
    """
    head = _DEV.sub("", version.split("+", 1)[0])
    return tuple(int(n) for n in _NUMBERS.findall(head))


def is_nightly(version: str) -> bool:
    return ".dev" in version


def channel_of(version: str) -> str:
    return "nightly" if is_nightly(version) else "stable"


def latest_from_releases(data: dict[str, Any]) -> dict[str, str | None]:
    """``{"stable": …, "nightly": …}`` from PyPI's project JSON. Yanked releases are skipped;
    "nightly" is the newest release of any kind (the nightly channel includes stable releases)."""
    releases = data.get("releases") or {}
    usable = [
        version
        for version, files in releases.items()
        if files and not all(f.get("yanked") for f in files)
    ]
    stable = [v for v in usable if not is_nightly(v)]
    return {
        "stable": max(stable, key=version_key) if stable else None,
        "nightly": max(usable, key=version_key) if usable else None,
    }


def latest_from_pypi(timeout: float = PYPI_TIMEOUT_S) -> dict[str, str | None]:
    """Ask PyPI for the newest versions (blocking; run it on a thread). Raises ``OSError``."""
    request = urllib.request.Request(
        PYPI_URL, headers={"Accept-Encoding": "gzip", "User-Agent": "lightweight-dlp"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    try:
        return latest_from_releases(json.loads(body))
    except (ValueError, AttributeError) as exc:
        raise OSError(f"unexpected answer from PyPI: {exc}") from None


def same_version(a: str, b: str) -> bool:
    """``2026.12.12.235104`` (what a nightly reports itself as) equals PyPI's
    ``2026.12.12.235104.dev0``."""
    return version_key(a) == version_key(b)


def update_available(
    running_version: str, running_channel: str, channel: str, latest: dict[str, str | None]
) -> bool:
    """Whether installing ``latest[channel]`` would change the running yt-dlp.

    Switching channel counts as an update (stable after a nightly goes back to the release)."""
    target = latest.get(channel)
    if not target:
        return False
    if running_channel != channel:
        return not same_version(target, running_version)
    return version_key(target) > version_key(running_version)


def running(pylib: Path) -> dict[str, Any]:
    """The imported yt-dlp: ``{"version", "channel": "stable" | "nightly",
    "source": "updated" | "bundled"}``. A nightly's version has no ``.dev0``; its channel comes
    from ``yt_dlp.version.CHANNEL`` (``nightly``, or ``master`` for even newer builds)."""
    import yt_dlp
    from yt_dlp.version import CHANNEL, __version__

    source = "bundled"
    try:
        Path(yt_dlp.__file__).resolve().relative_to(pylib.resolve())
        source = "updated"
    except ValueError:
        pass
    channel = "stable" if CHANNEL == "stable" and not is_nightly(__version__) else "nightly"
    return {"version": __version__, "channel": channel, "source": source}


def pip_python() -> str:
    """An interpreter that has pip, with the same Python version as this one.

    uv's virtual environments have no pip; their base interpreter (the image's system Python)
    does. Packages go into ``--target``, so the base interpreter's own packages stay untouched.
    """
    if importlib.util.find_spec("pip") is not None:
        return sys.executable
    return getattr(sys, "_base_executable", sys.executable)


def pip_command(target: Path, channel: str) -> list[str]:
    command = [
        pip_python(),
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--target",
        str(target),
        "--only-binary",
        ":all:",
        "--no-cache-dir",
        "--no-input",
        "--disable-pip-version-check",
        "--no-warn-script-location",
        "--progress-bar",
        "off",
    ]
    if channel == "nightly":
        command.append("--pre")
    command.append(PACKAGE)
    return command


def pip_env(tmp_dir: Path) -> dict[str, str]:
    """pip's environment: temporary files in the data volume (``/tmp`` is a small tmpfs that
    counts as memory), no user config, unbuffered output for the live log."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON"))}
    env |= {
        "TMPDIR": str(tmp_dir),
        "TEMP": str(tmp_dir),
        "TMP": str(tmp_dir),
        "PIP_CONFIG_FILE": os.devnull,
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return env


_VERSION_CODE = (
    "import sys; sys.path.insert(0, sys.argv[1]); import yt_dlp; from yt_dlp.version import "
    "__version__; from pathlib import Path; "
    "assert Path(yt_dlp.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve()); "
    "print(__version__)"
)


def staged_version(target: Path, timeout: float = 60) -> str:
    """Import yt-dlp from ``target`` in a fresh, isolated interpreter and return its version.

    Raises ``RuntimeError`` when it doesn't import (a broken install is never switched to)."""
    result = subprocess.run(  # noqa: S603 - our own interpreter, fixed code
        [sys.executable, "-I", "-c", _VERSION_CODE, str(target)],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()[-3:]
        raise RuntimeError("the installed yt-dlp doesn't import: " + " | ".join(tail))
    return result.stdout.strip()
