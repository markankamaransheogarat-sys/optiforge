"""Sparse N-Dimensional OLAP Hypercube Constructor & Multi-Period Rolling Time Engine."""

from __future__ import annotations

import itertools
import math
import re
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.errors import DatasetValidationError
from app.olap.multicube import evaluate_safe_formula
from app.universal.models import (
    BusinessConstraint,
    DecisionVariable,
    InfeasibilityDiagnostic,
    UniversalConstraintResult,
    UniversalModel,
)
from app.universal.solver import solve_universal_model

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_]+")


def _slug(text: str) -> str:
    cleaned = _SAFE_ID_RE.sub("_", text.strip()).strip("_")
    return cleaned or "X"


class DimensionSpec(BaseModel):
    """Single business dimension (e.g. Regions, SKUs, Channels, Legal Entities)."""

    id: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=100)
    members: list[str] = Field(..., min_length=1, max_length=5000)
    parent_map: dict[str, str] = Field(default_factory=dict)
    properties: dict[str, dict[str, float | str | bool]] = Field(default_factory=dict)
    subsets: dict[str, list[str]] = Field(default_factory=dict)


class CubeLinkSpec(BaseModel):
    """Cross-cube causal reference importing solved metrics from a source hypercube."""

    source_cube_id: str = Field(..., min_length=1, max_length=64)
    source_measure_id: str = Field(..., min_length=1, max_length=40)
    target_measure_id: str = Field(..., min_length=1, max_length=40)
    target_prefix: Literal["VAL", "LB", "UB", "OBJ"] = "VAL"
    aggregation: Literal["sum_per_period", "per_slice_period"] = "sum_per_period"
    multiplier: float = 1.0
    offset: float = 0.0


class CubeMeasureSpec(BaseModel):
    """Metric / driver line item defined across all hypercube slices and time periods."""

    id: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
    kind: Literal["decision", "rolling_stock", "parameter", "formula"] = "decision"
    var_type: Literal["continuous", "integer", "binary"] = "continuous"
    data_type: Literal["number", "boolean", "text"] = "number"
    summary_method: Literal["sum", "average", "min", "max", "none"] = "sum"
    unit: str = Field(default="ед.", max_length=32)
    lower_bound: float = 0.0
    upper_bound: float = 1e6
    obj_coeff: float = 0.0
    default_value: float = 0.0
    read_only_periods: list[str] = Field(default_factory=list)
    dca_driver_measure: str | None = None
    # Multi-period carryover linkage for rolling_stock measures:
    # STOCK[t] = STOCK[t-1] + INFLOW[t] - OUTFLOW[t]
    inflow_measure: str | None = None
    outflow_measure: str | None = None
    extra_terms: dict[str, float] = Field(default_factory=dict)
    initial_stock: dict[str, float] = Field(default_factory=dict)
    # Safe AST arithmetic / time / conditional expression for kind='formula'
    formula_expr: str = ""


class CubeRuleConstraint(BaseModel):
    """Business rule compiled cleanly into sparse HiGHS linear constraints."""

    id: str = Field(..., min_length=1, max_length=48)
    name: str = Field(..., min_length=1, max_length=140)
    scope: Literal["per_slice_period", "sum_across_slices_per_period", "sum_all"] = (
        "sum_across_slices_per_period"
    )
    operator: Literal["<=", ">=", "=="] = "<="
    rhs: float
    coefficients: dict[str, float] = Field(default_factory=dict)


class HypercubeModel(BaseModel):
    """Multi-dimensional multi-period EPM/IBP cube model compiled to HiGHS."""

    id: str | None = None
    workspace_id: str = Field(default="default", max_length=64)
    version_num: int = Field(default=1, ge=1)
    expected_version: int | None = None
    name: str = Field(default="Новый N-D Гиперкуб", min_length=1, max_length=160)
    description: str = Field(default="", max_length=500)
    sense: Literal["maximize", "minimize"] = "maximize"
    periods: list[str] = Field(default_factory=lambda: ["M1", "M2", "M3", "M4", "M5", "M6"])
    period_parents: dict[str, str] = Field(default_factory=dict)
    base_currency: str = Field(default="RUB", max_length=8)
    currency_dimension_id: str | None = None
    fx_rates: dict[str, dict[str, float]] = Field(default_factory=dict)
    dimensions: list[DimensionSpec] = Field(default_factory=list)
    active_subsets: dict[str, str] = Field(default_factory=dict)
    measures: list[CubeMeasureSpec] = Field(..., min_length=1)
    constraints: list[CubeRuleConstraint] = Field(default_factory=list)
    # Optional cell overrides:
    # "VAL|MEASURE|SLICE_KEY|PERIOD", "UB|MEASURE|SLICE_KEY|PERIOD", "LB|...", "OBJ|..."
    cell_overrides: dict[str, float] = Field(default_factory=dict)
    cube_links: list[CubeLinkSpec] = Field(default_factory=list)


class HypercubeCellResult(BaseModel):
    """Solved or formula-computed value for one (slice, period) cell across measures."""

    slice_key: str
    period: str
    period_idx: int = 0
    values: dict[str, float]


