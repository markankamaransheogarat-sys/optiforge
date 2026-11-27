"""Tests for Multi-item BOM, Shift Blackout Windows, Monte Carlo, IBP Links, OLAP AST Formulas & RBAC."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.jobs import execute_optimization_sync
from app.config import Settings
from app.domain.errors import DatasetValidationError
from app.domain.models import (
    BlackoutWindow,
    JobSpec,
    MachineSpec,
    MaterialRequirement,
    MaterialSpec,
    OptimizationRequest,
    ProblemDataset,
    SolverMethod,
    SupplierOffer,
)
from app.engine.compiled import compile_problem
from app.engine.evaluator import evaluate_solution
from app.engine.neural import NeuroSchedulePolicy
from app.main import create_app
from app.olap.multicube import evaluate_safe_formula


def test_multi_item_bom_and_multiple_blackout_windows() -> None:
    """Order waits past multiple shift/PM blackouts and consumes multiple BOM materials simultaneously."""
    ds = ProblemDataset(
        id="bom-blackout-1",
        name="bom-blackout",
        machines=[
            MachineSpec(
                id="M1",
                name="Line 1",
                speed_factor=1.0,
                maintenance_start_min=20.0,
                maintenance_end_min=50.0,
                blackout_windows=[
                    BlackoutWindow(start_min=70.0, end_min=110.0, reason="Ночной перерыв"),
                ],
            )
        ],
        materials=[
            MaterialSpec(id="MAT_A", name="Мука", initial_stock=0.0),
            MaterialSpec(id="MAT_B", name="Сахар", initial_stock=50.0),
        ],
        suppliers=[
            SupplierOffer(
                id="SUP_A",
                name="МукаТорг",
                material_id="MAT_A",
                unit_price=12.0,
                min_order_qty=10.0,
                max_order_qty=500.0,
                lead_time_min=10.0,
                fixed_delivery_cost=20.0,
            ),
            SupplierOffer(
                id="SUP_B",
                name="СахарОпт",
                material_id="MAT_B",
                unit_price=8.0,
                min_order_qty=10.0,
                max_order_qty=500.0,
                lead_time_min=10.0,
                fixed_delivery_cost=10.0,
            ),
        ],
        jobs=[
            JobSpec(
                id="J1",
                sku="BISCUIT",
                base_duration_min=35.0,
                release_min=10.0,
                due_min=200.0,
                bom_items=[
                    MaterialRequirement(material_id="MAT_A", qty=40.0),
                    MaterialRequirement(material_id="MAT_B", qty=80.0),
                ],
            )
        ],
    )
    comp = compile_problem(ds)
    assert len(comp.mach_blackouts[0]) == 2
    assert len(comp.job_bom[0]) == 2

    ev = evaluate_solution(comp, [[0]])
    # J1 duration=35: can't finish before [20,50], pushed to 50 -> [50,85] hits [70,110] -> pushed to 110!
    assert ev.machine_evals[0].job_timings[0][1] == pytest.approx(110.0)
    # Before procurement: MAT_A short 40, MAT_B short 30 => total 70
    assert ev.material_shortage_units == pytest.approx(70.0)

    res = execute_optimization_sync(
        ds,
        OptimizationRequest(
            dataset_id="bom-blackout-1",
            method=SolverMethod.ALNS,
            time_limit_sec=0.3,
            workers=1,
            compare_baselines=False,
        ),
        NeuroSchedulePolicy(),
    )
    assert res.validation.is_valid is True
    assert res.kpis.material_shortage_units == 0.0
    assert len(res.procurement_plan) == 2
    qty_by_mat = {p.material_id: p.quantity for p in res.procurement_plan}
    assert qty_by_mat["MAT_A"] == pytest.approx(40.0)
    assert qty_by_mat["MAT_B"] == pytest.approx(30.0)


def test_olap_ast_formula_safety() -> None:
    """AST evaluator computes valid arithmetic and rejects arbitrary Python code injection."""
    env = {"total_cost": 1500.0, "makespan_cost": 300.0, "on_time_pct": 95.0}
    assert evaluate_safe_formula("(total_cost - makespan_cost) / 2", env) == pytest.approx(600.0)
    with pytest.raises(DatasetValidationError):
        evaluate_safe_formula("__import__('os').system('id')", env)
    with pytest.raises(DatasetValidationError):
        evaluate_safe_formula("unknown_field + 1", env)


def test_enterprise_rbac_montecarlo_ibp_links_and_formulas_api(tmp_path: Path) -> None:
    """End-to-end API checks for RBAC roles, Monte Carlo, persistent IBP links, and AST formulas."""
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "ent.db",
        neural_weights_path=tmp_path / "nn.npz",
        require_auth=True,
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        # 1) Unauthenticated access blocked when require_auth=True
        assert client.get("/api/executive/cockpit").status_code == 401

        # 2) Bootstrap first Director user
        r_boot = client.post(
            "/api/auth/register-initial",
            json={"username": "ceo", "password": "strong-password-1", "display_name": "Директор"},
        )
        assert r_boot.status_code == 200
        dir_tok = r_boot.json()["token"]
        dir_hdr = {"Authorization": f"Bearer {dir_tok}"}

        # 3) Director creates a read-only 'viewer' user
        r_usr = client.post(
            "/api/auth/users",
            headers=dir_hdr,
            json={"username": "audit_view", "password": "view-pass-1", "role": "viewer"},
        )
        assert r_usr.status_code == 200

        v_tok = client.post(
            "/api/auth/login", json={"username": "audit_view", "password": "view-pass-1"}
        ).json()["token"]
        view_hdr = {"Authorization": f"Bearer {v_tok}"}

        assert client.get("/api/executive/cockpit", headers=view_hdr).status_code == 200
        # Viewer blocked from modifying links or datasets (403 Forbidden)
        assert client.put("/api/ibp/links", headers=view_hdr, json=[]).status_code == 403

        # 4) Director customizes IBP links & persists them
        links = client.get("/api/ibp/links", headers=dir_hdr).json()
        links[0]["multiplier"] = 0.70
        r_put_links = client.put("/api/ibp/links", headers=dir_hdr, json=links)
        assert r_put_links.status_code == 200
        assert client.get("/api/ibp/links", headers=dir_hdr).json()[0][
            "multiplier"
        ] == pytest.approx(0.70)

        # 5) Create dataset, optimize, save OLAP formula, inspect MultiCube, run Monte Carlo
        ds_payload = {
            "name": "Сложный завод",
            "machines": [{"id": "M1", "name": "Пресс 1", "speed_factor": 1.0}],
            "jobs": [
                {"id": "J1", "sku": "Деталь А", "base_duration_min": 40.0, "due_min": 90.0},
                {"id": "J2", "sku": "Деталь Б", "base_duration_min": 50.0, "due_min": 140.0},
            ],
        }
        ds_id = client.post("/api/datasets", headers=dir_hdr, json=ds_payload).json()["id"]
        opt_res = client.post(
            "/api/optimize",
            headers=dir_hdr,
            json={"dataset_id": ds_id, "method": "alns", "time_limit_sec": 0.3, "workers": 1},
        )
        assert opt_res.status_code == 200

        # AST formula saved & computed in MultiCube
        r_f = client.put(
            f"/api/olap/{ds_id}/formulas",
            headers=dir_hdr,
            json=[{"name": "Цена_прогона", "formula": "total_cost + setup_cost"}],
        )
        assert r_f.status_code == 200
        mc = client.get(f"/api/olap/{ds_id}/multicube", headers=dir_hdr).json()
        assert len(mc["calculated_metrics"]) == 1
        assert mc["calculated_metrics"][0]["value"] >= 0.0

        # Monte Carlo stress test
        r_mc = client.post(
            f"/api/schedule/{ds_id}/montecarlo?simulations=40&duration_cv=0.15",
            headers=dir_hdr,
        )
        assert r_mc.status_code == 200
        rep = r_mc.json()
        assert rep["simulations"] == 40
        assert rep["p95_total_cost"] >= rep["p50_total_cost"]
        assert 0.0 <= rep["resilience_score"] <= 100.0


def test_xlsx_bom_items_and_blackout_windows_roundtrip() -> None:
    """Verify multi-item BOM and multiple blackout windows survive XLSX export & re-import."""
    from app.io.spreadsheets import export_dataset_template_xlsx, parse_spreadsheet_upload

    ds = ProblemDataset(
        name="xlsx-bom-bw",
        machines=[
            MachineSpec(
                id="M1",
                name="L1",
                blackout_windows=[
                    BlackoutWindow(start_min=20.0, end_min=40.0),
                    BlackoutWindow(start_min=80.0, end_min=110.0),
                ],
            )
        ],
        materials=[
            MaterialSpec(id="MAT1", name="Mat 1", initial_stock=100.0),
            MaterialSpec(id="MAT2", name="Mat 2", initial_stock=100.0),
        ],
        jobs=[
            JobSpec(
                id="J1",
                sku="SKU-BOM",
                base_duration_min=30.0,
                due_min=180.0,
                bom_items=[
                    MaterialRequirement(material_id="MAT1", qty=10.0),
                    MaterialRequirement(material_id="MAT2", qty=20.0),
                ],
            )
        ],
    )
    raw = export_dataset_template_xlsx(ds)
    parsed = parse_spreadsheet_upload("bom_bw.xlsx", raw)
    assert len(parsed.machines[0].blackout_windows) == 2
    assert len(parsed.jobs[0].bom_items) == 2
    assert parsed.jobs[0].bom_items[1].material_id == "MAT2"
    assert parsed.jobs[0].bom_items[1].qty == pytest.approx(20.0)
