"""Tests for perishable FIFO logistics, HiGHS MILP procurement, and Universal Solver."""

from __future__ import annotations

import io
import os
import tempfile

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.api.jobs import execute_optimization_sync
from app.domain.models import (
    JobSpec,
    MachineSpec,
    MaterialSpec,
    OptimizationRequest,
    ProblemDataset,
    SolverMethod,
    SupplierOffer,
)
from app.engine.compiled import compile_problem
from app.engine.evaluator import evaluate_solution
from app.engine.neural import NeuroSchedulePolicy
from app.engine.procurement import solve_optimal_procurement
from app.io.spreadsheets import export_schedule_report_xlsx
from app.universal.models import (
    BusinessConstraint,
    DecisionVariable,
    UniversalModel,
)
from app.universal.solver import list_universal_templates, solve_universal_model


def test_perishable_fifo_spoilage_storage_cap_and_holding_cost() -> None:
    """Verify FIFO expiration, warehouse overflow, and holding cost integration."""
    ds = ProblemDataset(
        name="perishable-fifo",
        machines=[MachineSpec(id="M1", name="Reactor 1", speed_factor=1.0)],
        materials=[
            MaterialSpec(
                id="RAW_MILK",
                name="Сырое молоко",
                initial_stock=120.0,
                shelf_life_min=60.0,
                spoilage_cost_per_unit=10.0,
                max_storage_capacity=100.0,
                holding_cost_per_unit_hr=2.0,
                replenishment_min=10.0,
                replenishment_qty=0.0,
                shortage_penalty_per_unit=50.0,
            )
        ],
        jobs=[
            JobSpec(
                id="J1",
                sku="KEFIR",
                base_duration_min=10.0,
                due_min=200.0,
                release_min=120.0,
                material_id="RAW_MILK",
                material_qty=80.0,
            )
        ],
    )
    comp = compile_problem(ds)
    ev = evaluate_solution(comp, [[0]])

    # Initial stock = 120 exceeds max_storage_capacity = 100 -> overflow = 20 units
    assert ev.storage_overflow_units == pytest.approx(20.0)
    # Stock expires at t=60 before J1 starts at t=120 -> spoilage = 120 units
    assert ev.material_spoilage_units == pytest.approx(120.0)
    assert ev.spoilage_cost == pytest.approx(1200.0)
    # Because initial stock expired, J1 experiences 80 units shortage
    assert ev.material_shortage_units == pytest.approx(80.0)
    # 120 units held for 60 min (1.0 hr) at 2.0/unit-hr = 240.0
    assert ev.holding_cost == pytest.approx(240.0)


def test_highs_milp_procurement_selects_feasible_cheapest_offer_and_exports_xlsx() -> None:
    """HiGHS MILP picks supplier respecting lead time, MOQ, and warehouse capacity."""
    ds = ProblemDataset(
        id="milp-sourcing-1",
        name="milp-sourcing",
        machines=[MachineSpec(id="M1", name="Line 1", speed_factor=1.0)],
        materials=[
            MaterialSpec(
                id="MAT_A",
                name="Пластик А",
                initial_stock=0.0,
                max_storage_capacity=150.0,
                holding_cost_per_unit_hr=0.5,
                shortage_penalty_per_unit=1000.0,
            )
        ],
        suppliers=[
            # Too slow: lead_time=200 after job at t=100
            SupplierOffer(
                id="SUP_SLOW",
                name="Медленный Дешёвый",
                material_id="MAT_A",
                unit_price=5.0,
                min_order_qty=10.0,
                max_order_qty=500.0,
                lead_time_min=200.0,
                fixed_delivery_cost=10.0,
            ),
            # Valid and cheaper than SUP_EXPENSIVE
            SupplierOffer(
                id="SUP_FAST_OPT",
                name="Оптимальный Поставщик",
                material_id="MAT_A",
                unit_price=10.0,
                min_order_qty=50.0,
                max_order_qty=150.0,
                lead_time_min=30.0,
                fixed_delivery_cost=100.0,
            ),
            # Valid but more expensive
            SupplierOffer(
                id="SUP_EXPENSIVE",
                name="Дорогой Срочный",
                material_id="MAT_A",
                unit_price=25.0,
                min_order_qty=10.0,
                max_order_qty=200.0,
                lead_time_min=0.0,
                fixed_delivery_cost=50.0,
            ),
        ],
        jobs=[
            JobSpec(
                id="J1",
                sku="CAP",
                base_duration_min=30.0,
                due_min=200.0,
                release_min=100.0,
                material_id="MAT_A",
                material_qty=80.0,
            )
        ],
    )

    req = OptimizationRequest(
        dataset_id="milp-sourcing-1",
        method=SolverMethod.ALNS,
        time_limit_sec=0.5,
        workers=1,
        seed=42,
        compare_baselines=False,
    )
    result = execute_optimization_sync(ds, req, NeuroSchedulePolicy())
    assert len(result.procurement_plan) >= 1
    chosen_ids = {order.supplier_id for order in result.procurement_plan}
    assert "SUP_FAST_OPT" in chosen_ids
    assert "SUP_SLOW" not in chosen_ids
    total_procured = sum(order.quantity for order in result.procurement_plan)
    assert total_procured == pytest.approx(80.0)
    assert result.kpis.procurement_cost == pytest.approx(80.0 * 10.0 + 100.0)

    # Direct unit call check
    orders, proc_cost = solve_optimal_procurement(ds, result.operations)
    assert proc_cost == pytest.approx(900.0)
    assert orders[0].supplier_id == "SUP_FAST_OPT"

    # Excel executive report should include План_Закупок sheet
    xlsx_bytes = export_schedule_report_xlsx(result)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    assert "План_Закупок" in wb.sheetnames
    ws = wb["План_Закупок"]
    sheet_text = " ".join(
        str(cell.value) for row in ws.iter_rows(values_only=False) for cell in row if cell.value
    )
    assert "SUP_FAST_OPT" in sheet_text


