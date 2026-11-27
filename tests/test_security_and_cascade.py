"""Tests for Security Hardening (SSRF, SQLite Jail, Auth, Upload Limit), Closed-Loop KPIs, and IBP Cascade."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.jobs import execute_optimization_sync
from app.config import Settings
from app.domain.errors import SchemaImportError
from app.domain.models import (
    JobSpec,
    MachineSpec,
    MaterialSpec,
    OptimizationRequest,
    ProblemDataset,
    SolverMethod,
    SupplierOffer,
)
from app.engine.neural import NeuroSchedulePolicy
from app.engine.validator import validate_schedule
from app.integrations.connectors import fetch_sql_table, validate_http_url
from app.main import create_app
from app.universal.solver import solve_universal_model
from app.universal.templates import list_universal_templates


def test_ssrf_and_sqlite_directory_jail() -> None:
    """Block SSRF metadata/loopback URLs and out-of-bounds SQLite paths."""
    with pytest.raises(SchemaImportError):
        validate_http_url("http://169.254.169.254/latest/meta-data", allow_private=False)
    with pytest.raises(SchemaImportError):
        validate_http_url("http://127.0.0.1:8080/v1/chat/completions", allow_private=False)
    # Even when local/private Ollama is allowed, cloud metadata IP remains permanently blocked
    with pytest.raises(SchemaImportError):
        validate_http_url("http://169.254.169.254/latest/meta-data", allow_private=True)


@pytest.mark.asyncio
async def test_sqlite_connector_blocks_path_escape(tmp_path: Path) -> None:
    """SQLite connector rejects files outside allowed_sqlite_root."""
    outside = tmp_path.parent / "outside.db"
    with pytest.raises(SchemaImportError, match="разрешён только внутри"):
        await fetch_sql_table(
            engine="sqlite",
            dsn=str(outside),
            query="SELECT 1",
            allowed_sqlite_root=tmp_path,
        )


def test_bearer_token_auth_and_upload_size_limit(tmp_path: Path) -> None:
    """Verify optional Bearer API token guard and 10 MB upload cap on universal xlsx."""
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "sec.db",
        neural_weights_path=tmp_path / "nn.npz",
        api_token="super-secret-optiforge-key",
        max_upload_bytes=128,
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        # Health stays open for readiness probes
        assert client.get("/api/health").status_code == 200
        # Protected routes reject unauthenticated or wrong tokens
        assert client.get("/api/executive/cockpit").status_code == 401
        assert (
            client.get(
                "/api/executive/cockpit", headers={"Authorization": "Bearer wrong-token"}
            ).status_code
            == 401
        )
        # Valid Bearer passes
        hdr = {"Authorization": "Bearer super-secret-optiforge-key"}
        assert client.get("/api/executive/cockpit", headers=hdr).status_code == 200

        # SSRF attempt via copilot rejected
        r_ssrf = client.post(
            "/api/copilot/build-model",
            headers=hdr,
            json={
                "prompt": "Сделай модель бюджета",
                "llm_config": {
                    "enabled": True,
                    "base_url": "http://127.0.0.1:9000/v1",
                    "model_name": "test",
                },
            },
        )
        assert r_ssrf.status_code == 422

        # Upload limit enforced on /universal/import-xlsx
        oversized = b"X" * 300
        r_big = client.post(
            "/api/universal/import-xlsx",
            headers=hdr,
            files={
                "file": (
                    "huge.xlsx",
                    oversized,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert r_big.status_code == 400


def test_closed_loop_procurement_clears_shortage_and_validator_audits_spoilage() -> None:
    """Closed-loop re-evaluation eliminates stockout_penalty once MILP delivers on time."""
    ds = ProblemDataset(
        id="closed-loop-1",
        name="closed-loop",
        machines=[MachineSpec(id="M1", name="Line 1", speed_factor=1.0)],
        materials=[
            MaterialSpec(
                id="RAW_X",
                name="Сырьё Х",
                initial_stock=0.0,
                max_storage_capacity=200.0,
                holding_cost_per_unit_hr=1.0,
            )
        ],
        suppliers=[
            SupplierOffer(
                id="SUP_1",
                name="Надёжный",
                material_id="RAW_X",
                unit_price=10.0,
                min_order_qty=20.0,
                max_order_qty=200.0,
                lead_time_min=10.0,
                fixed_delivery_cost=50.0,
            )
        ],
        jobs=[
            JobSpec(
                id="J1",
                sku="PROD",
                base_duration_min=30.0,
                release_min=70.0,
                due_min=150.0,
                material_id="RAW_X",
                material_qty=40.0,
            )
        ],
    )
    req = OptimizationRequest(
        dataset_id="closed-loop-1",
        method=SolverMethod.ALNS,
        time_limit_sec=0.4,
        workers=1,
        seed=7,
        compare_baselines=False,
    )
    res = execute_optimization_sync(ds, req, NeuroSchedulePolicy())
    assert len(res.procurement_plan) == 1
    assert res.kpis.material_shortage_units == 0.0
    assert res.kpis.stockout_penalty == 0.0
    assert res.kpis.procurement_cost == pytest.approx(450.0)
    # HiGHS chooses JIT delivery right at t=70, so holding cost stays 0 and total_cost includes procurement
    assert res.kpis.holding_cost == pytest.approx(0.0)
    assert res.kpis.total_cost == pytest.approx(450.0 + res.kpis.makespan_cost)

    # Independent validator catches spoilage & warehouse overflow when initial stock violates rules
    bad_ds = ProblemDataset(
        machines=[MachineSpec(id="M1", name="L1")],
        materials=[
            MaterialSpec(
                id="MILK",
                name="Milk",
                initial_stock=150.0,
                max_storage_capacity=100.0,
                shelf_life_min=30.0,
            )
        ],
        jobs=[
            JobSpec(
                id="J1",
                sku="Kefir",
                base_duration_min=10.0,
                release_min=60.0,
                due_min=120.0,
                material_id="MILK",
                material_qty=50.0,
            )
        ],
    )
    res_bad = execute_optimization_sync(
        bad_ds,
        OptimizationRequest(
            dataset_id="bad", time_limit_sec=0.3, workers=1, compare_baselines=False
        ),
        NeuroSchedulePolicy(),
    )
    rep = validate_schedule(bad_ds, res_bad.operations)
    issue_types = {iss.constraint for iss in rep.issues}
    assert "storage_overflow" in issue_types
    assert "material_spoilage" in issue_types
    assert "material_stockout" in issue_types


def test_ibp_cascade_and_milp_lp_relaxation_and_scenario_compare(tmp_path: Path) -> None:
    """Verify cross-domain IBP cascade (baseline feasible + overload shock) & Δ compare."""
    # Check MILP LP-relaxation produces shadow prices on active constraints
    fpa = next(t for t in list_universal_templates() if t.domain_category == "fpa")
    fpa_res = solve_universal_model(fpa)
    assert fpa_res.solver_engine == "HiGHS-MILP"
    assert any(c.shadow_price is not None and abs(c.shadow_price) > 0 for c in fpa_res.constraints)

    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "ibp.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        # 1) Standard IBP Cascade (x1.0) should coordinate all 5 holding nodes cleanly
        r_base = client.post("/api/ibp/cascade/run", json={"sales_demand_multiplier": 1.0})
        assert r_base.status_code == 200
        base = r_base.json()
        assert base["is_all_feasible"] is True
        assert [s["domain_category"] for s in base["steps"]] == [
            "sales_sop",
            "rail_fleet",
            "logistics",
            "hr_wfm",
            "fpa",
        ]
        assert base["consolidated_ebitda_est"] > 0

        # 2) Demand surge x1.5 stresses warehouse & depot constraints into INFEASIBLE break detection
        r_shock = client.post("/api/ibp/cascade/run", json={"sales_demand_multiplier": 1.5})
        assert r_shock.status_code == 200
        shock = r_shock.json()
        assert shock["is_all_feasible"] is False

        # 3) Save 2 scenario runs and compare deltas via /compare
        saved = client.post("/api/universal/models?solve_now=true", json=fpa.model_dump()).json()
        mid = saved["model"]["id"]
        # Mutate CAP_SUPPLY limit slightly via scenario re-save & compare
        fpa_stress = fpa.model_copy(deep=True)
        fpa_stress.id = mid
        fpa_stress.version_tag = "Стресс"
        for con in fpa_stress.constraints:
            if con.id == "CAP_SUPPLY":
                con.rhs = 140.0
        client.post("/api/universal/models?solve_now=true", json=fpa_stress.model_dump())

        scns = client.get(f"/api/universal/models/{mid}/scenarios").json()
        assert len(scns) >= 2
        cmp = client.get(
            f"/api/universal/models/{mid}/compare?scenario_a={scns[1]['scenario_id']}&scenario_b={scns[0]['scenario_id']}"
        )
        assert cmp.status_code == 200
        cmp_data = cmp.json()
        assert cmp_data["objective_delta"] < 0
        assert len(cmp_data["variables_delta"]) == len(fpa.variables)


def test_frontend_xss_escaping_present() -> None:
    """Verify esc() sanitizer is defined and wired across app.js DOM rendering."""
    js_path = Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"
    src = js_path.read_text(encoding="utf-8")
    assert "function esc(val)" in src
    assert "${esc(m.name)}" in src
    assert "${esc(memo.narrative)}" in src
    assert "${esc(log.script_name)}" in src
