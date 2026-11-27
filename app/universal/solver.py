"""Exact HiGHS LP/MILP + Nonlinear Hybrid Solver for Universal Business Models."""

from __future__ import annotations

import time

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp, minimize

from app.domain.errors import DatasetValidationError
from app.universal.models import (
    BusinessConstraint,
    DecisionVariable,
    UniversalConstraintResult,
    UniversalModel,
    UniversalSolveResult,
    UniversalVariableResult,
)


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

    else:
        # Nonlinear quadratic objective via multi-start SLSQP + integer rounding polish
        engine_name = "SciPy-SLSQP (Nonlinear)"
        x0 = np.clip((lb + np.minimum(ub, lb + 100.0)) * 0.5, lb, ub)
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

        res = minimize(
            lambda x: float(c @ x + q @ (x**2)),
            x0,
            method="SLSQP",
            bounds=list(zip(lb, ub, strict=True)),
            constraints=cons_list,
            options={"maxiter": 400, "ftol": 1e-8},
        )
        if res.x is None:
            status = "INFEASIBLE"
        else:
            x_cand = np.clip(res.x, lb, ub)
            if has_integer:
                for i, flag in enumerate(integrality):
                    if flag:
                        x_cand[i] = round(float(x_cand[i]))
            x_sol = x_cand
            # Verify constraint feasibility
            if n_c > 0:
                lhs_vals = A @ x_sol
                for ci in range(n_c):
                    if lhs_vals[ci] < c_lb[ci] - 1e-3 or lhs_vals[ci] > c_ub[ci] + 1e-3:
                        status = "INFEASIBLE"
                        break
            if status != "INFEASIBLE" and not res.success:
                status = "FEASIBLE"

    if x_sol is None or status == "INFEASIBLE":
        return UniversalSolveResult(
            model_name=model.name,
            status="INFEASIBLE",
            solver_engine=engine_name,
            sense=model.sense,
            objective_value=0.0,
            runtime_sec=round(time.monotonic() - t0, 4),
            variables=[],
            constraints=[],
            bottleneck_insights=[
                "Решения не существует: проверьте противоречивые ограничения (например, минимум спроса превышает доступный лимит)."
            ],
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
            min(100.0, (lhs / con.rhs) * 100.0)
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
        model_name=model.name,
        status=status,  # type: ignore[arg-type]
        solver_engine=engine_name,
        sense=model.sense,
        objective_value=round(obj_val, 2),
        runtime_sec=round(time.monotonic() - t0, 4),
        variables=var_results,
        constraints=con_results,
        bottleneck_insights=insights,
    )


