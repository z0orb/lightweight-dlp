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
from ldlp.system import SystemService
from ldlp.web import api, options, pages, system
from ldlp.web.security import LocalSafety
from ldlp.ytdlp.probe import ProbeService


async def healthz(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


def create_app(
    settings: Settings | None = None,
    probe: ProbeService | None = None,
    jobs: JobManager | None = None,
    system_service: SystemService | None = None,
) -> Starlette:
    settings = settings or Settings.from_env()
    probe_service = probe or ProbeService(settings)
    job_manager = jobs or JobManager(settings, probe_service)
    # Applies settings.json (proxy) on top of the environment to the probe service and jobs.
    system_service = system_service or SystemService(settings, probe_service, job_manager)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        await job_manager.start()
        try:
            yield
        finally:
            await system_service.close()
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
            Route("/api/jobs/{job_id}/items/{index:int}/file", api.item_file, methods=["GET"]),
            Route("/api/jobs/{job_id}/zip", api.job_zip, methods=["GET"]),
            Route("/api/options/catalog", options.get_catalog, methods=["GET"]),
            Route("/api/options/validate", options.validate, methods=["POST"]),
            Route("/api/system", system.info, methods=["GET"]),
            Route("/api/system/settings", system.get_settings, methods=["GET"]),
            Route("/api/system/settings", system.put_settings, methods=["PUT"]),
            Route("/api/system/cookies", system.put_cookies, methods=["PUT"]),
            Route("/api/system/cookies", system.delete_cookies, methods=["DELETE"]),
            Route("/api/system/ytdlp/update", system.start_update, methods=["POST"]),
            Route("/api/system/ytdlp/update", system.update_log, methods=["GET"]),
            Route("/api/system/ytdlp/reset", system.reset, methods=["POST"]),
            Route("/api/system/proxy-test", system.proxy_test, methods=["POST"]),
        ],
        middleware=[Middleware(LocalSafety, allowed_hosts=settings.allowed_hosts)],
        lifespan=lifespan,
    )
    app.state.settings = settings  # from the environment; system.settings adds settings.json
    app.state.system = system_service
    app.state.pages = pages.build()
    app.state.probe = probe_service
    app.state.jobs = job_manager
    return app
