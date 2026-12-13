"""Command line entry point: ``python -m ldlp <command>``."""

import argparse
import copy
from pathlib import Path

from ldlp import __version__
from ldlp.config import Settings

SHUTDOWN_GRACE_S = 3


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
        log_level=settings.log_level,
        log_config=log_config,
        timeout_graceful_shutdown=SHUTDOWN_GRACE_S,  # open event streams would block it forever
        reload=args.reload,
        reload_dirs=[str(Path(__file__).parent)] if args.reload else None,
        reload_includes=["*.py", "*.html", "*.css", "*.js", "*.svg"] if args.reload else None,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ldlp", description="lightweight-dlp web GUI for yt-dlp")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run the web server")
    serve.add_argument("--host", help="bind address (default: LDLP_HOST or 127.0.0.1)")
    serve.add_argument("--port", type=int, help="port (default: LDLP_PORT or 8000)")
    serve.add_argument("--reload", action="store_true", help="restart on code changes (dev only)")
    serve.set_defaults(handler=_serve)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
