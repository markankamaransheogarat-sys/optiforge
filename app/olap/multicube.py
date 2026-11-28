"""OLAP MultiCube projections: Material Balance, Version Delta, and Dynamic Flow Topology."""

from __future__ import annotations

import ast
import operator
import re
from collections import defaultdict
from typing import Any

from app.domain.errors import DatasetValidationError
from app.domain.models import OptimizationResult, ProblemDataset
from app.olap.dimensions import extract_dimensions

_SAFE_BINOPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: lambda a, b: a / b if abs(b) > 1e-12 else 0.0,
}

_SAFE_CMPOPS: dict[type[ast.cmpop], Any] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}

_BRACKET_RE = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*(OFFSET|SELECT|LOOKUP|PREVIOUS)\s*:\s*([^\]]+)\]",
    flags=re.IGNORECASE,
)


def _rewrite_optimacros_brackets(expr: str) -> str:
    """Translate Optimacros bracket syntax like X[OFFSET: -1] or X[SELECT: M1] into AST-safe calls."""
    rewritten = re.sub(
        r"\bIF\s+(.+?)\s+THEN\s+(.+?)\s+ELSE\s+(.+)$",
        r"IF(\1, \2, \3)",
        expr.strip(),
        flags=re.IGNORECASE,
    )

    def _sub(match: re.Match[str]) -> str:
        ident = match.group(1)
        kw = match.group(2).upper()
        arg = match.group(3).strip().strip("'\"")
        if kw == "OFFSET":
            return f"OFFSET('{ident}', {arg})"
        if kw == "SELECT":
            return f"SELECT('{ident}', '{arg}')"
        if kw == "LOOKUP":
            return f"PROP('{arg}', '{ident}')"
        return f"PREVIOUS('{ident}')"

    return _BRACKET_RE.sub(_sub, rewritten)