def test_universal_banking_lp_exact_optimum_and_dual_shadow_prices() -> None:
    """Banking Portfolio LP solves cleanly and dual shadow price matches d(obj)/d(rhs)."""
    templates = list_universal_templates()
    bank = next(t for t in templates if "банк" in t.name.lower() or "портфел" in t.name.lower())

    res = solve_universal_model(bank)
    assert res.status == "OPTIMAL"
    assert res.solver_engine == "HiGHS-LP"
    assert res.objective_value > 0.0
    for con_res in res.constraints:
        assert con_res.slack >= -1e-5, f"Constraint {con_res.id} violated: slack={con_res.slack}"

    # Empirically verify a non-zero binding constraint's shadow price equals d(obj)/d(rhs)
    binding = [
        c for c in res.constraints if c.shadow_price is not None and abs(c.shadow_price) > 1e-4
    ]
    assert len(binding) >= 1
    target_con = binding[0]

    perturbed = bank.model_copy(deep=True)
    for con in perturbed.constraints:
        if con.id == target_con.id:
            con.rhs += 1.0
            break
    res_plus = solve_universal_model(perturbed)
    assert res_plus.status == "OPTIMAL"
    delta_obj = res_plus.objective_value - res.objective_value
    assert delta_obj == pytest.approx(target_con.shadow_price, rel=1e-3, abs=1e-2)


def test_universal_milp_quadratic_and_infeasible_modes() -> None:
    """Verify HiGHS-MILP integer/binary, SciPy-SLSQP quadratic, and INFEASIBLE handling."""
    agro = next(
        t
        for t in list_universal_templates()
        if "агро" in t.name.lower() or "milp" in t.name.lower()
    )
    agro_res = solve_universal_model(agro)
    assert agro_res.status == "OPTIMAL"
    assert agro_res.solver_engine == "HiGHS-MILP"
    for v_res in agro_res.variables:
        if v_res.var_type in {"integer", "binary"}:
            assert v_res.value == pytest.approx(round(v_res.value), abs=1e-5)

    # Quadratic nonlinear problem: maximize 10*x - x^2 => unconstrained peak x=5, obj=25
    quad_model = UniversalModel(
        name="Quadratic Marketing",
        sense="maximize",
        variables=[
            DecisionVariable(
                id="x",
                name="Ad Spend",
                obj_coeff=10.0,
                quad_coeff=-1.0,
                lower_bound=0.0,
                upper_bound=20.0,
            )
        ],
        constraints=[
            BusinessConstraint(
                id="C1",
                name="Max Budget",
                coefficients={"x": 1.0},
                operator="<=",
                rhs=8.0,
            )
        ],
    )
    quad_res = solve_universal_model(quad_model)
    assert quad_res.status == "OPTIMAL"
    assert "SLSQP" in quad_res.solver_engine
    assert quad_res.variables[0].value == pytest.approx(5.0, abs=1e-3)
    assert quad_res.objective_value == pytest.approx(25.0, abs=1e-3)

    # Infeasible model: x >= 10 and x <= 5
    infeasible_model = UniversalModel(
        name="Impossible",
        sense="maximize",
        variables=[
            DecisionVariable(id="x", name="X", obj_coeff=1.0, lower_bound=0.0, upper_bound=100.0)
        ],
        constraints=[
            BusinessConstraint(
                id="LOW", name="Min", coefficients={"x": 1.0}, operator=">=", rhs=10.0
            ),
            BusinessConstraint(
                id="HIGH", name="Max", coefficients={"x": 1.0}, operator="<=", rhs=5.0
            ),
        ],
    )
    inf_res = solve_universal_model(infeasible_model)
    assert inf_res.status == "INFEASIBLE"


def test_universal_api_endpoints_and_audit_log() -> None:
    """Exercise GET /api/universal/templates and POST /api/universal/solve via FastAPI."""
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    old_db = os.environ.get("OPTIFORGE_DB_PATH")
    os.environ["OPTIFORGE_DB_PATH"] = db_path
    try:
        from app.main import app

        with TestClient(app) as client:
            r_tpl = client.get("/api/universal/templates")
            assert r_tpl.status_code == 200
            templates = r_tpl.json()
            assert len(templates) >= 6
            bank_tpl = next(t for t in templates if t["domain_category"] == "banking")

            r_solve = client.post("/api/universal/solve", json=bank_tpl)
            assert r_solve.status_code == 200
            payload = r_solve.json()
            assert payload["status"] == "OPTIMAL"
            assert payload["solver_engine"] == "HiGHS-LP"
            assert len(payload["variables"]) == len(bank_tpl["variables"])

            # Verify audit log captured the universal solver run
            r_logs = client.get("/api/scripts/logs")
            assert r_logs.status_code == 200
            logs = r_logs.json()
            assert any("Универсальный солвер" in entry["script_name"] for entry in logs)
    finally:
        if old_db is None:
            os.environ.pop("OPTIFORGE_DB_PATH", None)
        else:
            os.environ["OPTIFORGE_DB_PATH"] = old_db
        if os.path.exists(db_path):
            os.unlink(db_path)
