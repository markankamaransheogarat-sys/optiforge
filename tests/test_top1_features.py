"""Tests for Optimacros / Western (o9, Pigment, Kinaxis, Anaplan) Top-1 Enterprise features."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.universal.driver_tree import (
    apply_top_down_breakback,
    build_holding_driver_tree,
    run_cascade_compare_matrix,
)
from app.universal.models import (
    BreakbackRequest,
    DecisionVariable,
    UniversalModel,
)


def test_top_down_breakback_bounded_waterfilling() -> None:
    """Breakback disaggregates proportionally & clamps saturated bounds cleanly."""
    model = UniversalModel(
        id="bb_test",
        name="Breakback Test",
        domain_category="sales_sop",
        variables=[
            DecisionVariable(
                id="V1", name="Канал А", lower_bound=10.0, upper_bound=50.0, obj_coeff=1.0
            ),
            DecisionVariable(
                id="V2", name="Канал Б", lower_bound=10.0, upper_bound=200.0, obj_coeff=1.0
            ),
            DecisionVariable(
                id="V3", name="Канал В", lower_bound=0.0, upper_bound=100.0, obj_coeff=1.0
            ),
        ],
    )
    # Current total = 30 + 60 + 10 = 100. Ask for 180 -> V1 would want 54 (> 50), so V1 clamps at 50,
    # remaining 130 goes proportionally to V2 (weight 60) and V3 (weight 10) -> ~111.4286 and ~18.5714.
    resp = apply_top_down_breakback(
        BreakbackRequest(
            model=model,
            current_values={"V1": 30.0, "V2": 60.0, "V3": 10.0},
            target_total=180.0,
            mode="proportional",
        )
    )
    by_id = {a.id: a for a in resp.allocations}
    assert resp.achieved_total == pytest.approx(180.0, abs=1e-2)
    assert resp.residual == pytest.approx(0.0, abs=1e-2)
    assert by_id["V1"].new_value == pytest.approx(50.0)
    assert by_id["V1"].clamped_by_bound is True
    assert by_id["V2"].new_value > 110.0
    assert by_id["V3"].new_value > 18.0


def test_driver_tree_and_cascade_compare_matrix_api(tmp_path: Path) -> None:
    """Value Driver Tree returns holding EBITDA tree and Matrix runs Stress/Base/Upside."""
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "vdt.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        r_vdt = client.get("/api/executive/driver-tree")
        assert r_vdt.status_code == 200
        vdt = r_vdt.json()
        node_ids = {n["id"] for n in vdt["nodes"]}
        assert "ROOT_EBITDA" in node_ids
        assert {"GRP_SALES", "GRP_FPA", "GRP_RAIL", "GRP_HR", "GRP_LOG"} <= node_ids
        assert isinstance(vdt["root_ebitda"], float)

        r_mat = client.post("/api/ibp/cascade/compare-matrix")
        assert r_mat.status_code == 200
        mat = r_mat.json()
        assert len(mat["scenarios"]) == 3
        mults = [s["sales_demand_multiplier"] for s in mat["scenarios"]]
        assert mults == [0.75, 1.0, 1.25]
        # Higher demand multiplier should yield >= consolidated EBITDA estimate across scenarios
        impacts = [s["consolidated_ebitda_est"] for s in mat["scenarios"]]
        assert impacts[0] <= impacts[2]


def test_optiflow_workflow_lock_rbac_and_audit_trail(tmp_path: Path) -> None:
    """OptiFlow governance transitions, LOCKED protection, RBAC & audit trail ledger."""
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "wf.db",
        neural_weights_path=tmp_path / "nn.npz",
        require_auth=True,
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        dir_tok = client.post(
            "/api/auth/register-initial",
            json={"username": "cfo", "password": "secret-pass-1"},
        ).json()["token"]
        dir_hdr = {"Authorization": f"Bearer {dir_tok}"}

        client.post(
            "/api/auth/users",
            headers=dir_hdr,
            json={"username": "planner1", "password": "plan-pass-1", "role": "analyst"},
        )
        an_tok = client.post(
            "/api/auth/login",
            json={"username": "planner1", "password": "plan-pass-1"},
        ).json()["token"]
        an_hdr = {"Authorization": f"Bearer {an_tok}"}

        # Load a template and save model as analyst
        tmpls = client.get("/api/universal/templates", headers=an_hdr).json()
        model = dict(tmpls[0])
        model["id"] = "wf_model_1"
        r_save = client.post("/api/universal/models", headers=an_hdr, json=model)
        assert r_save.status_code == 200
        assert r_save.json()["model"]["workflow_status"] == "DRAFT"

        # Analyst submits DRAFT -> IN_REVIEW, but cannot self-APPROVE or LOCK (SoD -> 403)
        assert (
            client.post(
                "/api/universal/models/wf_model_1/workflow",
                headers=an_hdr,
                json={"status": "IN_REVIEW"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/universal/models/wf_model_1/workflow",
                headers=an_hdr,
                json={"status": "APPROVED"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/universal/models/wf_model_1/workflow",
                headers=an_hdr,
                json={"status": "LOCKED"},
            ).status_code
            == 403
        )

        # Director APPROVEs and LOCKs version
        assert (
            client.post(
                "/api/universal/models/wf_model_1/workflow",
                headers=dir_hdr,
                json={"status": "APPROVED"},
            ).status_code
            == 200
        )
        r_lock = client.post(
            "/api/universal/models/wf_model_1/workflow",
            headers=dir_hdr,
            json={"status": "LOCKED"},
        )
        assert r_lock.status_code == 200
        assert r_lock.json()["workflow_status"] == "LOCKED"
        assert r_lock.json()["locked_by"] == "cfo"

        # Edits to LOCKED model are rejected (422)
        model["name"] = "Попытка обхода"
        r_locked_edit = client.post("/api/universal/models", headers=dir_hdr, json=model)
        assert r_locked_edit.status_code == 422

        # Audit trail captured creation + transitions
        r_audit = client.get("/api/audit-trail?limit=20", headers=dir_hdr)
        assert r_audit.status_code == 200
        trail = r_audit.json()
        actions = {row["action"] for row in trail}
        assert "CREATE_MODEL" in actions
        assert "WORKFLOW_STATUS" in actions
        actors = {row["actor"] for row in trail}
        assert {"planner1", "cfo"} <= actors
        assert callable(build_holding_driver_tree) and callable(run_cascade_compare_matrix)