def list_universal_templates() -> list[UniversalModel]:
    """Optional reference business models (Banking Portfolio & Logistics Mix)."""
    bank_model = UniversalModel(
        id="univ-bank-portfolio",
        name="Банк: Оптимальный кредитно-инвестиционный портфель (100 млн ₽)",
        description=(
            "Максимизация чистого процентного дохода банка при жёстких нормативах ЦБ "
            "(ликвидность, риск RWA, лимиты концентрации и спрос по сегментам)."
        ),
        sense="maximize",
        variables=[
            DecisionVariable(
                id="CORP",
                name="Корпоративные кредиты (млн ₽)",
                var_type="continuous",
                lower_bound=15,
                upper_bound=45,
                obj_coeff=0.185,
            ),
            DecisionVariable(
                id="MORT",
                name="Ипотека с господдержкой (млн ₽)",
                var_type="continuous",
                lower_bound=10,
                upper_bound=40,
                obj_coeff=0.142,
            ),
            DecisionVariable(
                id="SME",
                name="Кредитование МСБ (млн ₽)",
                var_type="continuous",
                lower_bound=5,
                upper_bound=25,
                obj_coeff=0.225,
            ),
            DecisionVariable(
                id="FACT",
                name="Факторинг цепочек поставок (млн ₽)",
                var_type="continuous",
                lower_bound=0,
                upper_bound=20,
                obj_coeff=0.205,
            ),
            DecisionVariable(
                id="OFZ",
                name="Гособлигации ОФЗ (млн ₽)",
                var_type="continuous",
                lower_bound=10,
                upper_bound=50,
                obj_coeff=0.115,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="C_CAP",
                name="Совокупный капитал к размещению (<= 100 млн ₽)",
                operator="<=",
                rhs=100.0,
                coefficients={"CORP": 1, "MORT": 1, "SME": 1, "FACT": 1, "OFZ": 1},
            ),
            BusinessConstraint(
                id="C_RWA",
                name="Лимит взвешенного риска RWA (<= 72)",
                operator="<=",
                rhs=72.0,
                coefficients={"CORP": 0.85, "MORT": 0.5, "SME": 1.15, "FACT": 0.9, "OFZ": 0.0},
            ),
            BusinessConstraint(
                id="C_LIQ",
                name="Обязательная ликвидность в ОФЗ (>= 20% портфеля)",
                operator=">=",
                rhs=20.0,
                coefficients={"OFZ": 1},
            ),
            BusinessConstraint(
                id="C_RISK_CAP",
                name="Доля высокодоходного МСБ + Факторинг (<= 35 млн ₽)",
                operator="<=",
                rhs=35.0,
                coefficients={"SME": 1, "FACT": 1},
            ),
        ],
    )

    procurement_mix = UniversalModel(
        id="univ-logistics-mix",
        name="Агрохолдинг: Закупки у 4 поставщиков + Склад скоропорта",
        description="Минимизация затрат на закупку сырья и доставку (включая целые рейсы фур) при жёстком спросе и лимите холодильника.",
        sense="minimize",
        variables=[
            DecisionVariable(
                id="SUP_A_TON",
                name="Закупка у Поставщика А (т)",
                var_type="continuous",
                lower_bound=0,
                upper_bound=120,
                obj_coeff=42000,
            ),
            DecisionVariable(
                id="SUP_A_TRUCK",
                name="Рейсы Поставщика А (0/1)",
                var_type="binary",
                obj_coeff=18000,
            ),
            DecisionVariable(
                id="SUP_B_TON",
                name="Закупка у Поставщика Б (т)",
                var_type="continuous",
                lower_bound=0,
                upper_bound=90,
                obj_coeff=39500,
            ),
            DecisionVariable(
                id="SUP_B_TRUCK",
                name="Рейсы Поставщика Б (0/1)",
                var_type="binary",
                obj_coeff=32000,
            ),
            DecisionVariable(
                id="SUP_C_TON",
                name="Срочный поставщик В (т)",
                var_type="continuous",
                lower_bound=0,
                upper_bound=60,
                obj_coeff=48000,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="DEMAND",
                name="Потребность производства (>= 150 т)",
                operator=">=",
                rhs=150.0,
                coefficients={"SUP_A_TON": 1, "SUP_B_TON": 1, "SUP_C_TON": 1},
            ),
            BusinessConstraint(
                id="COLD_CAP",
                name="Вместимость холодильника (<= 175 т)",
                operator="<=",
                rhs=175.0,
                coefficients={"SUP_A_TON": 1, "SUP_B_TON": 1, "SUP_C_TON": 1},
            ),
            BusinessConstraint(
                id="LINK_A",
                name="Привязка объёма А к запуску фуры (<= 0)",
                operator="<=",
                rhs=0.0,
                coefficients={"SUP_A_TON": 1, "SUP_A_TRUCK": -120},
            ),
            BusinessConstraint(
                id="LINK_B",
                name="Привязка объёма Б к запуску фуры (<= 0)",
                operator="<=",
                rhs=0.0,
                coefficients={"SUP_B_TON": 1, "SUP_B_TRUCK": -90},
            ),
        ],
    )
    return [bank_model, procurement_mix]
