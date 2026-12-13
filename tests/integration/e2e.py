"""Helpers for the end-to-end job tests: a real server in a thread and an SSE reader."""

import json
import os
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx2
import uvicorn

from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.jobs.manager import JobManager
from ldlp.ytdlp.probe import ProbeService


class App:
    def __init__(self, base_url: str, manager: JobManager, extractions: list[str]) -> None:
        self.base_url = base_url
        self.manager = manager
        self.extractions = extractions
        self.client = httpx2.Client(base_url=base_url, headers={"Origin": base_url}, timeout=30)


@contextmanager
def running_app(tmp_path: Path) -> Iterator[App]:
    """The real app on a free port (uvicorn in a thread), with real worker processes."""
    settings = Settings(data_dir=tmp_path / "data", min_free_disk=0)
    probe = ProbeService(settings)
    extractions: list[str] = []
    real_extract = probe._extract

    def counting_extract(url: str):
        extractions.append(url)
        return real_extract(url)

    probe._extract = counting_extract
    manager = JobManager(settings, probe)
    manager.janitor.interval_s = 0.2
    manager.janitor.delivered_grace_s = 0.5
    config = uvicorn.Config(
        create_app(settings, probe, manager), host="127.0.0.1", port=0, log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert time.monotonic() < deadline, "server didn't start"
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    app = App(f"http://127.0.0.1:{port}", manager, extractions)
    yield app
    app.client.close()
    server.should_exit = True
    thread.join(30)


def sse_events(response) -> Iterator[dict]:
    """Parse a ``text/event-stream`` response into ``{"id", "event", "data"}`` dicts."""
    event: dict = {}
    for line in response.iter_lines():
        if not line:
            if event:
                event["data"] = json.loads(event.get("data", "null"))
                yield event
                event = {}
        elif not line.startswith(":"):
            field, _, value = line.partition(":")
            event[field] = value.removeprefix(" ")


def wait_for(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def child_processes(pid: int) -> list[tuple[int, str]]:
    """(pid, name) of the direct children of ``pid``."""
    if os.name == "nt":
        script = (
            f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}' | "
            'ForEach-Object { "$($_.ProcessId) $($_.Name)" }'
        )
        out = subprocess.run(  # noqa: S603
            ["powershell", "-NoProfile", "-Command", script],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout
        children = []
        for line in out.splitlines():
            child, _, name = line.strip().partition(" ")
            if child.isdigit():
                children.append((int(child), name))
        return children
    children = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            text = stat.read_text()
        except OSError:
            continue
        name = text[text.index("(") + 1 : text.rindex(")")]
        ppid = int(text.rsplit(")", 1)[1].split()[1])
        if ppid == pid:
            children.append((int(stat.parent.name), name))
    return children
