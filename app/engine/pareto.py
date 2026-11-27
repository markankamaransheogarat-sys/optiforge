"""Multi-Objective APS Pareto Frontier Analyzer (Total Cost vs On-Time SLA %)."""

from __future__ import annotations

from pydantic import BaseModel

from app.api.jobs import execute_optimization_sync
from app.domain.models import OptimizationRequest, ProblemDataset, SolverMethod
from app.engine.neural import NeuroSchedulePolicy


class ParetoPoint(BaseModel):
    """Single operating trade-off point between Total Cost and On-Time SLA %."""

    label: str
    tardiness_multiplier: float
    total_cost: float
    tardiness_cost: float
    setup_cost: float
    on_time_pct: float
    late_jobs_count: int
    makespan_hours: float
    is_pareto_optimal: bool = True


class ParetoFrontierResponse(BaseModel):
    """Collection of evaluated schedules forming Cost vs SLA trade-off curve."""

    dataset_id: str
    dataset_name: str
    points: list[ParetoPoint]


def compute_pareto_frontier(
    dataset: ProblemDataset,
    policy: NeuroSchedulePolicy,
    *,
    time_budget_per_point_sec: float = 0.25,
) -> ParetoFrontierResponse:
    """Sweep tardiness penalty multipliers to uncover Cost vs OTIF Pareto trade-offs."""
    specs = [
        ("Мин. переналадки (Эконом)", 0.05),
        ("Сниженный SLA (0.25x)", 0.25),
        ("Базовый баланс (1.0x)", 1.0),
        ("Приоритет OTIF (3.0x)", 3.0),
        ("Макс. SLA любой ценой (8.0x)", 8.0),
    ]
    raw_points: list[ParetoPoint] = []
    base_tard = max(dataset.weights.tardiness_multiplier, 0.25)

    for label, mult in specs:
        eff_mult = round(base_tard * mult, 3)
        w = dataset.weights.model_copy(update={"tardiness_multiplier": eff_mult})
        mod_ds = dataset.model_copy(update={"weights": w})
        res = execute_optimization_sync(
            mod_ds,
            OptimizationRequest(
                dataset_id=dataset.id or "pareto",
                method=SolverMethod.ALNS,
                time_limit_sec=time_budget_per_point_sec,
                workers=1,
                compare_baselines=False,
            ),
            policy,
        )
        # Normalize tardiness cost back to base contract weight (1.0x) for apples-to-apples trade-off
        scale_ratio = eff_mult / max(dataset.weights.tardiness_multiplier, 1e-6)
        base_tard_cost = res.kpis.tardiness_cost / max(scale_ratio, 1e-6)
        base_total_cost = res.kpis.total_cost - res.kpis.tardiness_cost + base_tard_cost
        raw_points.append(
            ParetoPoint(
                label=label,
                tardiness_multiplier=mult,
                total_cost=round(base_total_cost, 2),
                tardiness_cost=round(base_tard_cost, 2),
                setup_cost=round(res.kpis.setup_cost, 2),
                on_time_pct=round(res.kpis.on_time_pct, 2),
                late_jobs_count=res.kpis.late_jobs_count,
                makespan_hours=round(res.kpis.makespan_min / 60.0, 2),
            )
        )

    # Mark strict Pareto non-dominance: minimize (setup+tardiness+...) vs maximize on_time_pct
    for i, pi in enumerate(raw_points):
        dominated = False
        for j, pj in enumerate(raw_points):
            if i == j:
                continue
            if (
                pj.total_cost <= pi.total_cost + 1e-6
                and pj.on_time_pct >= pi.on_time_pct - 1e-6
                and (pj.total_cost < pi.total_cost - 1e-6 or pj.on_time_pct > pi.on_time_pct + 1e-6)
            ):
                dominated = True
                break
        pi.is_pareto_optimal = not dominated

    return ParetoFrontierResponse(
        dataset_id=dataset.id or "",
        dataset_name=dataset.name,
        points=raw_points,
    )
