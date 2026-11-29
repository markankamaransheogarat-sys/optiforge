"""FastAPI application factory for OptiForge Cloud IBP & Neural-Heuristic Platform."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.jobs import OptimizationJobManager
from app.api.realtime import WorkspaceEventBus
from app.api.routes import router, ws_router
from app.config import Settings, get_settings
from app.domain.errors import OptiForgeError
from app.engine.neural import NeuroSchedulePolicy
from app.storage.object_store import ObjectStore
from app.storage.pg_adapter import PostgresClusterAdapter
from app.storage.repository import OptiForgeRepository

access_logger = logging.getLogger("optiforge.access")


class _SlidingWindowRateLimiter:
    """Thread/async-safe per-IP sliding-window RPM rate limiter."""

    def __init__(self, api_rpm: int, login_rpm: int) -> None:
        self.api_rpm = max(0, api_rpm)
        self.login_rpm = max(0, login_rpm)
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int, now: float | None = None) -> tuple[bool, int]:
        if limit <= 0:
            return True, 0
        ts = now if now is not None else time.monotonic()
        cutoff = ts - 60.0
        q = self._buckets.setdefault(key, deque())
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            retry_after = max(1, int(60.0 - (ts - q[0])) + 1)
            return False, retry_after
        q.append(ts)
        # Bound memory on high cardinality scans
        if len(self._buckets) > 10000:
            stale_keys = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
            for k in stale_keys[:5000]:
                self._buckets.pop(k, None)
        return True, 0


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the OptiForge FastAPI application."""
    cfg = settings or get_settings()
    cfg.validate_production_safety()
    cfg.ensure_dirs()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repo = OptiForgeRepository(cfg.db_path)
        object_store = ObjectStore(cfg)
        object_store.restore_file_if_missing(cfg.neural_weights_path, "models/neuro_policy.npz")

        pg_adapter: PostgresClusterAdapter | None = None
        if cfg.database_url.startswith("postgres"):
            pg_adapter = PostgresClusterAdapter(cfg.database_url)
            try:
                app.state.pg_status = await pg_adapter.connect()
                await pg_adapter.hydrate_local_if_empty(repo)
            except Exception as exc:
                app.state.pg_status = {"connected": False, "error": str(exc)}
        else:
            app.state.pg_status = {"connected": False, "mode": "sqlite_wal"}

        policy = NeuroSchedulePolicy.load_or_create(cfg.neural_weights_path)
        job_manager = OptimizationJobManager(repo, policy, redis_url=cfg.redis_url)
        event_bus = WorkspaceEventBus(redis_url=cfg.redis_url)
        if cfg.redis_url:
            await job_manager.connect_redis()
            await event_bus.start_redis()

        app.state.settings = cfg
        app.state.repo = repo
        app.state.pg_adapter = pg_adapter
        app.state.object_store = object_store
        app.state.policy = policy
        app.state.job_manager = job_manager
        app.state.event_bus = event_bus
        app.state.http_requests_total = 0
        app.state.http_status_counts = {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0}
        app.state.rate_limited_total = 0
        app.state.scheduler_runs_total = 0
        app.state.scheduler_last_run_at = None

        from app.integrations.pipelines import run_scheduler_loop

        sched_task = asyncio.create_task(run_scheduler_loop(app.state))
        try:
            yield
        finally:
            sched_task.cancel()
            with suppress(asyncio.CancelledError):
                await sched_task
            await event_bus.stop_redis()
            await job_manager.close_redis()
            if pg_adapter is not None:
                await pg_adapter.close()

    app = FastAPI(
        title="OptiForge Cloud IBP & Neural-Heuristic Engine",
        version=cfg.version,
        description=(
            "High-performance production & supply chain optimizer combining "
            "Adaptive Large Neighborhood Search (ALNS), HiGHS MILP/LP, "
            "N-D Financial Hypercubes, and a NeuroSchedule MLP policy."
        ),
        lifespan=lifespan,
    )

    if cfg.cors_origins:
        allow_creds = "*" not in cfg.cors_origins
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.cors_origins),
            allow_credentials=allow_creds,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-Id"],
        )

    rate_limiter = _SlidingWindowRateLimiter(cfg.rate_limit_rpm, cfg.login_rate_limit_rpm)

    @app.middleware("http")
    async def _observability_and_ratelimit_mw(request: Request, call_next: object):
        t0 = time.monotonic()
        req_id = request.headers.get("x-request-id") or f"req-{uuid.uuid4().hex[:12]}"
        app.state.http_requests_total = getattr(app.state, "http_requests_total", 0) + 1
        path = request.url.path

        if path.startswith("/api/"):
            client_ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
                request.client.host if request.client else "unknown"
            )
            is_auth_ep = path in ("/api/auth/login", "/api/auth/register-initial")
            limit = rate_limiter.login_rpm if is_auth_ep else rate_limiter.api_rpm
            bucket_key = f"{'auth' if is_auth_ep else 'api'}:{client_ip}"
            allowed, retry_after = rate_limiter.check(bucket_key, limit)
            if not allowed:
                app.state.rate_limited_total = getattr(app.state, "rate_limited_total", 0) + 1
                counts = getattr(app.state, "http_status_counts", None)
                if isinstance(counts, dict):
                    counts["4xx"] = counts.get("4xx", 0) + 1
                return JSONResponse(
                    status_code=429,
                    content={
                        "error": "rate_limit_exceeded",
                        "message": "Превышен лимит частоты запросов. Повторите позже.",
                        "retry_after_sec": retry_after,
                    },
                    headers={"Retry-After": str(retry_after), "X-Request-Id": req_id},
                )

        response = await call_next(request)  # type: ignore[operator]
        response.headers["X-Request-Id"] = req_id

        status_bucket = f"{response.status_code // 100}xx"
        counts = getattr(app.state, "http_status_counts", None)
        if isinstance(counts, dict) and status_bucket in counts:
            counts[status_bucket] += 1

        duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if path.startswith("/api/") or response.status_code >= 400:
            access_logger.info(
                json.dumps(
                    {
                        "ts": datetime.now(UTC).isoformat(),
                        "request_id": req_id,
                        "method": request.method,
                        "path": path,
                        "status": response.status_code,
                        "duration_ms": duration_ms,
                        "workspace_id": request.headers.get("x-workspace-id", "default"),
                    },
                    ensure_ascii=False,
                )
            )
        return response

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
