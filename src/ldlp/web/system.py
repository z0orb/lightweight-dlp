"""System endpoints for the Settings dialog (``02-api.md`` → System, Phase 5)."""

import logging

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from ldlp.system import SystemService
from ldlp.web.api import error_response, json_body
from ldlp.ytdlp.cookies import MAX_SIZE as MAX_COOKIES
from ldlp.ytdlp.errors import LdlpError

log = logging.getLogger("ldlp.api")


def _system(request: Request) -> SystemService:
    return request.app.state.system


async def info(request: Request) -> JSONResponse:
    """``GET /api/system`` — versions, update status, cookies and proxy state."""
    return JSONResponse(await _system(request).info())


async def get_settings(request: Request) -> JSONResponse:
    return JSONResponse(_system(request).settings_json())


async def put_settings(request: Request) -> JSONResponse:
    """``PUT /api/system/settings`` — ``{"proxy": "socks5://…" | null, "channel": "stable"}``."""
    try:
        body = await json_body(request)
        return JSONResponse(await _system(request).update_settings(body))
    except LdlpError as exc:
        return error_response(exc)


async def put_cookies(request: Request) -> Response:
    """``PUT /api/system/cookies`` — the cookies.txt file as the raw body (≤ 1 MB)."""
    try:
        raw = await _limited_body(request, MAX_COOKIES)
        return JSONResponse(await _system(request).store_cookies(raw))
    except LdlpError as exc:
        return error_response(exc)


async def delete_cookies(request: Request) -> Response:
    await _system(request).delete_cookies()
    return Response(status_code=204)


async def start_update(request: Request) -> JSONResponse:
    """``POST /api/system/ytdlp/update`` — ``{"channel": "stable" | "nightly"}``."""
    try:
        body = await json_body(request)
        return JSONResponse(_system(request).start_update(body.get("channel")), status_code=202)
    except LdlpError as exc:
        return error_response(exc)


async def update_log(request: Request) -> JSONResponse:
    """``GET /api/system/ytdlp/update?after=N`` — the updater's state and its log lines after N."""
    after = request.query_params.get("after", "0")
    return JSONResponse(_system(request).update_log(int(after) if after.isdigit() else 0))


async def reset(request: Request) -> JSONResponse:
    """``POST /api/system/ytdlp/reset`` — go back to the yt-dlp in the image."""
    try:
        await json_body(request)
        return JSONResponse(_system(request).start_reset(), status_code=202)
    except LdlpError as exc:
        return error_response(exc)


async def proxy_test(request: Request) -> JSONResponse:
    """``POST /api/system/proxy-test`` — ``{"proxy": "…"}`` (omitted: the saved proxy)."""
    try:
        body = await json_body(request)
        return JSONResponse(await _system(request).test_proxy(body.get("proxy")))
    except LdlpError as exc:
        return error_response(exc)


async def _limited_body(request: Request, limit: int) -> bytes:
    length = request.headers.get("content-length")
    if length is not None and (not length.isdigit() or int(length) > limit):
        raise LdlpError("invalid_cookies", hint="The file is larger than 1 MB.")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise LdlpError("invalid_cookies", hint="The file is larger than 1 MB.")
        chunks.append(chunk)
    return b"".join(chunks)
