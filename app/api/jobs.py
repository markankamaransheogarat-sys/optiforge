"""Async background optimization orchestrator with SSE telemetry fan-out."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.domain.models import (
    BaselineComparison,
    ConvergencePoint,
    OptimizationRequest,
    OptimizationResult,
    ProblemDataset,
    SolverMethod,
)
from app.engine.alns import run_optimization
from app.engine.baselines import solve_baseline
from app.engine.compiled import CompiledProblem, compile_problem
from app.engine.evaluator import build_detailed_schedule, evaluate_solution
from app.engine.neural import NeuroSchedulePolicy
from app.engine.procurement import solve_optimal_procurement
from app.engine.validator import validate_schedule
from app.storage.repository import OptiForgeRepository


@dataclass
class ActiveJobState:
    """In-memory state and subscriber queues for a live optimization run."""

    run_id: str
    status: str = "running"
    events: list[dict[str, Any]] = field(default_factory=list)
    subscribers: list[asyncio.Queue[dict[str, Any]]] = field(default_factory=list)
    result: OptimizationResult | None = None
    error: str | None = None


def execute_optimization_sync(
    dataset: ProblemDataset,
    request: OptimizationRequest,
    policy: NeuroSchedulePolicy,
    *,
    run_id: str | None = None,
    on_progress: Any = None,
) -> OptimizationResult:
    """Compile problem, run baselines & ALNS/Neuro-ALNS, audit constraints, and build result."""
    t0 = time.monotonic()
    compiled: CompiledProblem = compile_problem(dataset)

    neural_prios, neural_risks = policy.predict_problem(compiled)
    neural_models = policy.predict_as_models(compiled)
    risk_map = {p.job_id: p.delay_risk for p in neural_models}

    baselines: list[BaselineComparison] = []
    edd_cost = 0.0
    baseline_methods = (
        [
            SolverMethod.EDD,
            SolverMethod.SPT,
            SolverMethod.WSPT,
            SolverMethod.ATCS,
            SolverMethod.MIN_SETUP,
        ]
        if request.compare_baselines
        else [SolverMethod.EDD]
    )

    for b_method in baseline_methods:
        bt0 = time.monotonic()
        b_seq = solve_baseline(compiled, b_method)
        b_eval = evaluate_solution(compiled, b_seq)
        b_time = round(time.monotonic() - bt0, 4)
        on_time = ((compiled.num_jobs - b_eval.late_jobs_count) / max(compiled.num_jobs, 1)) * 100.0
        if b_method == SolverMethod.EDD:
            edd_cost = b_eval.total_cost
        if request.compare_baselines:
            baselines.append(
                BaselineComparison(
                    method=b_method,
                    total_cost=round(b_eval.total_cost, 2),
                    tardiness_cost=round(b_eval.tardiness_cost, 2),
                    setup_cost=round(b_eval.setup_cost, 2),
                    makespan_min=round(b_eval.makespan_min, 2),
                    late_jobs_count=b_eval.late_jobs_count,
                    on_time_pct=round(on_time, 2),
                    runtime_sec=b_time,
                )
            )

    run_out = run_optimization(
        compiled,
        method=request.method,
        time_limit_sec=request.time_limit_sec,
        workers=request.workers,
        seed=request.seed,
        neural_priorities=neural_prios,
        neural_risks=neural_risks,
        progress_cb=on_progress,
    )

    kpis, machine_summaries, operations = build_detailed_schedule(
        compiled, run_out.best_sequences, risk_by_job=risk_map
    )
    procurement_plan, proc_cost = solve_optimal_procurement(dataset, operations)
    if procurement_plan:
        # Closed-loop re-evaluation: eliminate covered material shortages & include holding/procurement costs
        kpis, machine_summaries, operations = build_detailed_schedule(
            compiled,
            run_out.best_sequences,
            risk_by_job=risk_map,
            procurement_plan=procurement_plan,
            procurement_cost=proc_cost,
        )
    validation = validate_schedule(dataset, operations, procurement_plan=procurement_plan)
    total_runtime = round(time.monotonic() - t0, 3)

    improvement_pct = (
        round(((edd_cost - kpis.total_cost) / edd_cost) * 100.0, 2) if edd_cost > 0 else 0.0
    )

    return OptimizationResult(
        run_id=run_id or f"run-{uuid.uuid4().hex[:10]}",
        dataset_id=dataset.id or request.dataset_id,
        dataset_name=dataset.name,
        schedule_start_iso=dataset.schedule_start_iso,
        method=request.method,
        status="completed",
        runtime_sec=total_runtime,
        iterations=run_out.iterations,
        workers_used=run_out.workers_used,
        seed=request.seed,
        improvement_vs_edd_pct=improvement_pct,
        kpis=kpis,
        machine_summaries=machine_summaries,
        operations=operations,
        convergence=run_out.convergence,
        operator_stats=run_out.operator_stats,
        baselines=baselines,
        neural_predictions=neural_models,
        procurement_plan=procurement_plan,
        validation=validation,
        created_at=datetime.now(UTC).isoformat(),
    )


class OptimizationJobManager:
    """Manages async optimization runs, SSE event streaming & optional Redis shared state."""

    def __init__(
        self,
        repo: OptiForgeRepository,
        policy: NeuroSchedulePolicy,
        redis_url: str = "",
    ) -> None:
        self.repo = repo
        self.policy = policy
        self.jobs: dict[str, ActiveJobState] = {}
        self.universal_jobs: dict[str, dict[str, Any]] = {}
        self.redis_url = redis_url.strip()
        self._redis: Any = None
        self.redis_connected: bool = False

    async def connect_redis(self, redis_url: str | None = None) -> bool:
        """Attach optional Redis client for cross-worker job status telemetry."""
        target = (redis_url if redis_url is not None else self.redis_url).strip()
        if not target:
            return False
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(target, decode_responses=True, socket_connect_timeout=3.0)
            await client.ping()
            self._redis = client
            self.redis_connected = True
            return True
        except Exception:
            self._redis = None
            self.redis_connected = False
            return False

    async def close_redis(self) -> None:
        """Close optional Redis client on shutdown."""
        if self._redis is not None:
            from contextlib import suppress

            with suppress(Exception):
                await self._redis.aclose()
            self._redis = None
        self.redis_connected = False

    async def _mirror_job_to_redis(self, key: str, payload: dict[str, Any]) -> None:
        if not self.redis_connected or self._redis is None:
            return
        import json
        from contextlib import suppress

        with suppress(Exception):
            await self._redis.set(key, json.dumps(payload, ensure_ascii=False), ex=86400)

    def _publish(self, state: ActiveJobState, event: dict[str, Any]) -> None:
        state.events.append(event)
        for q in list(state.subscribers):
            q.put_nowait(event)

    async def start_async_run(
        self, request: OptimizationRequest, *, workspace_id: str | None = None
    ) -> str:
        """Launch optimization in worker thread and stream convergence events over SSE."""
        dataset = self.repo.get_dataset(request.dataset_id, workspace_id=workspace_id)
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        state = ActiveJobState(run_id=run_id)
        self.jobs[run_id] = state
        loop = asyncio.get_running_loop()
        await self._mirror_job_to_redis(
            f"optiforge:run:{run_id}",
            {"run_id": run_id, "workspace_id": workspace_id or "default", "status": "running"},
        )

        def _on_progress(pt: ConvergencePoint) -> None:
            loop.call_soon_threadsafe(
                self._publish,
                state,
                {"type": "progress", "data": pt.model_dump()},
            )

        async def _runner() -> None:
            try:
                result = await asyncio.to_thread(
                    execute_optimization_sync,
                    dataset,
                    request,
                    self.policy,
                    run_id=run_id,
                    on_progress=_on_progress,
                )
                self.repo.save_run(result, workspace_id=workspace_id)
                val_errors = [
                    {
                        "source_name": "ZeroTrustValidator",
                        "row_num": 0,
                        "column_name": iss.constraint,
                        "raw_value": iss.job_id or "",
                        "message": iss.message,
                    }
                    for iss in result.validation.issues
                ]
                self.repo.record_script_log(
                    script_code=f"OPT_{request.method.value.upper()}",
                    script_name=f"Оптимизация плана ({request.method.value.upper()})",
                    category="calc",
                    status="OK" if result.validation.is_valid else "ERROR",
                    duration_sec=result.runtime_sec,
                    rows_processed=len(result.operations),
                    dataset_id=dataset.id,
                    summary=f"Издержки: {result.kpis.total_cost:.1f}, OTIF: {result.kpis.on_time_pct:.1f}%",
                    errors=val_errors,
                )
                state.result = result
                state.status = "completed"
                await self._mirror_job_to_redis(
                    f"optiforge:run:{run_id}",
                    {
                        "run_id": run_id,
                        "workspace_id": workspace_id or "default",
                        "status": "completed",
                    },
                )
                self._publish(
                    state,
                    {"type": "completed", "data": result.model_dump()},
                )
            except Exception as exc:
                self.repo.record_script_log(
                    script_code=f"OPT_{request.method.value.upper()}",
                    script_name=f"Оптимизация плана ({request.method.value.upper()})",
                    category="calc",
                    status="ERROR",
                    duration_sec=0.0,
                    dataset_id=dataset.id,
                    summary=str(exc),
                    errors=[{"source_name": "Solver", "message": str(exc)}],
                )
                state.status = "failed"
                state.error = str(exc)
                await self._mirror_job_to_redis(
                    f"optiforge:run:{run_id}",
                    {
                        "run_id": run_id,
                        "workspace_id": workspace_id or "default",
                        "status": "failed",
                        "error": str(exc),
                    },
                )
                self._publish(
                    state,
                    {"type": "error", "data": {"message": str(exc)}},
                )

        asyncio.create_task(_runner())
        return run_id

    async def subscribe(self, run_id: str, *, workspace_id: str | None = None) -> Any:
        """Async generator yielding historical and live SSE events for a run_id."""
        state = self.jobs.get(run_id)
        if state is None:
            # Check persisted completed runs
            run = self.repo.get_run(run_id, workspace_id=workspace_id)
            yield {"type": "completed", "data": run.model_dump()}
            return

        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        state.subscribers.append(q)
        try:
            for ev in list(state.events):
                yield ev
                if ev["type"] in ("completed", "error"):
                    return
            while True:
                ev = await q.get()
                yield ev
                if ev["type"] in ("completed", "error"):
                    return
        finally:
            if q in state.subscribers:
                state.subscribers.remove(q)

    def submit_universal_job(
        self,
        *,
        kind: str,
        workspace_id: str,
        fn: Any,
    ) -> dict[str, Any]:
        """Queue a heavy Universal MILP / Hypercube computation on the background worker pool."""
        import json
        from datetime import UTC, datetime

        job_id = f"ujob-{uuid.uuid4().hex[:10]}"
        created = datetime.now(UTC).isoformat()
        rec: dict[str, Any] = {
            "job_id": job_id,
            "kind": kind,
            "workspace_id": workspace_id,
            "status": "QUEUED",
            "created_at": created,
            "finished_at": None,
            "result": None,
            "error": None,
        }
        self.universal_jobs[job_id] = rec
        self.repo.save_universal_job(
            job_id=job_id,
            workspace_id=workspace_id,
            kind=kind,
            status="QUEUED",
            created_at=created,
        )

        async def _worker() -> None:
            rec["status"] = "RUNNING"
            self.repo.save_universal_job(
                job_id=job_id,
                workspace_id=workspace_id,
                kind=kind,
                status="RUNNING",
                created_at=created,
            )
            try:
                out = await asyncio.to_thread(fn)
                res_dict = out.model_dump() if hasattr(out, "model_dump") else out
                rec["result"] = res_dict
                rec["status"] = "COMPLETED"
            except Exception as exc:
                rec["status"] = "FAILED"
                rec["error"] = str(exc)
            finally:
                fin = datetime.now(UTC).isoformat()
                rec["finished_at"] = fin
                self.repo.save_universal_job(
                    job_id=job_id,
                    workspace_id=workspace_id,
                    kind=kind,
                    status=rec["status"],
                    result_json=json.dumps(rec["result"], ensure_ascii=False)
                    if rec["result"] is not None
                    else None,
                    error=rec["error"],
                    created_at=created,
                    finished_at=fin,
                )

        asyncio.create_task(_worker())
        return {
            "job_id": job_id,
            "kind": kind,
            "workspace_id": workspace_id,
            "status": rec["status"],
            "created_at": rec["created_at"],
        }

    def get_universal_job(
        self, job_id: str, *, workspace_id: str | None = None
    ) -> dict[str, Any] | None:
        """Retrieve status & payload for a queued Universal / Hypercube worker job."""
        mem = self.universal_jobs.get(job_id)
        if mem is not None:
            if workspace_id is not None and mem.get("workspace_id") != workspace_id:
                return None
            return mem
        return self.repo.get_universal_job(job_id, workspace_id=workspace_id)
