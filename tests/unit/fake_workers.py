"""Worker targets for job-manager tests. They run in real child processes, so they live in a
module of their own (importable by a spawned child) and stay light: no yt-dlp import."""

import os
import subprocess
import sys
import time
from pathlib import Path


def succeed(spec, conn) -> None:
    conn.send({"t": "stage", "stage": "downloading", "label": "Downloading from YouTube"})
    for pct in (10.0, 55.5, 100.0):
        conn.send({"t": "progress", "pct": pct, "bytes": int(pct * 10), "total": 1000})
    conn.send({"t": "log", "level": "info", "msg": "[download] 100% of 1000B", "ts": 1.0})
    conn.send({"t": "stage", "stage": "processing", "label": "Converting to MP3"})
    path = Path(spec.job_dir) / "Song title.mp3"
    path.write_bytes(b"ID3" + b"\0" * 997)
    conn.send({"t": "done", "path": str(path), "size": path.stat().st_size})
    conn.close()


def crash(spec, conn) -> None:
    conn.send({"t": "stage", "stage": "downloading", "label": "Downloading from YouTube"})
    os._exit(1)


def fail(spec, conn) -> None:
    conn.send({"t": "log", "level": "error", "msg": "Unable to download webpage", "ts": 1.0})
    conn.send({"t": "error", "code": "network", "detail": "timed out", "message": None})
    conn.close()


def outside_file(spec, conn) -> None:
    path = Path(spec.job_dir).parent / "elsewhere.mp3"
    path.write_bytes(b"x")
    conn.send({"t": "done", "path": str(path), "size": 1})
    conn.close()


def hang(spec, conn) -> None:
    """Starts a child process (like ffmpeg) and waits; reports the child's PID in a log line."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    conn.send({"t": "stage", "stage": "downloading", "label": "Downloading from YouTube"})
    conn.send({"t": "log", "level": "info", "msg": f"child {child.pid}", "ts": 1.0})
    time.sleep(120)


def record_spec(spec, conn) -> None:
    """Writes what it received, so a test can check the spec that crossed the process boundary."""
    from ldlp.ytdlp.params import JobOptions

    path = Path(spec.job_dir) / "spec.txt"
    options = JobOptions(**spec.options)  # the worker rebuilds them the same way
    path.write_text(f"{spec.option_id}|{options!r}|{spec.url}")
    conn.send({"t": "done", "path": str(path), "size": path.stat().st_size})
    conn.close()


def record_proxy(spec, conn) -> None:
    """Writes the proxy from the settings the worker was given (Phase 5)."""
    path = Path(spec.job_dir) / "proxy.txt"
    path.write_text(str(spec.settings.proxy))
    conn.send({"t": "done", "path": str(path), "size": path.stat().st_size})
    conn.close()
