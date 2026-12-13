"""Ending the server so that Docker's restart policy starts it again (Phase 5, ADR-0010).

After a yt-dlp update or reset the app stops itself the same way ``docker stop`` would (a signal
to its own process, so uvicorn shuts down gracefully) and ``python -m ldlp serve`` then exits with
:data:`EXIT_RESTART`. ``restart: unless-stopped`` brings the container's process back with the
new yt-dlp; the forkserver is a child of the server, so it restarts too.
"""

import os
import signal

EXIT_RESTART = 3

_requested = False


def exit_code() -> int:
    return EXIT_RESTART if _requested else 0


def requested() -> bool:
    return _requested


def request(*, send_signal: bool = True) -> None:
    """Ask the server to shut down and exit with :data:`EXIT_RESTART`."""
    global _requested
    _requested = True
    if send_signal:
        # uvicorn handles SIGTERM (POSIX) and SIGINT (Windows) with a graceful shutdown.
        signal.raise_signal(signal.SIGINT if os.name == "nt" else signal.SIGTERM)


def reset_for_tests() -> None:
    global _requested
    _requested = False
