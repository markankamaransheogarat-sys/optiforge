"""FastAPI application factory for OptiForge Cloud IBP & Neural-Heuristic Platform."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.jobs import OptimizationJobManager
from app.api.realtime import WorkspaceEventBus
from app.api.routes import router, ws_router
from app.config import Settings, get_settings
from app.domain.errors import OptiForgeError
from app.engine.neural import NeuroSchedulePolicy
from app.storage.repository import OptiForgeRepository


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the OptiForge FastAPI application."""
    cfg = settings or get_settings()
    cfg.ensure_dirs()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repo = OptiForgeRepository(cfg.db_path)
        if cfg.database_url.startswith("postgres"):
            try:
                from app.storage.pg_adapter import bootstrap_postgres_schema

                app.state.pg_status = await bootstrap_postgres_schema(cfg.database_url)
            except Exception as exc:
                app.state.pg_status = {"connected": False, "error": str(exc)}
        else:
            app.state.pg_status = {"connected": False, "mode": "sqlite_wal"}

        policy = NeuroSchedulePolicy.load_or_create(cfg.neural_weights_path)
        job_manager = OptimizationJobManager(repo, policy)

        app.state.settings = cfg
        app.state.repo = repo
        app.state.policy = policy
        app.state.job_manager = job_manager
        app.state.event_bus = WorkspaceEventBus()
        app.state.http_requests_total = 0

        from app.integrations.pipelines import run_scheduler_loop

        sched_task = asyncio.create_task(run_scheduler_loop(app.state))
        try:
            yield
        finally:
            sched_task.cancel()
            with suppress(asyncio.CancelledError):
                await sched_task

    app = FastAPI(
        title="OptiForge Cloud IBP & Neural-Heuristic Engine",
        version=cfg.version,
        description=(
            "High-performance production & supply chain optimizer combining "
            "Adaptive Large Neighborhood Search (ALNS), Simulated Annealing, "
            "and a self-supervised NeuroSchedule MLP policy."
        ),
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def _prometheus_counter_mw(request: Request, call_next: object):
        app.state.http_requests_total = getattr(app.state, "http_requests_total", 0) + 1
        return await call_next(request)  # type: ignore[operator]

    @app.exception_handler(OptiForgeError)
    async def _optiforge_error_handler(_request: Request, exc: OptiForgeError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "message": exc.message, "details": exc.details},
        )

    app.include_router(router)
    app.include_router(ws_router)

    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    return app


app = create_app()
