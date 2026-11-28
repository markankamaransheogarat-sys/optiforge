"""Interactive Manual Gantt Rescheduler & Instant What-If KPI Re-Evaluator."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.domain.errors import DatasetValidationError
from app.domain.models import OptimizationResult, ProblemDataset, SolverMethod
from app.engine.baselines import solve_baseline
from app.engine.compiled import compile_problem
from app.engine.evaluator import build_detailed_schedule
from app.engine.neural import NeuroSchedulePolicy
from app.engine.procurement import solve_optimal_procurement
from app.engine.validator import validate_schedule


class ManualMove(BaseModel):
    """Single drag-and-drop / click move of a scheduled job onto a target machine & slot."""

    job_id: str = Field(..., min_length=1, max_length=64)
    target_machine_id: str = Field(..., min_length=1, max_length=64)
    target_position: int = Field(default=0, ge=0)


class ManualAdjustRequest(BaseModel):
    """Apply manual Gantt moves relative to a baseline OptimizationResult or EDD."""

    run_id: str | None = None
    moves: list[ManualMove] = Field(..., min_length=1, max_length=50)


class ManualAdjustResponse(BaseModel):
    """Updated schedule alongside KPI delta relative to the starting schedule."""

    result: OptimizationResult
    previous_total_cost: float
    cost_delta: float
    previous_makespan_min: float
    makespan_delta_min: float
    moved_jobs: list[str]


def _extract_sequences(
    dataset: ProblemDataset,
    base_result: OptimizationResult | None,
) -> tuple[list[list[int]], float, float]:
    compiled = compile_problem(dataset)
    mach_idx = {mid: i for i, mid in enumerate(compiled.machine_ids)}
    job_idx = {jid: i for i, jid in enumerate(compiled.job_ids)}

    if base_result is None or not base_result.operations:
        seqs = solve_baseline(compiled, SolverMethod.EDD)
        kpis, _, _ = build_detailed_schedule(compiled, seqs)
        return seqs, kpis.total_cost, kpis.makespan_min

    seqs: list[list[int]] = [[] for _ in range(compiled.num_machines)]
    seen: set[int] = set()
    ordered_ops = sorted(
        base_result.operations, key=lambda op: (op.machine_id, op.position, op.start_min)
    )
    for op in ordered_ops:
        mi = mach_idx.get(op.machine_id)
        ji = job_idx.get(op.job_id)
        if mi is not None and ji is not None and ji not in seen:
            seqs[mi].append(ji)
            seen.add(ji)

    for ji in range(compiled.num_jobs):
        if ji not in seen:
            seqs[compiled.job_allowed_machines[ji][0]].append(ji)

    return seqs, float(base_result.kpis.total_cost), float(base_result.kpis.makespan_min)


def apply_manual_gantt_moves(
    dataset: ProblemDataset,
    req: ManualAdjustRequest,
    *,
    base_result: OptimizationResult | None = None,
    policy: NeuroSchedulePolicy | None = None,
) -> ManualAdjustResponse:
    """Apply planner moves onto machine sequences and recompute KPIs & procurement."""
    t0 = time.monotonic()
    compiled = compile_problem(dataset)
    mach_idx = {mid: i for i, mid in enumerate(compiled.machine_ids)}
    job_idx = {jid: i for i, jid in enumerate(compiled.job_ids)}

    seqs, prev_cost, prev_ms = _extract_sequences(dataset, base_result)
    moved_jobs: list[str] = []

    for mv in req.moves:
        ji = job_idx.get(mv.job_id)
        if ji is None:
            raise DatasetValidationError(f"Заказ '{mv.job_id}' не найден в модели")
        mi = mach_idx.get(mv.target_machine_id)
        if mi is None:
            raise DatasetValidationError(f"Линия '{mv.target_machine_id}' не найдена в модели")
        if not compiled.job_allowed_mask[ji][mi]:
            allowed = [compiled.machine_ids[m] for m in compiled.job_allowed_machines[ji]]
            raise DatasetValidationError(
                f"Заказ '{mv.job_id}' технологически запрещён на линии '{mv.target_machine_id}' "
                f"(допустимы: {', '.join(allowed)})"
            )

        for lane in seqs:
            if ji in lane:
                lane.remove(ji)
                break
        pos = min(mv.target_position, len(seqs[mi]))
        seqs[mi].insert(pos, ji)
        moved_jobs.append(mv.job_id)

    risk_map: dict[str, float] = {}
    neural_models = []
    if policy is not None:
        neural_models = policy.predict_as_models(compiled)
        risk_map = {p.job_id: p.delay_risk for p in neural_models}

    kpis, machine_summaries, operations = build_detailed_schedule(
        compiled, seqs, risk_by_job=risk_map
    )
    procurement_plan, proc_cost = solve_optimal_procurement(dataset, operations)
    if procurement_plan:
        kpis, machine_summaries, operations = build_detailed_schedule(
            compiled,
            seqs,
            risk_by_job=risk_map,
            procurement_plan=procurement_plan,
            procurement_cost=proc_cost,
        )
    validation = validate_schedule(dataset, operations, procurement_plan=procurement_plan)

    edd_seqs = solve_baseline(compiled, SolverMethod.EDD)
    edd_kpis, _, _ = build_detailed_schedule(compiled, edd_seqs)
    edd_cost = edd_kpis.total_cost
    imp_pct = round(((edd_cost - kpis.total_cost) / edd_cost) * 100.0, 2) if edd_cost > 0 else 0.0

    new_res = OptimizationResult(
        run_id=f"run-manual-{uuid.uuid4().hex[:8]}",
        dataset_id=dataset.id or "",
        dataset_name=dataset.name,
        schedule_start_iso=dataset.schedule_start_iso,
        method=base_result.method if base_result else SolverMethod.NEURO_ALNS,
        status="completed",
        runtime_sec=round(time.monotonic() - t0, 4),
        iterations=1,
        workers_used=1,
        seed=base_result.seed if base_result else 42,
        improvement_vs_edd_pct=imp_pct,
        kpis=kpis,
        machine_summaries=machine_summaries,
        operations=operations,
        convergence=base_result.convergence if base_result else [],
        operator_stats=base_result.operator_stats if base_result else [],
        baselines=base_result.baselines if base_result else [],
        neural_predictions=neural_models,
        procurement_plan=procurement_plan,
        validation=validation,
        created_at=datetime.now(UTC).isoformat(),
    )

    return ManualAdjustResponse(
        result=new_res,
        previous_total_cost=round(prev_cost, 2),
        cost_delta=round(float(kpis.total_cost) - prev_cost, 2),
        previous_makespan_min=round(prev_ms, 2),
        makespan_delta_min=round(float(kpis.makespan_min) - prev_ms, 2),
        moved_jobs=moved_jobs,
    )
