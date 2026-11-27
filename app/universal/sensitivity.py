"""Tornado parameter sensitivity & ±pct swing analyzer for Universal Business Models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.universal.models import UniversalModel
from app.universal.solver import solve_universal_model


class SensitivityDriver(BaseModel):
    """Single perturbed constraint or objective driver in the Tornado ranking."""

    target_id: str
    target_kind: Literal["constraint", "objective"]
    name: str
    unit: str = ""
    base_param: float
    low_param: float
    high_param: float
    base_objective: float
    low_objective: float | None = None
    high_objective: float | None = None
    spread: float
    feasible_low: bool
    feasible_high: bool


class SensitivityRequest(BaseModel):
    """Request payload for Tornado sensitivity sweep."""

    model: UniversalModel
    pct_swing: float = Field(default=20.0, gt=0.0, le=90.0)
    top_n: int = Field(default=8, ge=1, le=30)


class SensitivityResponse(BaseModel):
    """Ranked Tornado sensitivity response."""

    model_name: str
    sense: Literal["maximize", "minimize"]
    pct_swing: float
    base_status: str
    base_objective: float
    drivers: list[SensitivityDriver] = Field(default_factory=list)


def _solve_scalar(model: UniversalModel) -> tuple[bool, float | None]:
    res = solve_universal_model(model)
    if res.status in {"OPTIMAL", "FEASIBLE"}:
        return True, round(float(res.objective_value), 4)
    return False, None


def _compute_spread(base_obj: float, low_obj: float | None, high_obj: float | None) -> float:
    vals = [v for v in (low_obj, high_obj, base_obj) if v is not None]
    if len(vals) <= 1:
        return 0.0
    return round(max(vals) - min(vals), 4)


def analyze_universal_sensitivity(req: SensitivityRequest) -> SensitivityResponse:
    """Perturb constraint RHS limits and objective weights ±pct_swing% and rank drivers."""
    base_res = solve_universal_model(req.model)
    if base_res.status not in {"OPTIMAL", "FEASIBLE"}:
        return SensitivityResponse(
            model_name=req.model.name,
            sense=req.model.sense,
            pct_swing=req.pct_swing,
            base_status=base_res.status,
            base_objective=round(float(base_res.objective_value), 4),
            drivers=[],
        )

    base_obj = round(float(base_res.objective_value), 4)
    ratio = req.pct_swing / 100.0
    drivers: list[SensitivityDriver] = []

    # 1. Perturb every inequality/equality constraint RHS limit
    for idx, con in enumerate(req.model.constraints):
        delta = abs(con.rhs) * ratio if abs(con.rhs) > 1e-6 else 1.0
        low_rhs = round(con.rhs - delta, 6)
        high_rhs = round(con.rhs + delta, 6)

        cons_low = [
            c.model_copy(update={"rhs": low_rhs}) if i == idx else c
            for i, c in enumerate(req.model.constraints)
        ]
        cons_high = [
            c.model_copy(update={"rhs": high_rhs}) if i == idx else c
            for i, c in enumerate(req.model.constraints)
        ]

        feas_lo, obj_lo = _solve_scalar(req.model.model_copy(update={"constraints": cons_low}))
        feas_hi, obj_hi = _solve_scalar(req.model.model_copy(update={"constraints": cons_high}))
        spread = _compute_spread(base_obj, obj_lo, obj_hi)

        if spread > 1e-6 or not feas_lo or not feas_hi:
            drivers.append(
                SensitivityDriver(
                    target_id=con.id,
                    target_kind="constraint",
                    name=f"Лимит: {con.name}",
                    unit=con.unit,
                    base_param=round(con.rhs, 4),
                    low_param=round(low_rhs, 4),
                    high_param=round(high_rhs, 4),
                    base_objective=base_obj,
                    low_objective=obj_lo,
                    high_objective=obj_hi,
                    spread=spread,
                    feasible_low=feas_lo,
                    feasible_high=feas_hi,
                )
            )

    # 2. Perturb non-zero linear objective weights
    for idx, var in enumerate(req.model.variables):
        if abs(var.obj_coeff) <= 1e-6:
            continue
        delta = abs(var.obj_coeff) * ratio
        low_c = round(var.obj_coeff - delta, 6)
        high_c = round(var.obj_coeff + delta, 6)

        vars_low = [
            v.model_copy(update={"obj_coeff": low_c}) if i == idx else v
            for i, v in enumerate(req.model.variables)
        ]
        vars_high = [
            v.model_copy(update={"obj_coeff": high_c}) if i == idx else v
            for i, v in enumerate(req.model.variables)
        ]

        feas_lo, obj_lo = _solve_scalar(req.model.model_copy(update={"variables": vars_low}))
        feas_hi, obj_hi = _solve_scalar(req.model.model_copy(update={"variables": vars_high}))
        spread = _compute_spread(base_obj, obj_lo, obj_hi)

        if spread > 1e-6:
            drivers.append(
                SensitivityDriver(
                    target_id=var.id,
                    target_kind="objective",
                    name=f"Ставка/Маржа: {var.name}",
                    unit=var.unit,
                    base_param=round(var.obj_coeff, 4),
                    low_param=round(low_c, 4),
                    high_param=round(high_c, 4),
                    base_objective=base_obj,
                    low_objective=obj_lo,
                    high_objective=obj_hi,
                    spread=spread,
                    feasible_low=feas_lo,
                    feasible_high=feas_hi,
                )
            )

    drivers.sort(key=lambda d: (d.spread, not (d.feasible_low and d.feasible_high)), reverse=True)
    return SensitivityResponse(
        model_name=req.model.name,
        sense=req.model.sense,
        pct_swing=req.pct_swing,
        base_status=base_res.status,
        base_objective=base_obj,
        drivers=drivers[: req.top_n],
    )
