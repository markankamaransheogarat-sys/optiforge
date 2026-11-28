"""Plan-vs-Fact Variance Attribution & Bridge Engine for Universal Models & Hypercubes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.universal.hypercube import HypercubeModel, compile_and_solve_hypercube
from app.universal.models import UniversalModel
from app.universal.solver import solve_universal_model


class VarianceItem(BaseModel):
    """Single variable or cell variance decomposition between Plan and Actual/Target."""

    id: str
    name: str
    unit: str = ""
    plan_value: float
    actual_value: float
    delta: float
    delta_pct: float | None = None
    plan_coeff: float
    actual_coeff: float
    volume_effect: float
    rate_effect: float
    mix_effect: float
    total_impact: float
    polarity: Literal["favorable", "adverse", "neutral"]


class VarianceRequest(BaseModel):
    """Compare two UniversalModels (Plan vs Actual/Stress) with full driver attribution."""

    plan_model: UniversalModel
    actual_model: UniversalModel


class VarianceResponse(BaseModel):
    """Exact additive Plan-vs-Actual Variance Bridge."""

    plan_name: str
    actual_name: str
    sense: Literal["maximize", "minimize"]
    plan_status: str
    actual_status: str
    plan_objective: float
    actual_objective: float
    total_delta: float
    total_delta_pct: float | None = None
    volume_effect_sum: float
    rate_effect_sum: float
    mix_effect_sum: float
    items: list[VarianceItem] = Field(default_factory=list)
    executive_summary: str


class HypercubeVarianceRequest(BaseModel):
    """Compare two HypercubeModels (e.g. План vs Факт) across all slice x period cells."""

    plan_cube: HypercubeModel
    actual_cube: HypercubeModel
    measure_id: str | None = None


class HypercubeVarianceCell(BaseModel):
    """Cell-level Plan vs Actual deviation in a Hypercube."""

    slice_key: str
    period: str
    measure_id: str
    plan_value: float
    actual_value: float
    delta: float
    delta_pct: float | None = None


class HypercubeVarianceResponse(BaseModel):
    """Multi-dimensional Plan-vs-Fact Hypercube variance table."""

    plan_name: str
    actual_name: str
    plan_objective: float
    actual_objective: float
    total_delta: float
    measure_id: str
    cells: list[HypercubeVarianceCell] = Field(default_factory=list)


def _polarity(impact: float, sense: str) -> Literal["favorable", "adverse", "neutral"]:
    if abs(impact) <= 1e-6:
        return "neutral"
    is_good = impact > 0 if sense == "maximize" else impact < 0
    return "favorable" if is_good else "adverse"


def compute_universal_variance(req: VarianceRequest) -> VarianceResponse:
    """Solve both Plan & Actual models and compute exact Volume / Rate / Mix bridge."""
    res_p = solve_universal_model(req.plan_model)
    res_a = solve_universal_model(req.actual_model)

    plan_vars = {v.id: v for v in res_p.variables}
    actual_vars = {v.id: v for v in res_a.variables}
    all_ids = list(dict.fromkeys([*plan_vars.keys(), *actual_vars.keys()]))

    items: list[VarianceItem] = []
    vol_sum = 0.0
    rate_sum = 0.0
    mix_sum = 0.0

    for vid in all_ids:
        vp = plan_vars.get(vid)
        va = actual_vars.get(vid)
        pv = vp.value if vp else 0.0
        av = va.value if va else 0.0
        pc = vp.obj_coeff if vp else 0.0
        ac = va.obj_coeff if va else 0.0

        dv = av - pv
        dc = ac - pc
        vol_eff = round(dv * pc, 4)
        rate_eff = round(pv * dc, 4)
        mix_eff = round(dv * dc, 4)
        impact = round(av * ac - pv * pc, 4)

        vol_sum += vol_eff
        rate_sum += rate_eff
        mix_sum += mix_eff

        delta_pct = round((dv / abs(pv)) * 100.0, 2) if abs(pv) > 1e-9 else None
        name = (va or vp).name if (va or vp) else vid
        unit = (va or vp).unit if (va or vp) else ""

        items.append(
            VarianceItem(
                id=vid,
                name=name,
                unit=unit,
                plan_value=round(pv, 4),
                actual_value=round(av, 4),
                delta=round(dv, 4),
                delta_pct=delta_pct,
                plan_coeff=round(pc, 4),
                actual_coeff=round(ac, 4),
                volume_effect=vol_eff,
                rate_effect=rate_eff,
                mix_effect=mix_eff,
                total_impact=impact,
                polarity=_polarity(impact, req.plan_model.sense),
            )
        )

    items.sort(key=lambda x: abs(x.total_impact), reverse=True)
    p_obj = round(float(res_p.objective_value), 4)
    a_obj = round(float(res_a.objective_value), 4)
    tot_delta = round(a_obj - p_obj, 4)
    tot_pct = round((tot_delta / abs(p_obj)) * 100.0, 2) if abs(p_obj) > 1e-9 else None

    top_drv = items[0] if items else None
    summary = (
        f"План={p_obj:,.2f} -> Факт/Стресс={a_obj:,.2f} (Δ={tot_delta:+,.2f}). "
        f"Фактор объёма: {vol_sum:+,.2f} | Фактор маржи/ставки: {rate_sum:+,.2f}."
    )
    if top_drv and abs(top_drv.total_impact) > 1e-4:
        summary += f" Главный драйвер отклонения: «{top_drv.name}» ({top_drv.total_impact:+,.2f})."

    return VarianceResponse(
        plan_name=req.plan_model.name,
        actual_name=req.actual_model.name,
        sense=req.plan_model.sense,
        plan_status=res_p.status,
        actual_status=res_a.status,
        plan_objective=p_obj,
        actual_objective=a_obj,
        total_delta=tot_delta,
        total_delta_pct=tot_pct,
        volume_effect_sum=round(vol_sum, 4),
        rate_effect_sum=round(rate_sum, 4),
        mix_effect_sum=round(mix_sum, 4),
        items=items,
        executive_summary=summary,
    )


def compute_hypercube_variance(req: HypercubeVarianceRequest) -> HypercubeVarianceResponse:
    """Solve Plan & Actual Hypercubes and report cell-level deltas for target measure."""
    rp = compile_and_solve_hypercube(req.plan_cube)
    ra = compile_and_solve_hypercube(req.actual_cube)

    target_m = req.measure_id or req.plan_cube.measures[0].id
    p_map = {(c.slice_key, c.period): float(c.values.get(target_m, 0.0)) for c in rp.cells}
    a_map = {(c.slice_key, c.period): float(c.values.get(target_m, 0.0)) for c in ra.cells}
    keys = list(dict.fromkeys([*p_map.keys(), *a_map.keys()]))

    cells: list[HypercubeVarianceCell] = []
    for sk, per in keys:
        pv = p_map.get((sk, per), 0.0)
        av = a_map.get((sk, per), 0.0)
        dv = round(av - pv, 4)
        dpct = round((dv / abs(pv)) * 100.0, 2) if abs(pv) > 1e-9 else None
        cells.append(
            HypercubeVarianceCell(
                slice_key=sk,
                period=per,
                measure_id=target_m,
                plan_value=round(pv, 4),
                actual_value=round(av, 4),
                delta=dv,
                delta_pct=dpct,
            )
        )

    p_obj = round(float(rp.objective_value), 4)
    a_obj = round(float(ra.objective_value), 4)
    return HypercubeVarianceResponse(
        plan_name=req.plan_cube.name,
        actual_name=req.actual_cube.name,
        plan_objective=p_obj,
        actual_objective=a_obj,
        total_delta=round(a_obj - p_obj, 4),
        measure_id=target_m,
        cells=cells,
    )