def evaluate_safe_formula(
    expr: str,
    env: dict[str, float],
    *,
    period_idx: int = 0,
    periods: list[str] | None = None,
    series_by_period: dict[int, dict[str, float]] | None = None,
    all_slice_rows: list[dict[str, float]] | None = None,
    slice_props: dict[str, float | str | bool] | None = None,
    fx_rates: dict[str, dict[str, float]] | None = None,
    slice_currency: str = "RUB",
) -> float:
    """Safely evaluate Optimacros-style multi-dimensional & time formulas via strict AST whitelist."""
    normalized = _rewrite_optimacros_brackets(expr)
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        raise DatasetValidationError(f"Синтаксическая ошибка в формуле: '{expr}'") from exc

    def _fn_if(cond: float | bool, a: float, b: float) -> float:
        return float(a) if bool(cond) else float(b)

    def _fn_and(*args: Any) -> float:
        return 1.0 if all(bool(x) for x in args) else 0.0

    def _fn_or(*args: Any) -> float:
        return 1.0 if any(bool(x) for x in args) else 0.0

    def _fn_not(x: Any) -> float:
        return 0.0 if bool(x) else 1.0

    def _fn_previous(measure_id: str, default: float = 0.0) -> float:
        if series_by_period is not None and (period_idx - 1) in series_by_period:
            return float(series_by_period[period_idx - 1].get(str(measure_id), default))
        return float(default)

    def _fn_offset(measure_id: str, shift: float, default: float = 0.0) -> float:
        target = period_idx + int(shift)
        if series_by_period is not None and target in series_by_period:
            return float(series_by_period[target].get(str(measure_id), default))
        return float(default)

    def _fn_select(measure_id: str, target_period: str, default: float = 0.0) -> float:
        if periods and series_by_period is not None and str(target_period) in periods:
            t_i = periods.index(str(target_period))
            return float(series_by_period.get(t_i, {}).get(str(measure_id), default))
        return float(default)

    def _fn_cumulate(measure_id: str) -> float:
        if series_by_period is None:
            return float(env.get(str(measure_id), 0.0))
        return float(
            sum(
                series_by_period.get(ti, {}).get(str(measure_id), 0.0)
                for ti in range(0, period_idx + 1)
            )
        )

    def _fn_movingsum(measure_id: str, window: float = 3) -> float:
        w = max(1, int(window))
        if series_by_period is None:
            return float(env.get(str(measure_id), 0.0))
        start = max(0, period_idx - w + 1)
        return float(
            sum(
                series_by_period.get(ti, {}).get(str(measure_id), 0.0)
                for ti in range(start, period_idx + 1)
            )
        )

    def _fn_sum_all(measure_id: str) -> float:
        if not all_slice_rows:
            return float(env.get(str(measure_id), 0.0))
        return float(sum(row.get(str(measure_id), 0.0) for row in all_slice_rows))

    def _fn_prop(attr_name: str, default: float = 0.0) -> float:
        if not slice_props or str(attr_name) not in slice_props:
            return float(default)
        raw_v = slice_props[str(attr_name)]
        if isinstance(raw_v, bool):
            return 1.0 if raw_v else 0.0
        try:
            return float(raw_v)
        except (TypeError, ValueError):
            return float(default)

    def _fn_fx_rate(cur: str | None = None, default: float = 1.0) -> float:
        target_cur = str(cur or slice_currency).upper()
        if not fx_rates or target_cur not in fx_rates:
            return float(default)
        per_map = fx_rates[target_cur]
        per_key = periods[period_idx] if (periods and 0 <= period_idx < len(periods)) else ""
        if per_key and per_key in per_map:
            return float(per_map[per_key])
        return float(per_map.get("default", default))

    fn_map: dict[str, Any] = {
        "IF": _fn_if,
        "AND": _fn_and,
        "OR": _fn_or,
        "NOT": _fn_not,
        "MIN": lambda *xs: float(min(xs)) if xs else 0.0,
        "MAX": lambda *xs: float(max(xs)) if xs else 0.0,
        "ABS": lambda x: float(abs(float(x))),
        "ROUND": lambda x, n=0: float(round(float(x), int(n))),
        "CLAMP": lambda x, lo, hi: float(max(float(lo), min(float(hi), float(x)))),
        "PREVIOUS": _fn_previous,
        "OFFSET": _fn_offset,
        "SELECT": _fn_select,
        "CUMULATE": _fn_cumulate,
        "MOVINGSUM": _fn_movingsum,
        "SUM_ALL": _fn_sum_all,
        "PROP": _fn_prop,
        "FX_RATE": _fn_fx_rate,
    }

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, bool)):
                return (
                    float(node.value)
                    if not isinstance(node.value, bool)
                    else (1.0 if node.value else 0.0)
                )
            if isinstance(node.value, str):
                return node.value
            raise DatasetValidationError(f"Неподдерживаемая константа в формуле: '{expr}'")
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise DatasetValidationError(
                    f"Неизвестный показатель '{node.id}' в формуле '{expr}'"
                )
            return float(env[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = float(_eval(node.operand))
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            return float(
                _SAFE_BINOPS[type(node.op)](float(_eval(node.left)), float(_eval(node.right)))
            )
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            op_t = type(node.ops[0])
            if op_t in _SAFE_CMPOPS:
                return (
                    1.0 if _SAFE_CMPOPS[op_t](_eval(node.left), _eval(node.comparators[0])) else 0.0
                )
        if isinstance(node, ast.IfExp):
            cond = _eval(node.test)
            return float(_eval(node.body) if bool(cond) else _eval(node.orelse))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn_name = node.func.id.upper()
            if fn_name in fn_map and not node.keywords:
                args = [_eval(a) for a in node.args]
                return float(fn_map[fn_name](*args))
        raise DatasetValidationError(f"Запрещённая конструкция в формуле: '{expr}'")

    return round(float(_eval(tree)), 4)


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
    custom_formulas: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Return unified OLAP dimensions, material ledger, flowchart, and version delta cube."""
    calculated: list[dict[str, Any]] = []
    if active_run is not None and custom_formulas:
        env = {
            k: float(v)
            for k, v in active_run.kpis.model_dump().items()
            if isinstance(v, (int, float))
        }
        cmp_env = (
            {
                k: float(v)
                for k, v in compare_run.kpis.model_dump().items()
                if isinstance(v, (int, float))
            }
            if compare_run is not None
            else None
        )
        for item in custom_formulas:
            name = str(item.get("name") or "").strip()
            expr = str(item.get("formula") or "").strip()
            if not name or not expr:
                continue
            try:
                val_a = evaluate_safe_formula(expr, env)
                val_b = evaluate_safe_formula(expr, cmp_env) if cmp_env is not None else None
                calculated.append(
                    {
                        "name": name,
                        "formula": expr,
                        "value": val_a,
                        "compare_value": val_b,
                        "delta": round(val_b - val_a, 4) if val_b is not None else None,
                        "error": None,
                    }
                )
            except DatasetValidationError as exc:
                calculated.append(
                    {
                        "name": name,
                        "formula": expr,
                        "value": None,
                        "compare_value": None,
                        "delta": None,
                        "error": exc.message,
                    }
                )

    return {
        "dimensions": extract_dimensions(dataset, versions=versions),
        "material_balance": build_material_balance_timeline(dataset, active_run),
        "flowchart": build_flowchart_topology(dataset, active_run),
        "version_delta": (
            build_version_delta_cube(active_run, compare_run)
            if active_run is not None and compare_run is not None
            else None
        ),
        "calculated_metrics": calculated,
    }