class HypercubeSolveResponse(BaseModel):
    """Unpivoted N-D results, period rollups, binding bottlenecks & solver metrics."""

    cube_id: str | None = None
    cube_name: str
    status: str
    solver_engine: str
    sense: str
    objective_value: float
    runtime_sec: float
    total_variables: int
    total_constraints: int
    periods: list[str]
    slices: list[str]
    period_totals: list[dict[str, float | str]]
    base_currency: str = "RUB"
    fx_converted_totals: list[dict[str, float | str]] = Field(default_factory=list)
    time_rollups: list[dict[str, float | str]] = Field(default_factory=list)
    hierarchy_rollups: list[dict[str, float | str]] = Field(default_factory=list)
    dca_matrix: dict[str, Literal["WRITE", "READ", "HIDDEN"]] = Field(default_factory=dict)
    cells: list[HypercubeCellResult]
    binding_bottlenecks: list[UniversalConstraintResult]
    infeasibility_diagnostics: list[InfeasibilityDiagnostic] = Field(default_factory=list)
    applied_cube_links: list[str] = Field(default_factory=list)
    storage_engine: str = "python_dense"
    logical_cells_count: int = 0
    active_cells_count: int = 0


def _has_override(
    overrides: dict[str, float],
    prefix: str,
    measure_id: str,
    slice_key: str,
    period: str,
) -> float | None:
    for key in (
        f"{prefix}|{measure_id}|{slice_key}|{period}",
        f"{prefix}|{measure_id}|{slice_key}|*",
        f"{prefix}|{measure_id}|*|{period}",
        f"{prefix}|{measure_id}",
    ):
        if key in overrides:
            return float(overrides[key])
    return None


def _resolve_override(
    overrides: dict[str, float],
    prefix: str,
    measure_id: str,
    slice_key: str,
    period: str,
    default_val: float,
) -> float:
    hit = _has_override(overrides, prefix, measure_id, slice_key, period)
    return hit if hit is not None else float(default_val)


def _aggregate_series(vals: list[float], method: str) -> float:
    if not vals or method == "none":
        return 0.0
    if method == "average":
        return round(sum(vals) / len(vals), 4)
    if method == "min":
        return round(min(vals), 4)
    if method == "max":
        return round(max(vals), 4)
    return round(sum(vals), 4)


