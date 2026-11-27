"""OLAP MultiCube projections: Material Balance, Version Delta, and Dynamic Flow Topology."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.domain.models import OptimizationResult, ProblemDataset
from app.olap.dimensions import extract_dimensions


def build_material_balance_timeline(
    dataset: ProblemDataset,
    run: OptimizationResult | None,
) -> list[dict[str, Any]]:
    """Build chronological raw-material balance ledger across scheduled start times."""
    if not dataset.materials:
        return []

    mat_map = {m.id: m for m in dataset.materials}
    events: list[tuple[float, str, float, str, str]] = []

    for mat in dataset.materials:
        events.append((0.0, mat.id, 0.0, "Начальный остаток", "INIT"))
        if mat.replenishment_min is not None and mat.replenishment_qty > 0:
            events.append(
                (
                    mat.replenishment_min,
                    mat.id,
                    mat.replenishment_qty,
                    f"Поставка ({mat.name})",
                    "REPLENISH",
                )
            )

    if run is not None:
        for po in run.procurement_plan:
            if po.material_id in mat_map and po.quantity > 0:
                events.append(
                    (
                        po.delivery_min,
                        po.material_id,
                        po.quantity,
                        f"Закупка: {po.supplier_name}",
                        "PROCURE",
                    )
                )
        for op in run.operations:
            if op.material_id and op.material_qty > 0 and op.material_id in mat_map:
                events.append(
                    (
                        op.start_min,
                        op.material_id,
                        -op.material_qty,
                        f"{op.job_id} ({op.machine_id})",
                        "CONSUME",
                    )
                )

    events.sort(key=lambda e: (e[0], -e[2]))
    stocks = {m.id: m.initial_stock for m in dataset.materials}
    ledger: list[dict[str, Any]] = []

    for t_min, mat_id, delta, source, kind in events:
        stocks[mat_id] += delta
        shortage = 0.0
        if stocks[mat_id] < -1e-6:
            shortage = round(-stocks[mat_id], 3)
            stocks[mat_id] = 0.0
        ledger.append(
            {
                "time_min": round(t_min, 2),
                "material_id": mat_id,
                "material_name": mat_map[mat_id].name,
                "event_type": kind,
                "source": source,
                "delta": round(delta, 3),
                "balance_after": round(stocks[mat_id], 3),
                "shortage": shortage,
            }
        )
    return ledger


def build_version_delta_cube(
    run_a: OptimizationResult,
    run_b: OptimizationResult,
) -> dict[str, Any]:
    """Compare Version A (e.g. Optimized) against Version B (e.g. Baseline) across KPIs & Jobs."""
    ka, kb = run_a.kpis, run_b.kpis

    def _row(label: str, va: float, vb: float, unit: str = "") -> dict[str, Any]:
        delta = round(va - vb, 2)
        pct = round(((va - vb) / vb) * 100.0, 2) if abs(vb) > 1e-6 else 0.0
        return {
            "metric": label,
            "unit": unit,
            "version_a": round(va, 2),
            "version_b": round(vb, 2),
            "delta": delta,
            "delta_pct": pct,
        }

    kpi_deltas = [
        _row("Итоговые издержки", ka.total_cost, kb.total_cost),
        _row("Штраф за опоздания", ka.tardiness_cost, kb.tardiness_cost),
        _row("Затраты на переналадки", ka.setup_cost, kb.setup_cost),
        _row("Операционная работа", ka.run_cost, kb.run_cost),
        _row("Сверхурочные", ka.overtime_cost, kb.overtime_cost),
        _row("Горизонт (Makespan)", ka.makespan_min, kb.makespan_min, "мин"),
        _row("Время переналадок", ka.total_setup_min, kb.total_setup_min, "мин"),
        _row("Суммарное опоздание", ka.total_tardiness_min, kb.total_tardiness_min, "мин"),
        _row("Опоздавших заказов", float(ka.late_jobs_count), float(kb.late_jobs_count), "шт"),
        _row("Выполнение в срок (OTIF)", ka.on_time_pct, kb.on_time_pct, "%"),
        _row("Загрузка линий", ka.utilization_pct, kb.utilization_pct, "%"),
    ]

    ops_a = {op.job_id: op for op in run_a.operations}
    ops_b = {op.job_id: op for op in run_b.operations}
    job_deltas: list[dict[str, Any]] = []
    for j_id, oa in ops_a.items():
        ob = ops_b.get(j_id)
        if ob is None:
            continue
        job_deltas.append(
            {
                "job_id": j_id,
                "sku": oa.sku,
                "machine_a": oa.machine_id,
                "machine_b": ob.machine_id,
                "end_a": oa.end_min,
                "end_b": ob.end_min,
                "delta_end_min": round(oa.end_min - ob.end_min, 2),
                "tard_a": oa.tardiness_min,
                "tard_b": ob.tardiness_min,
                "delta_tard_min": round(oa.tardiness_min - ob.tardiness_min, 2),
            }
        )
    job_deltas.sort(key=lambda r: r["delta_tard_min"])

    return {
        "version_a": {"run_id": run_a.run_id, "method": run_a.method.value.upper()},
        "version_b": {"run_id": run_b.run_id, "method": run_b.method.value.upper()},
        "kpi_deltas": kpi_deltas,
        "job_deltas": job_deltas,
    }


def build_flowchart_topology(
    dataset: ProblemDataset,
    run: OptimizationResult | None = None,
) -> dict[str, Any]:
    """Build dynamic Enterprise Architecture & Stage Flow graph from user data."""
    # Group jobs by topological depth (stage) if predecessor_ids exist
    job_map = {j.id: j for j in dataset.jobs}
    memo_stage: dict[str, int] = {}

    def _stage(jid: str, seen: set[str]) -> int:
        if jid in memo_stage:
            return memo_stage[jid]
        j = job_map.get(jid)
        if j is None or not j.predecessor_ids:
            memo_stage[jid] = 1
            return 1
        st = 1
        for p in j.predecessor_ids:
            if p in job_map and p not in seen:
                st = max(st, _stage(p, seen | {jid}) + 1)
        memo_stage[jid] = st
        return st

    stage_jobs: dict[int, list[str]] = defaultdict(list)
    stage_machines: dict[int, set[str]] = defaultdict(set)
    for j in dataset.jobs:
        st = _stage(j.id, set())
        stage_jobs[st].append(j.id)
        for mid in j.allowed_machines:
            stage_machines[st].add(mid)

    stages = []
    for st in sorted(stage_jobs):
        j_ids = stage_jobs[st]
        m_list = (
            sorted(stage_machines[st]) if stage_machines[st] else [m.id for m in dataset.machines]
        )
        late_in_stage = 0
        if run is not None:
            j_set = set(j_ids)
            late_in_stage = sum(
                1 for o in run.operations if o.job_id in j_set and o.tardiness_min > 0
            )
        stages.append(
            {
                "stage": st,
                "label": f"Передел {st}"
                if len(stage_jobs) > 1
                else "Основной производственный контур",
                "job_count": len(j_ids),
                "machines": m_list,
                "late_count": late_in_stage,
            }
        )

    return {
        "inputs": {
            "jobs_count": len(dataset.jobs),
            "machines_count": len(dataset.machines),
            "setup_rules_count": len(dataset.setup_rules),
            "materials_count": len(dataset.materials),
        },
        "stages": stages,
        "has_run": run is not None,
        "run_summary": (
            {
                "method": run.method.value.upper(),
                "total_cost": run.kpis.total_cost,
                "on_time_pct": run.kpis.on_time_pct,
                "utilization_pct": run.kpis.utilization_pct,
                "is_valid": run.validation.is_valid,
            }
            if run is not None
            else None
        ),
    }


def build_multicube_bundle(
    dataset: ProblemDataset,
    versions: list[dict[str, Any]],
    active_run: OptimizationResult | None = None,
    compare_run: OptimizationResult | None = None,
) -> dict[str, Any]:
    """Return unified OLAP dimensions, material ledger, flowchart, and version delta cube."""
    return {
        "dimensions": extract_dimensions(dataset, versions=versions),
        "material_balance": build_material_balance_timeline(dataset, active_run),
        "flowchart": build_flowchart_topology(dataset, active_run),
        "version_delta": (
            build_version_delta_cube(active_run, compare_run)
            if active_run is not None and compare_run is not None
            else None
        ),
    }
