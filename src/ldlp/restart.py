"""Ending the server so that Docker's restart policy starts it again (Phase 5, ADR-0010).

After a yt-dlp update or reset the app asks uvicorn to shut down gracefully (``should_exit``, set
by the handler ``python -m ldlp serve`` registers) and ``serve`` then exits with
:data:`EXIT_RESTART`. ``restart: unless-stopped`` brings the container's process back with the
new yt-dlp; the forkserver is a child of the server, so it restarts too.

Not a signal: after a signal-triggered shutdown uvicorn raises the signal again, so the process
would die by SIGTERM (exit 143) instead of exiting with 3. Without a handler (``--reload``, tests)
a signal is the fallback.
"""

import os
import signal
from collections.abc import Callable

EXIT_RESTART = 3

_requested = False
_handler: Callable[[], None] | None = None


def set_handler(handler: Callable[[], None] | None) -> None:
    """Register how to stop the running server (``serve`` sets ``server.should_exit``)."""
    global _handler
    _handler = handler


def exit_code() -> int:
    return EXIT_RESTART if _requested else 0


def requested() -> bool:
    return _requested


def request(*, stop: bool = True) -> None:
    """Ask the server to shut down and exit with :data:`EXIT_RESTART`."""
    global _requested
    _requested = True
    if not stop:
        return
    if _handler is not None:
        _handler()
    else:
        # uvicorn handles SIGTERM (POSIX) and SIGINT (Windows) with a graceful shutdown.
        signal.raise_signal(signal.SIGINT if os.name == "nt" else signal.SIGTERM)


def reset_for_tests() -> None:
    global _requested, _handler
    _requested = False
    _handler = None
