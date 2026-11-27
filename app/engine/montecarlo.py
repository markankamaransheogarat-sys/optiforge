"""Stochastic Monte Carlo resilience & P50/P95 SLA simulator for production schedules."""

from __future__ import annotations

import numpy as np

from app.domain.models import (
    MonteCarloReport,
    OptimizationResult,
    ProblemDataset,
    ProcurementOrder,
)
from app.engine.compiled import compile_problem
from app.engine.evaluator import evaluate_solution


def run_monte_carlo_stress_test(
    dataset: ProblemDataset,
    result: OptimizationResult,
    *,
    simulations: int = 120,
    duration_cv: float = 0.15,
    seed: int = 42,
) -> MonteCarloReport:
    """Perturb processing times & delivery arrival times to measure schedule P50/P95 resilience."""
    rng = np.random.default_rng(seed)
    job_id_to_idx = {j.id: idx for idx, j in enumerate(dataset.jobs)}
    mach_id_to_idx = {m.id: idx for idx, m in enumerate(dataset.machines)}

    sequences: list[list[int]] = [[] for _ in dataset.machines]
    sorted_ops = sorted(result.operations, key=lambda o: (o.machine_id, o.position, o.start_min))
    for op in sorted_ops:
        m_i = mach_id_to_idx.get(op.machine_id)
        j_i = job_id_to_idx.get(op.job_id)
        if m_i is not None and j_i is not None:
            sequences[m_i].append(j_i)

    base_compiled = compile_problem(dataset)
    n_jobs = base_compiled.num_jobs
    n_mach = base_compiled.num_machines

    total_costs: list[float] = []
    on_times: list[float] = []
    late_counts: list[int] = []
    spoilage_hits = 0
    stockout_hits = 0
    proc_cost = float(result.kpis.procurement_cost)

    for _ in range(simulations):
        # Log-normal multiplicative jitter around mean 1.0
        factors = rng.normal(loc=1.0, scale=duration_cv, size=n_jobs).clip(0.65, 1.85)
        pert_proc = tuple(
            tuple(
                round(base_compiled.job_proc_time[j][m] * float(factors[j]), 3)
                if base_compiled.job_proc_time[j][m] >= 0.0
                else -1.0
                for m in range(n_mach)
            )
            for j in range(n_jobs)
        )

        # Jitter scheduled replenishments & procurement deliveries (occasional transport delay)
        pert_rep_min = tuple(
            (rt + float(rng.uniform(0.0, 35.0)) if (rt >= 0.0 and rng.random() < 0.25) else rt)
            for rt in base_compiled.mat_replenish_min
        )
        pert_plan: list[ProcurementOrder] = []
        for po in result.procurement_plan:
            delay = float(rng.uniform(0.0, 35.0)) if rng.random() < 0.25 else 0.0
            pert_plan.append(po.model_copy(update={"delivery_min": po.delivery_min + delay}))

        # Shallow copy CompiledProblem with perturbed timings
        from dataclasses import replace

        pert_prob = replace(
            base_compiled,
            job_proc_time=pert_proc,
            mat_replenish_min=pert_rep_min,
        )
        ev = evaluate_solution(pert_prob, sequences, extra_replenishments=pert_plan or None)
        total_costs.append(ev.total_cost + proc_cost)
        late_counts.append(ev.late_jobs_count)
        on_times.append(((max(n_jobs, 1) - ev.late_jobs_count) / max(n_jobs, 1)) * 100.0)
        if ev.material_spoilage_units > 1e-3:
            spoilage_hits += 1
        if ev.material_shortage_units > 1e-3:
            stockout_hits += 1

    arr_cost = np.array(total_costs, dtype=np.float64)
    arr_ot = np.array(on_times, dtype=np.float64)
    arr_late = np.array(late_counts, dtype=np.float64)

    p50_cost = float(np.percentile(arr_cost, 50))
    p95_cost = float(np.percentile(arr_cost, 95))
    p50_ot = float(np.percentile(arr_ot, 50))
    p95_late = int(np.ceil(float(np.percentile(arr_late, 95))))
    spoil_pct = round((spoilage_hits / max(simulations, 1)) * 100.0, 1)
    stock_pct = round((stockout_hits / max(simulations, 1)) * 100.0, 1)

    # Resilience score (0..100): rewards tight P95 vs baseline cost, high P50 OTIF, low spoilage/stockout
    cost_inflation = max(
        0.0, (p95_cost - max(result.kpis.total_cost, 1.0)) / max(result.kpis.total_cost, 1.0)
    )
    score = max(
        0.0,
        min(
            100.0,
            p50_ot * 0.65
            + max(0.0, 35.0 - cost_inflation * 45.0)
            - stock_pct * 0.25
            - spoil_pct * 0.2,
        ),
    )

    notes = [
        f"При случайном разбросе длительности операций (±{int(duration_cv * 100)}%) медианные издержки P50 = {p50_cost:,.0f} ₽, хвостовой риск P95 = {p95_cost:,.0f} ₽.",
        f"Устойчивость сроков: в 50% сценариев OTIF >= {p50_ot:.1f}%, в худших 5% (P95) опозданий <= {p95_late} заказов.",
    ]
    if spoil_pct > 5.0:
        notes.append(
            f"Внимание: риск порчи скоропорта при сдвиге расписания составляет {spoil_pct:.1f}%."
        )
    if stock_pct > 5.0:
        notes.append(
            f"Риск задержки поставок/дефицита сырья возникает в {stock_pct:.1f}% симуляций — заложите страховой буфер."
        )

    return MonteCarloReport(
        dataset_id=dataset.id or result.dataset_id,
        run_id=result.run_id,
        simulations=simulations,
        duration_cv=duration_cv,
        p50_total_cost=round(p50_cost, 2),
        p95_total_cost=round(p95_cost, 2),
        p50_on_time_pct=round(p50_ot, 2),
        p95_late_jobs=p95_late,
        spoilage_probability_pct=spoil_pct,
        stockout_probability_pct=stock_pct,
        resilience_score=round(score, 1),
        risk_notes=notes,
    )
