"""Command line entry point: ``python -m ldlp <command>``.

Nothing here imports yt-dlp at module level: :func:`use_pylib` must run first, so that a yt-dlp
installed into ``<data>/pylib`` by the in-app updater (Phase 5) wins over the one in the image.
"""

import argparse
import copy
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from ldlp import __version__
from ldlp.config import Settings

SHUTDOWN_GRACE_S = 3


def pylib_dir(environ: Mapping[str, str] | None = None) -> Path:
    """``<LDLP_DATA_DIR>/pylib``, read straight from the environment (no full settings parse)."""
    env = os.environ if environ is None else environ
    data_dir = Path(env.get("LDLP_DATA_DIR") or Settings().data_dir)
    return (data_dir / "pylib").resolve()


def use_pylib(path: Path) -> bool:
    """Put ``path`` first on ``sys.path`` when it is a folder. Must run before yt-dlp is imported.

    The forkserver and spawned workers inherit ``sys.path`` from this process, so they load the
    same yt-dlp. Returns whether the folder was added.
    """
    if not path.is_dir():
        return False
    entry = str(path)
    if entry in sys.path:
        sys.path.remove(entry)
    sys.path.insert(0, entry)
    return True


def _serve(args: argparse.Namespace) -> int:
    import uvicorn  # imported lazily: other commands don't need the server

    settings = Settings.from_env()
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    log_config["loggers"]["ldlp"] = {
        "handlers": ["default"],
        "level": settings.log_level.upper(),
        "propagate": False,
    }
    uvicorn.run(
        "ldlp.app:create_app",
        factory=True,
        host=args.host or settings.host,
        port=args.port or settings.port,
        workers=1,  # job state lives in this process (ADR-0002)
        loop=args.loop,
        http=args.http,
        access_log=not args.no_access_log,
        log_level=settings.log_level,
        log_config=log_config,
        timeout_graceful_shutdown=SHUTDOWN_GRACE_S,  # open event streams would block it forever
        reload=args.reload,
        reload_dirs=[str(Path(__file__).parent)] if args.reload else None,
        reload_includes=["*.py", "*.html", "*.css", "*.js", "*.svg"] if args.reload else None,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ldlp", description="lightweight-dlp web GUI for yt-dlp")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run the web server")
    serve.add_argument("--host", help="bind address (default: LDLP_HOST or 127.0.0.1)")
    serve.add_argument("--port", type=int, help="port (default: LDLP_PORT or 8000)")
    serve.add_argument("--reload", action="store_true", help="restart on code changes (dev only)")
    serve.add_argument(
        "--loop", choices=["auto", "asyncio", "uvloop"], default="auto", help="event loop"
    )
    serve.add_argument(
        "--http", choices=["auto", "h11", "httptools"], default="auto", help="HTTP parser"
    )
    serve.add_argument("--no-access-log", action="store_true", help="don't log every request")
    serve.set_defaults(handler=_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    use_pylib(pylib_dir())
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
