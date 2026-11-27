"""HiGHS MILP optimal procurement & multi-supplier sourcing solver."""

from __future__ import annotations

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from app.domain.models import ProblemDataset, ProcurementOrder, ScheduledOperation


def solve_optimal_procurement(
    dataset: ProblemDataset,
    operations: list[ScheduledOperation],
) -> tuple[list[ProcurementOrder], float]:
    """Solve exact MILP per material across supplier offers (MOQ, lead time, cap, holding).

    Returns (procurement_orders, total_procurement_cost).
    """
    if not dataset.suppliers or not dataset.materials:
        return [], 0.0

    orders_out: list[ProcurementOrder] = []
    total_proc_cost = 0.0
    sups_by_mat: dict[str, list] = {}
    for sup in dataset.suppliers:
        sups_by_mat.setdefault(sup.material_id, []).append(sup)

    for mat in dataset.materials:
        sups = sups_by_mat.get(mat.id, [])
        if not sups:
            continue

        # Aggregate demand into discrete time points (supports legacy single material & multi-item BOM)
        demand_by_t: dict[float, float] = {}
        for op in operations:
            t_key = round(op.start_min, 2)
            if op.material_id == mat.id and op.material_qty > 0:
                demand_by_t[t_key] = demand_by_t.get(t_key, 0.0) + op.material_qty
            for req in op.bom_items:
                if req.material_id == mat.id and req.qty > 0:
                    demand_by_t[t_key] = demand_by_t.get(t_key, 0.0) + req.qty

        if not demand_by_t:
            continue

        # Time grid: t=0, scheduled replenishment, supplier lead times, and demand instants
        t_points_set = {0.0, *demand_by_t.keys()}
        if mat.replenishment_min is not None and mat.replenishment_qty > 0:
            t_points_set.add(round(mat.replenishment_min, 2))
        for sup in sups:
            t_points_set.add(round(sup.lead_time_min, 2))
        t_grid = sorted(t_points_set)
        n_t = len(t_grid)
        n_s = len(sups)

        # Decision vector layout:
        # [q_{s,t} (n_s * n_t), y_{s,t} binary (n_s * n_t), inv_{t} (n_t), shortage_{t} (n_t)]
        n_q = n_s * n_t
        n_y = n_s * n_t
        n_inv = n_t
        n_sh = n_t
        n_vars = n_q + n_y + n_inv + n_sh

        c = np.zeros(n_vars, dtype=np.float64)
        integrality = np.zeros(n_vars, dtype=np.int8)
        lb = np.zeros(n_vars, dtype=np.float64)
        ub = np.full(n_vars, np.inf, dtype=np.float64)

        def q_idx(s: int, t: int, _n_t: int = n_t) -> int:
            return s * _n_t + t

        def y_idx(s: int, t: int, _n_q: int = n_q, _n_t: int = n_t) -> int:
            return _n_q + s * _n_t + t

        def inv_idx(t: int, _off: int = n_q + n_y) -> int:
            return _off + t

        def sh_idx(t: int, _off: int = n_q + n_y + n_inv) -> int:
            return _off + t

        for s, sup in enumerate(sups):
            for t_i, t_val in enumerate(t_grid):
                qi = q_idx(s, t_i)
                yi = y_idx(s, t_i)
                integrality[yi] = 1
                ub[yi] = 1.0
                if t_val + 1e-6 < sup.lead_time_min:
                    # Cannot deliver before supplier lead time
                    ub[qi] = 0.0
                    ub[yi] = 0.0
                else:
                    ub[qi] = sup.max_order_qty
                c[qi] = sup.unit_price
                c[yi] = sup.fixed_delivery_cost

        for t_i in range(n_t):
            dt_hrs = ((t_grid[t_i + 1] - t_grid[t_i]) / 60.0) if t_i + 1 < n_t else 0.0
            c[inv_idx(t_i)] = mat.holding_cost_per_unit_hr * dt_hrs
            if mat.max_storage_capacity is not None:
                ub[inv_idx(t_i)] = mat.max_storage_capacity
            c[sh_idx(t_i)] = dataset.weights.stockout_penalty_per_unit

        rows_a: list[np.ndarray] = []
        row_lb: list[float] = []
        row_ub: list[float] = []

        # 1. Inventory balance at each time t_i:
        # inv[t] - inv[t-1] - sum_s q[s,t] - shortage[t] = init/replenish - demand[t]
        for t_i, t_val in enumerate(t_grid):
            row = np.zeros(n_vars, dtype=np.float64)
            row[inv_idx(t_i)] = 1.0
            if t_i > 0:
                row[inv_idx(t_i - 1)] = -1.0
            for s in range(n_s):
                row[q_idx(s, t_i)] = -1.0
            row[sh_idx(t_i)] = -1.0

            rhs = -demand_by_t.get(t_val, 0.0)
            if t_i == 0:
                rhs += mat.initial_stock
            if (
                mat.replenishment_min is not None
                and abs(t_val - round(mat.replenishment_min, 2)) < 1e-4
            ):
                rhs += mat.replenishment_qty

            rows_a.append(row)
            row_lb.append(rhs)
            row_ub.append(rhs)

        # 2. MOQ & MaxQty linking: q[s,t] - MaxQty * y[s,t] <= 0 and q[s,t] - MOQ * y[s,t] >= 0
        for s, sup in enumerate(sups):
            for t_i in range(n_t):
                r_max = np.zeros(n_vars, dtype=np.float64)
                r_max[q_idx(s, t_i)] = 1.0
                r_max[y_idx(s, t_i)] = -sup.max_order_qty
                rows_a.append(r_max)
                row_lb.append(-np.inf)
                row_ub.append(0.0)

                if sup.min_order_qty > 0:
                    r_min = np.zeros(n_vars, dtype=np.float64)
                    r_min[q_idx(s, t_i)] = 1.0
                    r_min[y_idx(s, t_i)] = -sup.min_order_qty
                    rows_a.append(r_min)
                    row_lb.append(0.0)
                    row_ub.append(np.inf)

        # 3. Shelf-life guard: cumulative arrivals up to t cannot exceed cumulative demand within [0, t + shelf_life]
        if mat.shelf_life_min is not None:
            for t_i, t_val in enumerate(t_grid):
                horizon_exp = t_val + mat.shelf_life_min
                max_absorbable = sum(d for dt, d in demand_by_t.items() if dt <= horizon_exp + 1e-4)
                # Total inventory + shelf-life bound: inv[t] <= absorbable future demand after t
                future_demand = sum(
                    d for dt, d in demand_by_t.items() if t_val < dt <= horizon_exp + 1e-4
                )
                row_sl = np.zeros(n_vars, dtype=np.float64)
                row_sl[inv_idx(t_i)] = 1.0
                rows_a.append(row_sl)
                row_lb.append(-np.inf)
                row_ub.append(max(future_demand, 0.0) + max_absorbable * 0.0)

        a_mat = np.vstack(rows_a)
        constraints = LinearConstraint(a_mat, np.array(row_lb), np.array(row_ub))
        res = milp(
            c=c,
            integrality=integrality,
            bounds=Bounds(lb, ub),
            constraints=constraints,
            options={"time_limit": 1.0},
        )
        if not res.success or res.x is None:
            continue

        x = res.x
        for s, sup in enumerate(sups):
            for t_i, t_val in enumerate(t_grid):
                qty = float(x[q_idx(s, t_i)])
                used = float(x[y_idx(s, t_i)]) > 0.5
                if qty > 1e-3 or used:
                    cost = qty * sup.unit_price + (sup.fixed_delivery_cost if used else 0.0)
                    total_proc_cost += cost
                    orders_out.append(
                        ProcurementOrder(
                            supplier_id=sup.id,
                            supplier_name=sup.name,
                            material_id=mat.id,
                            delivery_min=round(t_val, 2),
                            quantity=round(qty, 3),
                            unit_price=sup.unit_price,
                            fixed_cost=sup.fixed_delivery_cost if used else 0.0,
                            total_cost=round(cost, 2),
                        )
                    )

    orders_out.sort(key=lambda o: (o.delivery_min, o.material_id, o.supplier_id))
    return orders_out, round(total_proc_cost, 2)
