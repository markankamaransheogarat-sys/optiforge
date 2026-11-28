"""Stochastic Business Monte Carlo Risk & Earnings-at-Risk (EaR / VaR 95%) Engine."""

from __future__ import annotations

import math
import random
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from app.universal.models import UniversalModel
from app.universal.solver import solve_universal_model


class BusinessMonteCarloRequest(BaseModel):
    """Stochastic simulation configuration across constraint limits & objective rates."""

    model: UniversalModel
    simulations: int = Field(default=60, ge=10, le=200)
    rhs_volatility_pct: float = Field(default=12.0, ge=0.0, le=60.0)
    coeff_volatility_pct: float = Field(default=15.0, ge=0.0, le=60.0)
    seed: int = Field(default=42, ge=0, le=1_000_000)


class HistogramBin(BaseModel):
    """Single histogram bucket of simulated objective outcomes."""

    bin_start: float
    bin_end: float
    count: int


class BusinessMonteCarloResponse(BaseModel):
    """Aggregate stochastic VaR/EaR risk metrics across simulations."""

    model_name: str
    sense: Literal["maximize", "minimize"]
    simulations: int
    feasible_count: int
    infeasible_pct: float
    base_objective: float
    mean_objective: float
    std_objective: float
    p5_objective: float
    p50_median: float
    p95_objective: float
    histogram: list[HistogramBin] = Field(default_factory=list)
    risk_verdict: str


def run_business_monte_carlo(req: BusinessMonteCarloRequest) -> BusinessMonteCarloResponse:
    """Perturb RHS bounds & objective weights across N trials via HiGHS LP/MILP."""
    base_res = solve_universal_model(req.model)
    base_obj = round(float(base_res.objective_value), 4)

    rng = random.Random(req.seed)
    rhs_sigma = req.rhs_volatility_pct / 100.0 / 2.0  # ~95% trials within ±volatility_pct
    coeff_sigma = req.coeff_volatility_pct / 100.0 / 2.0

    outcomes: list[float] = []
    infeasible_runs = 0

    for _ in range(req.simulations):
        new_cons = []
        for c in req.model.constraints:
            if abs(c.rhs) > 1e-6 and rhs_sigma > 0:
                factor = max(0.15, rng.gauss(1.0, rhs_sigma))
                new_cons.append(c.model_copy(update={"rhs": round(c.rhs * factor, 6)}))
            else:
                new_cons.append(c)

        new_vars = []
        for v in req.model.variables:
            if abs(v.obj_coeff) > 1e-6 and coeff_sigma > 0:
                factor = rng.gauss(1.0, coeff_sigma)
                new_vars.append(v.model_copy(update={"obj_coeff": round(v.obj_coeff * factor, 6)}))
            else:
                new_vars.append(v)

        sim_m = req.model.model_copy(update={"variables": new_vars, "constraints": new_cons})
        sim_res = solve_universal_model(sim_m)
        if sim_res.status in {"OPTIMAL", "FEASIBLE"}:
            outcomes.append(float(sim_res.objective_value))
        else:
            infeasible_runs += 1

    feasible_cnt = len(outcomes)
    infeasible_pct = round((infeasible_runs / req.simulations) * 100.0, 1)

    if feasible_cnt == 0:
        return BusinessMonteCarloResponse(
            model_name=req.model.name,
            sense=req.model.sense,
            simulations=req.simulations,
            feasible_count=0,
            infeasible_pct=infeasible_pct,
            base_objective=base_obj,
            mean_objective=0.0,
            std_objective=0.0,
            p5_objective=0.0,
            p50_median=0.0,
            p95_objective=0.0,
            histogram=[],
            risk_verdict="Критический риск несовместности: ни один из случайных сценариев не сошёлся.",
        )

    arr = np.array(outcomes, dtype=np.float64)
    mean_v = round(float(np.mean(arr)), 4)
    std_v = round(float(np.std(arr)), 4)
    p5 = round(float(np.percentile(arr, 5)), 4)
    p50 = round(float(np.percentile(arr, 50)), 4)
    p95 = round(float(np.percentile(arr, 95)), 4)

    n_bins = min(8, max(3, int(math.sqrt(feasible_cnt))))
    counts, edges = np.histogram(arr, bins=n_bins)
    hist = [
        HistogramBin(
            bin_start=round(float(edges[i]), 2),
            bin_end=round(float(edges[i + 1]), 2),
            count=int(counts[i]),
        )
        for i in range(len(counts))
    ]

    worst_label = p5 if req.model.sense == "maximize" else p95
    verdict = (
        f"95%-стресс (VaR/EaR): {worst_label:,.2f} при базе {base_obj:,.2f} | "
        f"Риск срыва ограничений: {infeasible_pct:.1f}%."
    )
    return BusinessMonteCarloResponse(
        model_name=req.model.name,
        sense=req.model.sense,
        simulations=req.simulations,
        feasible_count=feasible_cnt,
        infeasible_pct=infeasible_pct,
        base_objective=base_obj,
        mean_objective=mean_v,
        std_objective=std_v,
        p5_objective=p5,
        p50_median=p50,
        p95_objective=p95,
        histogram=hist,
        risk_verdict=verdict,
    )
