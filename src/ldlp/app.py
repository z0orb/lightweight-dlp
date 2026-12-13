"""Starlette application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ldlp.config import Settings
from ldlp.jobs.manager import JobManager
from ldlp.web import api, pages
from ldlp.web.security import LocalSafety
from ldlp.ytdlp.probe import ProbeService


async def healthz(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


def create_app(
    settings: Settings | None = None,
    probe: ProbeService | None = None,
    jobs: JobManager | None = None,
) -> Starlette:
    settings = settings or Settings.from_env()
    probe_service = probe or ProbeService(settings)
    job_manager = jobs or JobManager(settings, probe_service)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        await job_manager.start()
        try:
            yield
        finally:
            await job_manager.stop()
            probe_service.close()

    app = Starlette(
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/", pages.index, methods=["GET"]),
            Route("/assets/{version}/{path:path}", pages.asset, methods=["GET"]),
            Route("/api/probe", api.probe, methods=["POST"]),
            Route("/api/jobs", api.create_job, methods=["POST"]),
            Route("/api/jobs/{job_id}", api.get_job, methods=["GET"]),
            Route("/api/jobs/{job_id}", api.delete_job, methods=["DELETE"]),
            Route("/api/jobs/{job_id}/events", api.job_events, methods=["GET"]),
            Route("/api/jobs/{job_id}/file", api.job_file, methods=["GET"]),
        ],
        middleware=[Middleware(LocalSafety, allowed_hosts=settings.allowed_hosts)],
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.pages = pages.build()
    app.state.probe = probe_service
    app.state.jobs = job_manager
    return app