def _infer_period_parents(periods: list[str], explicit: dict[str, str]) -> dict[str, str]:
    """Map periods to Quarters (e.g. Q1..Q4) if explicit mapping not supplied."""
    out: dict[str, str] = {}
    for idx, per in enumerate(periods):
        if per in explicit and explicit[per]:
            out[per] = explicit[per]
        else:
            q_num = (idx // 3) + 1
            out[per] = f"Q{q_num}"
    return out


def compile_and_solve_hypercube(
    cube: HypercubeModel, *, max_cells: int = 50000
) -> HypercubeSolveResponse:
    """Compile an N-dimensional rolling-horizon cube into sparse HiGHS LP/MILP and solve."""
    if not cube.periods:
        raise DatasetValidationError("Гиперкуб должен содержать хотя бы 1 период планирования")

    if cube.dimensions:
        dim_lists: list[list[str]] = []
        for d in cube.dimensions:
            sub_name = cube.active_subsets.get(d.id)
            if sub_name and sub_name in d.subsets:
                sub_members = [m for m in d.subsets[sub_name] if m in d.members]
                if not sub_members:
                    raise DatasetValidationError(
                        f"Сабсет '{sub_name}' измерения '{d.id}' не содержит допустимых элементов"
                    )
                dim_lists.append(sub_members)
            else:
                dim_lists.append(d.members)
        est_slices = math.prod(len(dl) for dl in dim_lists)
        est_cells = est_slices * len(cube.periods) * max(1, len(cube.measures))
        if est_cells > max_cells:
            raise DatasetValidationError(
                f"Размерность гиперкуба ({est_cells} ячеек) превышает лимит инстанса ({max_cells})"
            )
        slice_tuples = list(itertools.product(*dim_lists))
        slices = ["|".join(tup) for tup in slice_tuples]
    else:
        slices = ["Итого"]

    n_vars_est = len(slices) * len(cube.periods) * len(cube.measures)
    if n_vars_est > max_cells:
        raise DatasetValidationError(
            f"Размерность гиперкуба ({n_vars_est} ячеек) превышает лимит инстанса ({max_cells})"
        )

    measure_by_id = {m.id: m for m in cube.measures}
    if len(measure_by_id) != len(cube.measures):
        raise DatasetValidationError("Обнаружены дублирующиеся ID показателей в гиперкубе")

    # Enforce DCA write protection on read_only_periods for explicit VAL/UB/LB overrides
    for ov_key in cube.cell_overrides:
        parts = ov_key.split("|")
        if len(parts) == 4 and parts[0] in ("VAL", "UB", "LB"):
            _, mid, sk, per = parts
            m_spec = measure_by_id.get(mid)
            if m_spec and per in m_spec.read_only_periods:
                raise DatasetValidationError(
                    f"DCA запрет записи: ячейка {mid}[{sk}, {per}] закрыта для редактирования"
                )

    solver_vars: list[DecisionVariable] = []
    # Map (measure_id, slice_key, period_idx) -> DecisionVariable.id
    var_id_map: dict[tuple[str, str, int], str] = {}
    param_cache: dict[tuple[str, str, int], float] = {}

    for s_idx, s_key in enumerate(slices):
        s_slug = _slug(s_key)[:18]
        for t_idx, per in enumerate(cube.periods):
            for m in cube.measures:
                if m.kind == "parameter":
                    val = _resolve_override(
                        cube.cell_overrides, "VAL", m.id, s_key, per, m.default_value
                    )
                    param_cache[(m.id, s_key, t_idx)] = val
                    continue
                if m.kind == "formula":
                    continue

                vid = f"{_slug(m.id)}_S{s_idx}_{s_slug}_T{t_idx}"
                lb = _resolve_override(cube.cell_overrides, "LB", m.id, s_key, per, m.lower_bound)
                ub = _resolve_override(cube.cell_overrides, "UB", m.id, s_key, per, m.upper_bound)
                fixed_val = _has_override(cube.cell_overrides, "VAL", m.id, s_key, per)
                if fixed_val is not None:
                    lb = fixed_val
                    ub = fixed_val
                if ub < lb:
                    raise DatasetValidationError(
                        f"В ячейке {m.id}[{s_key}, {per}] upper_bound ({ub}) < lower_bound ({lb})"
                    )
                obj_c = _resolve_override(cube.cell_overrides, "OBJ", m.id, s_key, per, m.obj_coeff)
                var_id_map[(m.id, s_key, t_idx)] = vid
                solver_vars.append(
                    DecisionVariable(
                        id=vid,
                        name=f"{m.name} [{s_key} • {per}]",
                        var_type=m.var_type,
                        unit=m.unit,
                        lower_bound=lb,
                        upper_bound=ub,
                        obj_coeff=obj_c,
                    )
                )

    if not solver_vars:
        raise DatasetValidationError(
            "В гиперкубе должна быть хотя бы одна переменная решения (kind='decision' или 'rolling_stock')"
        )

    constraints: list[BusinessConstraint] = []

    # 1. Multi-period rolling carryover equations: STOCK[s,t] - STOCK[s,t-1] - IN[s,t] + OUT[s,t] == 0
    for m in cube.measures:
        if m.kind != "rolling_stock":
            continue
        in_m = m.inflow_measure
        out_m = m.outflow_measure
        if in_m and in_m not in measure_by_id:
            raise DatasetValidationError(
                f"Rolling measure '{m.id}' ссылается на неизвестный приток '{in_m}'"
            )
        if out_m and out_m not in measure_by_id:
            raise DatasetValidationError(
                f"Rolling measure '{m.id}' ссылается на неизвестный отток '{out_m}'"
            )

        for s_idx, s_key in enumerate(slices):
            init_val = float(m.initial_stock.get(s_key, m.initial_stock.get("default", 0.0)))
            for t_idx, per in enumerate(cube.periods):
                coefs: dict[str, float] = {var_id_map[(m.id, s_key, t_idx)]: 1.0}
                rhs_val = 0.0
                if t_idx == 0:
                    rhs_val += init_val
                else:
                    coefs[var_id_map[(m.id, s_key, t_idx - 1)]] = -1.0

                if in_m:
                    in_spec = measure_by_id[in_m]
                    if in_spec.kind == "parameter":
                        rhs_val += param_cache[(in_m, s_key, t_idx)]
                    elif (in_m, s_key, t_idx) in var_id_map:
                        coefs[var_id_map[(in_m, s_key, t_idx)]] = (
                            coefs.get(var_id_map[(in_m, s_key, t_idx)], 0.0) - 1.0
                        )

                if out_m:
                    out_spec = measure_by_id[out_m]
                    if out_spec.kind == "parameter":
                        rhs_val -= param_cache[(out_m, s_key, t_idx)]
                    elif (out_m, s_key, t_idx) in var_id_map:
                        coefs[var_id_map[(out_m, s_key, t_idx)]] = (
                            coefs.get(var_id_map[(out_m, s_key, t_idx)], 0.0) + 1.0
                        )

                for term_m, term_coef in m.extra_terms.items():
                    t_spec = measure_by_id.get(term_m)
                    if t_spec is None:
                        raise DatasetValidationError(
                            f"Rolling measure '{m.id}' ссылается на неизвестный член '{term_m}'"
                        )
                    if t_spec.kind == "parameter":
                        rhs_val += term_coef * param_cache[(term_m, s_key, t_idx)]
                    elif (term_m, s_key, t_idx) in var_id_map:
                        t_vid = var_id_map[(term_m, s_key, t_idx)]
                        coefs[t_vid] = coefs.get(t_vid, 0.0) - term_coef

                constraints.append(
                    BusinessConstraint(
                        id=f"ROLL_{_slug(m.id)}_S{s_idx}_T{t_idx}",
                        name=f"Баланс {m.name} [{s_key} • {per}]",
                        operator="==",
                        rhs=rhs_val,
                        unit=m.unit,
                        coefficients=coefs,
                    )
                )

    # 2. User-authored dimensional constraints
    for rule in cube.constraints:
        if rule.scope == "per_slice_period":
            for s_idx, s_key in enumerate(slices):
                for t_idx, per in enumerate(cube.periods):
                    coefs: dict[str, float] = {}
                    rhs_adj = rule.rhs
                    for mid, k_val in rule.coefficients.items():
                        spec = measure_by_id.get(mid)
                        if spec is None:
                            raise DatasetValidationError(
                                f"Правило '{rule.id}' ссылается на неизвестный показатель '{mid}'"
                            )
                        if spec.kind == "parameter":
                            rhs_adj -= k_val * param_cache[(mid, s_key, t_idx)]
                        elif (mid, s_key, t_idx) in var_id_map:
                            vid = var_id_map[(mid, s_key, t_idx)]
                            coefs[vid] = coefs.get(vid, 0.0) + k_val
                    if coefs:
                        constraints.append(
                            BusinessConstraint(
                                id=f"{_slug(rule.id)}_S{s_idx}_T{t_idx}",
                                name=f"{rule.name} [{s_key} • {per}]",
                                operator=rule.operator,
                                rhs=rhs_adj,
                                coefficients=coefs,
                            )
                        )
        elif rule.scope == "sum_across_slices_per_period":
            for t_idx, per in enumerate(cube.periods):
                coefs = {}
                rhs_adj = rule.rhs
                for s_key in slices:
                    for mid, k_val in rule.coefficients.items():
                        spec = measure_by_id.get(mid)
                        if spec is None:
                            raise DatasetValidationError(
                                f"Правило '{rule.id}' ссылается на неизвестный показатель '{mid}'"
                            )
                        if spec.kind == "parameter":
                            rhs_adj -= k_val * param_cache[(mid, s_key, t_idx)]
                        elif (mid, s_key, t_idx) in var_id_map:
                            vid = var_id_map[(mid, s_key, t_idx)]
                            coefs[vid] = coefs.get(vid, 0.0) + k_val
                if coefs:
                    constraints.append(
                        BusinessConstraint(
                            id=f"{_slug(rule.id)}_T{t_idx}",
                            name=f"{rule.name} [{per}]",
                            operator=rule.operator,
                            rhs=rhs_adj,
                            coefficients=coefs,
                        )
                    )
        else:  # sum_all
            coefs = {}
            rhs_adj = rule.rhs
            for s_key in slices:
                for t_idx in range(len(cube.periods)):
                    for mid, k_val in rule.coefficients.items():
                        spec = measure_by_id.get(mid)
                        if spec is None:
                            raise DatasetValidationError(
                                f"Правило '{rule.id}' ссылается на неизвестный показатель '{mid}'"
                            )
                        if spec.kind == "parameter":
                            rhs_adj -= k_val * param_cache[(mid, s_key, t_idx)]
                        elif (mid, s_key, t_idx) in var_id_map:
                            vid = var_id_map[(mid, s_key, t_idx)]
                            coefs[vid] = coefs.get(vid, 0.0) + k_val
            if coefs:
                constraints.append(
                    BusinessConstraint(
                        id=f"{_slug(rule.id)}_ALL",
                        name=rule.name,
                        operator=rule.operator,
                        rhs=rhs_adj,
                        coefficients=coefs,
                    )
                )

    u_model = UniversalModel(
        id=cube.id,
        name=cube.name,
        domain_category="fpa",
        sense=cube.sense,
        variables=solver_vars,
        constraints=constraints,
    )
    solved = solve_universal_model(u_model)
    val_by_vid = {vr.id: vr.value for vr in solved.variables}

    # Unpivot solution into grid[s_key][t_idx], then run chronological + cross-slice formulas
    formula_measures = [m for m in cube.measures if m.kind == "formula"]
    props_by_slice: dict[str, dict[str, float | str | bool]] = {}
    for s_key in slices:
        merged_props: dict[str, float | str | bool] = {}
        parts = s_key.split("|")
        for d_idx, dim in enumerate(cube.dimensions):
            if d_idx < len(parts) and parts[d_idx] in dim.properties:
                merged_props.update(dim.properties[parts[d_idx]])
        props_by_slice[s_key] = merged_props

    grid: dict[str, dict[int, dict[str, float]]] = {s_key: {} for s_key in slices}
    for s_key in slices:
        for t_idx in range(len(cube.periods)):
            row_vals: dict[str, float] = {}
            for m in cube.measures:
                if m.kind == "parameter":
                    row_vals[m.id] = round(param_cache[(m.id, s_key, t_idx)], 4)
                elif m.kind in ("decision", "rolling_stock"):
                    vid = var_id_map[(m.id, s_key, t_idx)]
                    row_vals[m.id] = round(val_by_vid.get(vid, 0.0), 4)
            grid[s_key][t_idx] = row_vals

    # Pass 2: evaluate Optimacros-style multi-dimensional & time formulas chronologically
    cur_dim_idx = next(
        (i for i, d in enumerate(cube.dimensions) if d.id == cube.currency_dimension_id),
        None,
    )
    slice_currency_map: dict[str, str] = {}
    for s_key in slices:
        cur_code = cube.base_currency
        parts = s_key.split("|")
        if cur_dim_idx is not None and cur_dim_idx < len(parts):
            cur_code = parts[cur_dim_idx]
        elif "currency" in props_by_slice[s_key]:
            cur_code = str(props_by_slice[s_key]["currency"])
        slice_currency_map[s_key] = cur_code.upper()

    for t_idx in range(len(cube.periods)):
        rows_at_t = [grid[sk][t_idx] for sk in slices]
        for s_key in slices:
            row_vals = grid[s_key][t_idx]
            for fm in formula_measures:
                if fm.formula_expr.strip():
                    val = evaluate_safe_formula(
                        fm.formula_expr,
                        row_vals,
                        period_idx=t_idx,
                        periods=cube.periods,
                        series_by_period=grid[s_key],
                        all_slice_rows=rows_at_t,
                        slice_props=props_by_slice[s_key],
                        fx_rates=cube.fx_rates,
                        slice_currency=slice_currency_map[s_key],
                    )
                    row_vals[fm.id] = round(val, 4)
                else:
                    row_vals[fm.id] = 0.0

    cells: list[HypercubeCellResult] = []
    dca_matrix: dict[str, Literal["WRITE", "READ", "HIDDEN"]] = {}
    period_buckets: dict[int, dict[str, list[float]]] = {
        ti: {m.id: [] for m in cube.measures} for ti in range(len(cube.periods))
    }

    for s_key in slices:
        for t_idx, per in enumerate(cube.periods):
            row_vals = grid[s_key][t_idx]
            for m in cube.measures:
                period_buckets[t_idx][m.id].append(row_vals.get(m.id, 0.0))
                is_ro = m.kind == "formula" or per in m.read_only_periods
                if not is_ro and m.dca_driver_measure:
                    is_ro = float(row_vals.get(m.dca_driver_measure, 0.0)) <= 0.0
                dca_matrix[f"{m.id}|{s_key}|{per}"] = "READ" if is_ro else "WRITE"

            cells.append(
                HypercubeCellResult(
                    slice_key=s_key,
                    period=per,
                    period_idx=t_idx,
                    values=row_vals,
                )
            )

    period_totals: list[dict[str, float | str]] = []
    fx_converted_totals: list[dict[str, float | str]] = []
    for t_idx, per in enumerate(cube.periods):
        rec: dict[str, float | str] = {"period": per}
        for m in cube.measures:
            rec[m.id] = _aggregate_series(period_buckets[t_idx][m.id], m.summary_method)
        period_totals.append(rec)
        if cube.fx_rates:
            fx_rec: dict[str, float | str] = {"period": per, "currency": cube.base_currency}
            for m in cube.measures:
                conv_vals: list[float] = []
                for s_key in slices:
                    cur = slice_currency_map[s_key]
                    rate = (
                        cube.fx_rates[cur].get(per, cube.fx_rates[cur].get("default", 1.0))
                        if cur in cube.fx_rates and cur != cube.base_currency.upper()
                        else 1.0
                    )
                    conv_vals.append(grid[s_key][t_idx].get(m.id, 0.0) * rate)
                fx_rec[m.id] = _aggregate_series(conv_vals, m.summary_method)
            fx_converted_totals.append(fx_rec)

    # Multi-level Time Scale Rollup (Months -> Quarters -> Year) using Blueprint summary_method
    p_parents = _infer_period_parents(cube.periods, cube.period_parents)
    quarter_order = list(dict.fromkeys(p_parents.values()))
    time_rollups: list[dict[str, float | str]] = []
    for q_lbl in quarter_order:
        q_idxs = [ti for ti, p in enumerate(cube.periods) if p_parents.get(p) == q_lbl]
        q_rec: dict[str, float | str] = {"level": "Quarter", "label": q_lbl}
        for m in cube.measures:
            q_vals = [grid[sk][ti].get(m.id, 0.0) for sk in slices for ti in q_idxs]
            # Per-period totals summed or averaged cleanly over the quarter
            if m.summary_method in ("average", "min", "max"):
                q_rec[m.id] = _aggregate_series(q_vals, m.summary_method)
            elif m.summary_method == "none":
                q_rec[m.id] = 0.0
            else:
                q_rec[m.id] = round(sum(q_vals), 4)
        time_rollups.append(q_rec)

    fy_rec: dict[str, float | str] = {"level": "Year", "label": "Итого год (FY)"}
    for m in cube.measures:
        all_vals = [grid[sk][ti].get(m.id, 0.0) for sk in slices for ti in range(len(cube.periods))]
        fy_rec[m.id] = _aggregate_series(all_vals, m.summary_method)
    time_rollups.append(fy_rec)

    # Hierarchical Parent-Child Dimension Rollups respecting Blueprint summary_method
    hierarchy_rollups: list[dict[str, float | str]] = []
    if cube.dimensions:
        for d_idx, dim in enumerate(cube.dimensions):
            if not dim.parent_map:
                continue
            by_parent: dict[str, dict[str, list[float]]] = {}
            for cell in cells:
                parts = cell.slice_key.split("|")
                if d_idx < len(parts):
                    member = parts[d_idx]
                    parent = dim.parent_map.get(member)
                    if parent:
                        bucket = by_parent.setdefault(parent, {m.id: [] for m in cube.measures})
                        for mid, mv in cell.values.items():
                            bucket[mid].append(mv)
            for p_name, vals_map in by_parent.items():
                h_rec: dict[str, float | str] = {
                    "dimension": dim.name,
                    "parent_group": p_name,
                }
                for m in cube.measures:
                    h_rec[m.id] = _aggregate_series(vals_map[m.id], m.summary_method)
                hierarchy_rollups.append(h_rec)

    binding = [c for c in solved.constraints if c.is_binding][:12]

    storage_engine = "python_dense"
    logical_cells_count = len(slices) * len(cube.periods) * max(len(cube.measures), 1)
    active_cells_count = sum(1 for c in cells for v in c.values.values() if abs(float(v)) >= 1e-12)
    try:
        from app.engine.native_core import RUST_AVAILABLE, create_sparse_hypercube

        if RUST_AVAILABLE and slices and cube.periods and cube.measures:
            s_idx = {s: idx for idx, s in enumerate(slices)}
            p_idx = {p: idx for idx, p in enumerate(cube.periods)}
            m_idx = {m.id: idx for idx, m in enumerate(cube.measures)}
            rust_cube = create_sparse_hypercube(
                [len(slices), len(cube.periods), len(cube.measures)]
            )
            bulk_items = []
            for cell in cells:
                si = s_idx.get(cell.slice_key)
                pi = p_idx.get(cell.period)
                if si is None or pi is None:
                    continue
                for mid, mv in cell.values.items():
                    mi = m_idx.get(mid)
                    if mi is not None and abs(float(mv)) >= 1e-12:
                        bulk_items.append(([si, pi, mi], float(mv)))
            rust_cube.bulk_set(bulk_items)
            storage_engine = "rust_sparse"
            logical_cells_count = int(rust_cube.logical_cells())
            active_cells_count = int(rust_cube.nnz())
    except Exception:
        pass

    return HypercubeSolveResponse(
        cube_id=cube.id,
        cube_name=cube.name,
        status=solved.status,
        solver_engine=solved.solver_engine,
        sense=solved.sense,
        objective_value=solved.objective_value,
        runtime_sec=solved.runtime_sec,
        total_variables=len(solver_vars),
        total_constraints=len(constraints),
        periods=cube.periods,
        slices=slices,
        period_totals=period_totals,
        base_currency=cube.base_currency,
        fx_converted_totals=fx_converted_totals,
        time_rollups=time_rollups,
        hierarchy_rollups=hierarchy_rollups,
        dca_matrix=dca_matrix,
        cells=cells,
        binding_bottlenecks=binding,
        infeasibility_diagnostics=solved.infeasibility_diagnostics,
        storage_engine=storage_engine,
        logical_cells_count=logical_cells_count,
        active_cells_count=active_cells_count,
    )


def compile_and_solve_hypercube_with_links(
    cube: HypercubeModel, repo: object, *, max_cells: int = 50000
) -> HypercubeSolveResponse:
    """Resolve cross-cube links from persisted source cubes before solving."""
    if not cube.cube_links:
        return compile_and_solve_hypercube(cube, max_cells=max_cells)

    working = cube.model_copy(deep=True)
    applied_notes: list[str] = []
    for lnk in working.cube_links:
        try:
            src_cube, src_res = repo.get_hypercube(
                lnk.source_cube_id, workspace_id=cube.workspace_id
            )  # type: ignore[attr-defined]
        except Exception as exc:
            raise DatasetValidationError(
                f"Межкубовая ссылка: исходный куб '{lnk.source_cube_id}' не найден"
            ) from exc
        if src_res is None:
            src_res = compile_and_solve_hypercube(src_cube, max_cells=max_cells)

        if lnk.aggregation == "per_slice_period":
            matched = 0
            for cell in src_res.cells:
                if lnk.source_measure_id in cell.values:
                    val = round(cell.values[lnk.source_measure_id] * lnk.multiplier + lnk.offset, 4)
                    key = f"{lnk.target_prefix}|{lnk.target_measure_id}|{cell.slice_key}|{cell.period}"
                    working.cell_overrides[key] = val
                    matched += 1
            applied_notes.append(
                f"{src_cube.name}.{lnk.source_measure_id} -> {lnk.target_prefix}:{lnk.target_measure_id} ({matched} ячеек)"
            )
        else:
            # sum_per_period: distribute aggregate across periods (applied as *|period override)
            for pt in src_res.period_totals:
                per = str(pt["period"])
                raw_v = float(pt.get(lnk.source_measure_id, 0.0))
                val = round(raw_v * lnk.multiplier + lnk.offset, 4)
                key = f"{lnk.target_prefix}|{lnk.target_measure_id}|*|{per}"
                working.cell_overrides[key] = val
            applied_notes.append(
                f"{src_cube.name}.{lnk.source_measure_id} (Σ/пер) -> {lnk.target_prefix}:{lnk.target_measure_id}"
            )

    res = compile_and_solve_hypercube(working, max_cells=max_cells)
    return res.model_copy(update={"applied_cube_links": applied_notes})


def list_hypercube_presets() -> list[HypercubeModel]:
    """Return 3 multi-dimensional multi-period EPM/IBP hypercube blueprints."""
    # 1. Multi-Period S&OP Inventory & Margin Cube (3 SKUs x 2 Regions x 6 Months)
    sop = HypercubeModel(
        id="cube_sop_rolling_6m",
        name="Многопериодный S&OP и переходящие остатки (SKU × Регион × 6 мес)",
        description=(
            "Автоматический расчёт производства, продаж и переходящих остатков STOCK[t] = STOCK[t-1] + PROD[t] - SALES[t] "
            "с учётом складских лимитов и производственных мощностей."
        ),
        sense="maximize",
        periods=["М1", "М2", "М3", "М4", "М5", "М6"],
        dimensions=[
            DimensionSpec(
                id="SKU",
                name="Продукция",
                members=["Сыр Гауда", "Йогурт PRO"],
                parent_map={"Сыр Гауда": "Твёрдые сыры", "Йогурт PRO": "Кисломолочка"},
            ),
            DimensionSpec(
                id="REG",
                name="Филиал",
                members=["Центр", "Урал"],
                parent_map={"Центр": "Западный округ", "Урал": "Восточный округ"},
            ),
        ],
        measures=[
            CubeMeasureSpec(
                id="PROD",
                name="Выпуск",
                kind="decision",
                unit="т",
                lower_bound=0.0,
                upper_bound=120.0,
                obj_coeff=-42.0,
            ),
            CubeMeasureSpec(
                id="SALES",
                name="Продажи",
                kind="decision",
                unit="т",
                lower_bound=10.0,
                upper_bound=95.0,
                obj_coeff=85.0,
            ),
            CubeMeasureSpec(
                id="STOCK",
                name="Остаток на конец месяца",
                kind="rolling_stock",
                unit="т",
                lower_bound=5.0,
                upper_bound=60.0,
                obj_coeff=-1.5,
                inflow_measure="PROD",
                outflow_measure="SALES",
                initial_stock={"default": 15.0, "Сыр Гауда|Центр": 25.0},
            ),
            CubeMeasureSpec(
                id="MARGIN",
                name="Валовая маржа (Формула)",
                kind="formula",
                unit="тыс. ₽",
                formula_expr="SALES * 85 - PROD * 42 - STOCK * 1.5",
            ),
        ],
        constraints=[
            CubeRuleConstraint(
                id="PLANT_CAP",
                name="Суммарная мощность заводов в месяц",
                scope="sum_across_slices_per_period",
                operator="<=",
                rhs=240.0,
                coefficients={"PROD": 1.0},
            ),
            CubeRuleConstraint(
                id="MIN_DEMAND",
                name="Минимальный контрактный объём продаж в месяц",
                scope="sum_across_slices_per_period",
                operator=">=",
                rhs=110.0,
                coefficients={"SALES": 1.0},
            ),
        ],
        cell_overrides={
            # Higher sales price & seasonal demand peak in M4-M6
            "OBJ|SALES|Сыр Гауда|Центр": 94.0,
            "UB|SALES|Сыр Гауда|Центр": 115.0,
        },
    )

    # 2. Treasury Rolling Cash Calendar (2 Entities x 6 Months)
    treasury = HypercubeModel(
        id="cube_bdds_cash_6m",
        name="Казначейство: Скользящий платёжный календарь БДДС (Юрлица × 6 мес)",
        description=(
            "Минимизация процентов по кредитной линии при жёстком неснижаемом остатке кэша CASH[t] = CASH[t-1] + NET_CF + CREDIT - REPAY."
        ),
        sense="minimize",
        periods=["М1", "М2", "М3", "М4", "М5", "М6"],
        dimensions=[
            DimensionSpec(id="ENTITY", name="Юрлицо", members=["Торговый Дом", "Производство"]),
        ],
        measures=[
            CubeMeasureSpec(
                id="NET_OCF",
                name="Операционный денежный поток",
                kind="parameter",
                unit="млн ₽",
                default_value=8.0,
            ),
            CubeMeasureSpec(
                id="CREDIT",
                name="Выборка кредитной линии",
                kind="decision",
                unit="млн ₽",
                lower_bound=0.0,
                upper_bound=50.0,
                obj_coeff=0.018,
            ),
            CubeMeasureSpec(
                id="CASH",
                name="Денежный остаток на конец периода",
                kind="rolling_stock",
                unit="млн ₽",
                lower_bound=5.0,
                upper_bound=200.0,
                obj_coeff=-0.004,
                inflow_measure="CREDIT",
                extra_terms={"NET_OCF": 1.0},
                initial_stock={"Торговый Дом": 12.0, "Производство": 6.0},
            ),
            CubeMeasureSpec(
                id="NET_FIN",
                name="Чистый процентный эффект",
                kind="formula",
                unit="млн ₽",
                formula_expr="CASH * 0.004 - CREDIT * 0.018",
            ),
        ],
        constraints=[
            CubeRuleConstraint(
                id="LIQUIDITY_COVER",
                name="Совокупная ликвидность холдинга >= 18 млн ₽",
                scope="sum_across_slices_per_period",
                operator=">=",
                rhs=18.0,
                coefficients={"CASH": 1.0},
            ),
            CubeRuleConstraint(
                id="CASH_RESERVE",
                name="Неснижаемый остаток кэша на каждом юрлице >= 6 млн ₽",
                scope="per_slice_period",
                operator=">=",
                rhs=6.0,
                coefficients={"CASH": 1.0},
            ),
        ],
        cell_overrides={
            # Cash gap in Производство in M2 (-14 mln OCF) & M3 (-8 mln)
            "VAL|NET_OCF|Производство|М2": -14.0,
            "VAL|NET_OCF|Производство|М3": -8.0,
        },
    )

    return [sop, treasury]


class HypercubeViewportRequest(BaseModel):
    """Viewport slicing request over a sparse N-D hypercube (bypasses 50k dense limit)."""

    cube_id: str | None = None
    cube: HypercubeModel | None = None
    cells: list[HypercubeCellResult] = Field(default_factory=list)
    measure_id: str | None = None
    row_offset: int = Field(default=0, ge=0)
    row_limit: int = Field(default=50, ge=1, le=500)
    col_offset: int = Field(default=0, ge=0)
    col_limit: int = Field(default=30, ge=1, le=200)
    pivot: bool = False


class HypercubeViewportResponse(BaseModel):
    """2D viewport window extracted from a sparse N-D hypercube."""

    cube_name: str
    measure_id: str
    total_rows: int
    total_cols: int
    row_offset: int
    col_offset: int
    row_labels: list[str]
    col_labels: list[str]
    matrix: list[list[float]]
    storage_engine: str
    logical_cells_count: int
    active_cells_count: int
    runtime_ms: float


def slice_hypercube_viewport(
    cube: HypercubeModel,
    cells: list[HypercubeCellResult],
    req: HypercubeViewportRequest,
) -> HypercubeViewportResponse:
    """Extract a 2D viewport window using Rust SparseHypercube without materializing dense zeros."""
    import time

    t0 = time.perf_counter()
    if not cube.periods:
        raise DatasetValidationError("Гиперкуб должен содержать хотя бы 1 период")
    if not cube.measures:
        raise DatasetValidationError("Гиперкуб должен содержать хотя бы 1 показатель")

    measure_id = req.measure_id or cube.measures[0].id
    m_ids = [m.id for m in cube.measures]
    if measure_id not in m_ids:
        raise DatasetValidationError(f"Показатель '{measure_id}' не найден в гиперкубе")

    # Collect active slices without materializing full Cartesian product
    slice_seen: dict[str, int] = {}
    for c in cells:
        if c.slice_key not in slice_seen:
            slice_seen[c.slice_key] = len(slice_seen)
    for ov_key in cube.cell_overrides:
        parts = ov_key.split("|")
        if len(parts) == 4 and parts[0] == "VAL" and parts[2] not in slice_seen:
            slice_seen[parts[2]] = len(slice_seen)
    if not slice_seen:
        slice_seen["Итого"] = 0

    active_slices = list(slice_seen.keys())
    p_idx = {p: i for i, p in enumerate(cube.periods)}
    m_idx = {m: i for i, m in enumerate(m_ids)}

    # True logical cardinality across all declared dimensions * periods * measures
    if cube.dimensions:
        dim_prod = math.prod(max(len(d.members), 1) for d in cube.dimensions)
    else:
        dim_prod = max(len(active_slices), 1)
    logical_cells_count = dim_prod * len(cube.periods) * len(m_ids)

    n_s = max(len(active_slices), 1)
    n_p = max(len(cube.periods), 1)
    n_m = max(len(m_ids), 1)

    bulk_items: list[tuple[list[int], float]] = []
    for c in cells:
        si = slice_seen.get(c.slice_key)
        pi = p_idx.get(c.period)
        if si is None or pi is None:
            continue
        for mid, mv in c.values.items():
            mi = m_idx.get(mid)
            if mi is not None and abs(float(mv)) >= 1e-12:
                bulk_items.append(([si, pi, mi], float(mv)))

    for ov_key, ov_val in cube.cell_overrides.items():
        parts = ov_key.split("|")
        if len(parts) == 4 and parts[0] == "VAL":
            _, mid, sk, per = parts
            si = slice_seen.get(sk)
            pi = p_idx.get(per)
            mi = m_idx.get(mid)
            if si is not None and pi is not None and mi is not None and abs(float(ov_val)) >= 1e-12:
                bulk_items.append(([si, pi, mi], float(ov_val)))

    row_axis = 1 if req.pivot else 0
    col_axis = 0 if req.pivot else 1
    all_row_labels = cube.periods if req.pivot else active_slices
    all_col_labels = active_slices if req.pivot else cube.periods

    total_rows = len(all_row_labels)
    total_cols = len(all_col_labels)
    r_off = min(req.row_offset, max(total_rows - 1, 0))
    c_off = min(req.col_offset, max(total_cols - 1, 0))
    row_labels = all_row_labels[r_off : r_off + req.row_limit]
    col_labels = all_col_labels[c_off : c_off + req.col_limit]

    storage_engine = "python_dense"
    active_count = len(bulk_items)
    matrix: list[list[float]]

    try:
        from app.engine.native_core import RUST_AVAILABLE, create_sparse_hypercube

        if RUST_AVAILABLE:
            rc = create_sparse_hypercube([n_s, n_p, n_m])
            rc.bulk_set(bulk_items)
            active_count = int(rc.nnz())
            matrix = rc.slice_window(
                [(2, m_idx[measure_id])],
                row_axis,
                col_axis,
                r_off,
                req.row_limit,
                c_off,
                req.col_limit,
            )
            storage_engine = "rust_sparse"
        else:
            raise RuntimeError("fallback")
    except Exception:
        r_cnt = len(row_labels)
        c_cnt = len(col_labels)
        matrix = [[0.0] * c_cnt for _ in range(r_cnt)]
        target_mi = m_idx[measure_id]
        for coords, val in bulk_items:
            if coords[2] != target_mi:
                continue
            r = coords[row_axis]
            c = coords[col_axis]
            if r_off <= r < r_off + r_cnt and c_off <= c < c_off + c_cnt:
                matrix[r - r_off][c - c_off] = val

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return HypercubeViewportResponse(
        cube_name=cube.name,
        measure_id=measure_id,
        total_rows=total_rows,
        total_cols=total_cols,
        row_offset=r_off,
        col_offset=c_off,
        row_labels=row_labels,
        col_labels=col_labels,
        matrix=matrix,
        storage_engine=storage_engine,
        logical_cells_count=logical_cells_count,
        active_cells_count=active_count,
        runtime_ms=elapsed_ms,
    )
