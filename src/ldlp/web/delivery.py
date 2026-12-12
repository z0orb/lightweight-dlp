"""File delivery: stream a finished job's file and report when the last byte went out (ADR-0007).

Starlette's ``FileResponse`` can't say whether the whole file reached the client, and uvicorn
silently drops writes after a disconnect. This response listens for ``http.disconnect`` while it
streams and calls ``on_complete`` only if the client was still connected after the last chunk.
It serves the whole file only (``Accept-Ranges: none``) so a partial fetch can't look complete.
"""

import asyncio
import contextlib
import unicodedata
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from starlette.types import Receive, Scope, Send

CHUNK_SIZE = 256 * 1024

MEDIA_TYPES = {
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "opus": "audio/ogg",  # RFC 7845: Opus in Ogg
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "flac": "audio/flac",
    "wav": "audio/wav",
    "mka": "audio/x-matroska",
    "aac": "audio/aac",
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "mkv": "video/x-matroska",
    "webm": "video/webm",
    "mov": "video/quicktime",
}


def media_type(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return MEDIA_TYPES.get(ext, "application/octet-stream")


def content_disposition(filename: str) -> str:
    """``attachment`` with an ASCII fallback and the UTF-8 name (RFC 6266 / RFC 5987)."""
    folded = unicodedata.normalize("NFKD", filename).encode("ascii", "ignore").decode("ascii")
    fallback = "".join(
        "_" if ch in '"\\%' or ord(ch) < 0x20 or ord(ch) == 0x7F else ch for ch in folded
    ).strip()
    if not fallback or fallback.startswith("."):
        fallback = "download" + (Path(filename).suffix if fallback.startswith(".") else "")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


class FileDelivery:
    """ASGI response that streams ``path`` and calls ``on_complete`` after the last byte."""

    def __init__(
        self,
        path: Path,
        filename: str,
        on_complete: Callable[[], None],
        chunk_size: int = CHUNK_SIZE,
    ) -> None:
        self.path = path
        self.filename = filename
        self.on_complete = on_complete
        self.chunk_size = chunk_size

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        file = await asyncio.to_thread(self.path.open, "rb")
        try:
            size = await asyncio.to_thread(lambda: self.path.stat().st_size)
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", media_type(self.filename).encode()),
                        (b"content-length", str(size).encode()),
                        (b"content-disposition", content_disposition(self.filename).encode()),
                        (b"cache-control", b"no-store"),
                        (b"accept-ranges", b"none"),
                        (b"x-content-type-options", b"nosniff"),
                    ],
                }
            )
            if scope.get("method") == "HEAD":
                await send({"type": "http.response.body", "body": b""})
                return
            if await self._stream(file, receive, send):
                self.on_complete()
        finally:
            await asyncio.to_thread(file.close)

    async def _stream(self, file, receive: Receive, send: Send) -> bool:
        """Send the whole file; ``True`` if the client was connected until the last chunk."""
        disconnected = asyncio.Event()

        async def listen() -> None:
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    disconnected.set()
                    return

        listener = asyncio.create_task(listen())
        try:
            while chunk := await asyncio.to_thread(file.read, self.chunk_size):
                if disconnected.is_set():
                    return False
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            # Checked before the closing message: once the response is complete the server
            # reports a "disconnect" to every receive() call.
            complete = not disconnected.is_set()
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return complete
        finally:
            listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listener
