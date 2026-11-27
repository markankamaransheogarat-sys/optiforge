"""Exact HiGHS LP/MILP + Nonlinear Hybrid Solver for Universal Business Models."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp, minimize

from app.domain.errors import DatasetValidationError
from app.universal.models import (
    InfeasibilityDiagnostic,
    UniversalConstraintResult,
    UniversalModel,
    UniversalSolveResult,
    UniversalVariableResult,
)
from app.universal.templates import list_universal_templates

__all__ = ["list_universal_templates", "solve_universal_model"]


def _diagnose_infeasibility(
    model: UniversalModel,
    A: np.ndarray,
) -> list[InfeasibilityDiagnostic]:
    """Run Elastic Relaxation LP (minimum slack sum) to pinpoint exact conflicting limits."""
    n_v = len(model.variables)
    n_c = len(model.constraints)
    if n_c == 0 or n_v == 0:
        return []

    c_el = np.concatenate([np.zeros(n_v, dtype=np.float64), np.ones(2 * n_c, dtype=np.float64)])
    bounds_el = [(v.lower_bound, v.upper_bound) for v in model.variables] + [(0.0, None)] * (
        2 * n_c
    )

    a_ub_rows, b_ub_vals = [], []
    a_eq_rows, b_eq_vals = [], []
    for ci, con in enumerate(model.constraints):
        s_pos = np.zeros(n_c, dtype=np.float64)
        s_neg = np.zeros(n_c, dtype=np.float64)
        if con.operator == "<=":
            s_pos[ci] = -1.0
            a_ub_rows.append(np.concatenate([A[ci], s_pos, s_neg]))
            b_ub_vals.append(con.rhs)
        elif con.operator == ">=":
            s_neg[ci] = -1.0
            a_ub_rows.append(np.concatenate([-A[ci], s_pos, s_neg]))
            b_ub_vals.append(-con.rhs)
        else:
            s_pos[ci] = -1.0
            s_neg[ci] = 1.0
            a_eq_rows.append(np.concatenate([A[ci], s_pos, s_neg]))
            b_eq_vals.append(con.rhs)

    el_res = linprog(
        c=c_el,
        A_ub=np.vstack(a_ub_rows) if a_ub_rows else None,
        b_ub=np.array(b_ub_vals) if b_ub_vals else None,
        A_eq=np.vstack(a_eq_rows) if a_eq_rows else None,
        b_eq=np.array(b_eq_vals) if b_eq_vals else None,
        bounds=bounds_el,
        method="highs",
    )
    if not el_res.success or el_res.x is None:
        return []

    diags: list[InfeasibilityDiagnostic] = []
    s_p = el_res.x[n_v : n_v + n_c]
    s_n = el_res.x[n_v + n_c :]
    for ci, con in enumerate(model.constraints):
        gap = max(float(s_p[ci]), float(s_n[ci]))
        if gap > 1e-4:
            if con.operator == "<=":
                rec = f"Увеличьте лимит до {con.rhs + gap:,.2f} (не хватает +{gap:,.2f}) или снизьте нижние границы"
            elif con.operator == ">=":
                rec = f"Снизьте минимум до {con.rhs - gap:,.2f} (разрыв {gap:,.2f}) или расширьте мощности"
            else:
                direction = "+" if s_p[ci] >= s_n[ci] else "−"
                rec = f"Скорректируйте баланс на {direction}{gap:,.2f} (текущий RHS={con.rhs:,.2f})"
            diags.append(
                InfeasibilityDiagnostic(
                    constraint_id=con.id,
                    constraint_name=con.name,
                    operator=con.operator,
                    rhs=con.rhs,
                    shortage_amount=round(gap, 4),
                    recommendation=rec,
                )
            )
    diags.sort(key=lambda d: d.shortage_amount, reverse=True)
    return diags


def solve_universal_model(model: UniversalModel) -> UniversalSolveResult:
    """Solve linear, mixed-integer, or quadratic business optimization problems."""
    t0 = time.monotonic()
    n_v = len(model.variables)
    var_idx = {v.id: i for i, v in enumerate(model.variables)}
    if len(var_idx) != n_v:
        raise DatasetValidationError("Обнаружены дублирующиеся ID переменных")

    for con in model.constraints:
        for vid in con.coefficients:
            if vid not in var_idx:
                raise DatasetValidationError(
                    f"Ограничение '{con.id}' ссылается на неизвестную переменную '{vid}'"
                )

    sign = -1.0 if model.sense == "maximize" else 1.0
    c = np.array([sign * v.obj_coeff for v in model.variables], dtype=np.float64)
    q = np.array([sign * v.quad_coeff for v in model.variables], dtype=np.float64)
    lb = np.array([v.lower_bound for v in model.variables], dtype=np.float64)
    ub = np.array([v.upper_bound for v in model.variables], dtype=np.float64)
    integrality = np.array(
        [0 if v.var_type == "continuous" else 1 for v in model.variables], dtype=np.int8
    )

    has_integer = bool(np.any(integrality > 0))
    has_quad = bool(np.any(np.abs(q) > 1e-12))

    # Build A matrix and bounds for LinearConstraint
    n_c = len(model.constraints)
    A = np.zeros((n_c, n_v), dtype=np.float64)
    c_lb = np.full(n_c, -np.inf, dtype=np.float64)
    c_ub = np.full(n_c, np.inf, dtype=np.float64)

    for ci, con in enumerate(model.constraints):
        for vid, coef in con.coefficients.items():
            A[ci, var_idx[vid]] = coef
        if con.operator == "<=":
            c_ub[ci] = con.rhs
        elif con.operator == ">=":
            c_lb[ci] = con.rhs
        else:
            c_lb[ci] = con.rhs
            c_ub[ci] = con.rhs

    shadow_prices: list[float | None] = [None] * n_c
    status = "OPTIMAL"
    engine_name = "HiGHS-LP"
    x_sol: np.ndarray | None = None

    if not has_quad and not has_integer:
        # Pure LP via HiGHS -> exact global optimum + exact dual shadow prices!
        A_ub_rows, b_ub_vals = [], []
        A_eq_rows, b_eq_vals = [], []
        ineq_map: list[tuple[int, float]] = []  # (con_idx, sign_flip)
        eq_map: list[int] = []

        for ci, con in enumerate(model.constraints):
            if con.operator == "<=":
                A_ub_rows.append(A[ci])
                b_ub_vals.append(con.rhs)
                ineq_map.append((ci, 1.0))
            elif con.operator == ">=":
                A_ub_rows.append(-A[ci])
                b_ub_vals.append(-con.rhs)
                ineq_map.append((ci, -1.0))
            else:
                A_eq_rows.append(A[ci])
                b_eq_vals.append(con.rhs)
                eq_map.append(ci)

        res = linprog(
            c=c,
            A_ub=np.vstack(A_ub_rows) if A_ub_rows else None,
            b_ub=np.array(b_ub_vals) if b_ub_vals else None,
            A_eq=np.vstack(A_eq_rows) if A_eq_rows else None,
            b_eq=np.array(b_eq_vals) if b_eq_vals else None,
            bounds=[(v.lower_bound, v.upper_bound) for v in model.variables],
            method="highs",
        )
        if not res.success or res.x is None:
            status = "INFEASIBLE"
        else:
            x_sol = res.x
            if (
                hasattr(res, "ineqlin")
                and res.ineqlin is not None
                and res.ineqlin.marginals is not None
            ):
                for pos, (ci, flip) in enumerate(ineq_map):
                    # Convert dual back to original sense (how much objective improves per +1 RHS)
                    raw_m = float(res.ineqlin.marginals[pos])
                    shadow_prices[ci] = round(raw_m * flip * sign, 4)
            if hasattr(res, "eqlin") and res.eqlin is not None and res.eqlin.marginals is not None:
                for pos, ci in enumerate(eq_map):
                    raw_m = float(res.eqlin.marginals[pos])
                    shadow_prices[ci] = round(raw_m * sign, 4)

    elif not has_quad and has_integer:
        # Exact MILP via HiGHS Branch-and-Cut
        engine_name = "HiGHS-MILP"
        lin_cons = LinearConstraint(A, c_lb, c_ub) if n_c > 0 else ()
        res = milp(
            c=c,
            integrality=integrality,
            bounds=Bounds(lb, ub),
            constraints=lin_cons,
            options={"time_limit": 5.0},
        )
        if not res.success or res.x is None:
            status = "INFEASIBLE"
        else:
            x_sol = res.x
            # Compute LP-relaxation duals as approximate marginal guidance for MILP bottlenecks
            if n_c > 0:
                a_ub, b_ub, a_eq, b_eq, i_map, e_map = [], [], [], [], [], []
                for ci, con in enumerate(model.constraints):
                    if con.operator == "<=":
                        a_ub.append(A[ci])
                        b_ub.append(con.rhs)
                        i_map.append((ci, 1.0))
                    elif con.operator == ">=":
                        a_ub.append(-A[ci])
                        b_ub.append(-con.rhs)
                        i_map.append((ci, -1.0))
                    else:
                        a_eq.append(A[ci])
                        b_eq.append(con.rhs)
                        e_map.append(ci)
                lp_rel = linprog(
                    c=c,
                    A_ub=np.vstack(a_ub) if a_ub else None,
                    b_ub=np.array(b_ub) if b_ub else None,
                    A_eq=np.vstack(a_eq) if a_eq else None,
                    b_eq=np.array(b_eq) if b_eq else None,
                    bounds=[(v.lower_bound, v.upper_bound) for v in model.variables],
                    method="highs",
                )
                if lp_rel.success:
                    if (
                        hasattr(lp_rel, "ineqlin")
                        and lp_rel.ineqlin
                        and lp_rel.ineqlin.marginals is not None
                    ):
                        for pos, (ci, flip) in enumerate(i_map):
                            shadow_prices[ci] = round(
                                float(lp_rel.ineqlin.marginals[pos]) * flip * sign, 4
                            )
                    if (
                        hasattr(lp_rel, "eqlin")
                        and lp_rel.eqlin
                        and lp_rel.eqlin.marginals is not None
                    ):
                        for pos, ci in enumerate(e_map):
                            shadow_prices[ci] = round(float(lp_rel.eqlin.marginals[pos]) * sign, 4)

    else:
        # Nonlinear quadratic objective via multi-start SLSQP + feasibility filtering
        engine_name = "SciPy-SLSQP (Nonlinear)"
        hi_cap = np.minimum(ub, lb + 250.0)
        starts = [
            np.clip((lb + hi_cap) * 0.5, lb, ub),
            np.clip(lb + (hi_cap - lb) * 0.15, lb, ub),
            np.clip(lb + (hi_cap - lb) * 0.85, lb, ub),
            np.clip(lb, lb, ub),
        ]
        cons_list = []
        for ci, con in enumerate(model.constraints):
            row_a = A[ci]
            rhs_val = con.rhs
            if con.operator == "<=":
                cons_list.append(
                    {"type": "ineq", "fun": lambda x, a=row_a, r=rhs_val: r - float(a @ x)}
                )
            elif con.operator == ">=":
                cons_list.append(
                    {"type": "ineq", "fun": lambda x, a=row_a, r=rhs_val: float(a @ x) - r}
                )
            else:
                cons_list.append(
                    {"type": "eq", "fun": lambda x, a=row_a, r=rhs_val: float(a @ x) - r}
                )

        best_cand: np.ndarray | None = None
        best_val = float("inf")
        best_success = False
        bounds_list = list(zip(lb, ub, strict=True))

        def _obj_fn(x: np.ndarray) -> float:
            return float(c @ x + q @ (x**2))

        for x0 in starts:
            cand_res = minimize(
                _obj_fn,
                x0,
                method="SLSQP",
                bounds=bounds_list,
                constraints=cons_list,
                options={"maxiter": 400, "ftol": 1e-8},
            )
            if cand_res.x is None:
                continue
            x_cand = np.clip(cand_res.x, lb, ub)
            if has_integer:
                for i, flag in enumerate(integrality):
                    if flag:
                        x_cand[i] = round(float(x_cand[i]))
            feasible = True
            if n_c > 0:
                lhs_vals = A @ x_cand
                for ci in range(n_c):
                    if lhs_vals[ci] < c_lb[ci] - 1e-3 or lhs_vals[ci] > c_ub[ci] + 1e-3:
                        feasible = False
                        break
            if feasible:
                val = _obj_fn(x_cand)
                if best_cand is None or val < best_val:
                    best_cand = x_cand
                    best_val = val
                    best_success = bool(cand_res.success)

        if best_cand is None:
            status = "INFEASIBLE"
        else:
            x_sol = best_cand
            if not best_success:
                status = "FEASIBLE"

    now_iso = datetime.now(UTC).isoformat()

    if x_sol is None or status == "INFEASIBLE":
        diags = _diagnose_infeasibility(model, A)
        inf_insights = (
            [
                f"Конфликт «{d.constraint_name}»: разрыв {d.shortage_amount:g} — {d.recommendation}"
                for d in diags[:5]
            ]
            if diags
            else [
                "Решения не существует: проверьте противоречивые ограничения (или нижние > верхних границ)."
            ]
        )
        return UniversalSolveResult(
            model_id=model.id,
            model_name=model.name,
            domain_category=model.domain_category,
            version_tag=model.version_tag,
            status="INFEASIBLE",
            solver_engine=engine_name,
            sense=model.sense,
            objective_value=0.0,
            runtime_sec=round(time.monotonic() - t0, 4),
            variables=[],
            constraints=[],
            bottleneck_insights=inf_insights,
            infeasibility_diagnostics=diags,
            solved_at=now_iso,
        )

    obj_val = 0.0
    var_results: list[UniversalVariableResult] = []
    for i, v in enumerate(model.variables):
        val = float(x_sol[i])
        if v.var_type != "continuous":
            val = float(round(val))
        contrib = v.obj_coeff * val + v.quad_coeff * (val**2)
        obj_val += contrib
        if abs(val - v.lower_bound) <= 1e-5:
            b_stat = "AT_LOWER"
        elif abs(val - v.upper_bound) <= 1e-5:
            b_stat = "AT_UPPER"
        else:
            b_stat = "INTERIOR"
        var_results.append(
            UniversalVariableResult(
                id=v.id,
                name=v.name,
                var_type=v.var_type,
                unit=v.unit,
                value=round(val, 4),
                lower_bound=v.lower_bound,
                upper_bound=v.upper_bound,
                obj_coeff=v.obj_coeff,
                contribution=round(contrib, 2),
                bound_status=b_stat,
            )
        )

    con_results: list[UniversalConstraintResult] = []
    insights: list[str] = []
    for ci, con in enumerate(model.constraints):
        lhs = float(A[ci] @ x_sol)
        slack = abs(con.rhs - lhs)
        util = (
            min(100.0, max(0.0, (lhs / con.rhs) * 100.0))
            if abs(con.rhs) > 1e-9
            else (100.0 if slack < 1e-4 else 0.0)
        )
        is_binding = slack <= 1e-4 * max(abs(con.rhs), 1.0)
        sp = shadow_prices[ci]
        con_results.append(
            UniversalConstraintResult(
                id=con.id,
                name=con.name,
                lhs=round(lhs, 4),
                operator=con.operator,
                rhs=con.rhs,
                slack=round(slack, 4),
                utilization_pct=round(util, 2),
                is_binding=is_binding,
                shadow_price=sp,
            )
        )
        if is_binding:
            sp_txt = (
                f" — маржинальная ценность +1 ед. = {sp:+.4f}"
                if sp is not None and abs(sp) > 1e-6
                else ""
            )
            insights.append(
                f"Узкое место: «{con.name}» ({lhs:.2f} {con.operator} {con.rhs:.2f}){sp_txt}"
            )

    if not insights:
        insights.append(
            "Все ресурсные ограничения имеют запас (узкие места лежат на границах переменных)."
        )

    return UniversalSolveResult(
        model_id=model.id,
        model_name=model.name,
        domain_category=model.domain_category,
        version_tag=model.version_tag,
        status=status,  # type: ignore[arg-type]
        solver_engine=engine_name,
        sense=model.sense,
        objective_value=round(obj_val, 2),
        runtime_sec=round(time.monotonic() - t0, 4),
        variables=var_results,
        constraints=con_results,
        bottleneck_insights=insights,
        solved_at=now_iso,
    )
