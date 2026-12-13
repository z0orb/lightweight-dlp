import copy
import ctypes
import json
import os
from functools import cache
from pathlib import Path

from starlette.testclient import TestClient

FIXTURES = Path(__file__).parent / "fixtures"
LOCAL_ORIGIN = "http://127.0.0.1:8000"
YOUTUBE_FIXTURES = ["youtube_music", "youtube_multilang", "youtube_short"]


@cache
def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.info.json").read_text(encoding="utf-8"))


def load_fixture(name: str) -> dict:
    """A fresh copy of a recorded info dict (see scripts/record_fixture.py)."""
    return copy.deepcopy(_load(name))


def local_client(app, **kwargs) -> TestClient:
    """A test client that talks to the app the way its own page does: an allowed ``Host`` and a
    matching ``Origin`` (``web/security.py``)."""
    return TestClient(app, base_url=LOCAL_ORIGIN, headers={"Origin": LOCAL_ORIGIN}, **kwargs)


def pid_alive(pid: int) -> bool:
    """Whether a process is still running (works on Windows and Linux, no signals sent)."""
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError, IndexError:
        return False
    return state != "Z"  # a zombie has exited
