"""Tests for Release Track: Cube-to-Cube Links, Hierarchy Rollups, Hypercube XLSX, Workspace RBAC, Persistent Jobs, Onboarding & PG Bootstrap."""

from __future__ import annotations

import io
import time
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.api.jobs import OptimizationJobManager
from app.config import Settings
from app.engine.neural import NeuroSchedulePolicy
from app.main import create_app
from app.storage.pg_adapter import bootstrap_postgres_schema
from app.storage.repository import OptiForgeRepository


def test_hypercube_hierarchies_cross_links_and_xlsx_export(tmp_path: Path) -> None:
    """Verify parent-child rollups, Cube-to-Cube links resolution & multi-sheet .xlsx export."""
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "hc_links.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        presets = client.get("/api/hypercubes/presets").json()
        sop = dict(presets[0], id="src_sop_cube")
        r_src = client.post("/api/hypercubes", json=sop)
        assert r_src.status_code == 200
        res_sop = r_src.json()["result"]

        # Hierarchical rollups aggregate leaf members cleanly into parent buckets
        parents = {hr["parent_group"]: hr for hr in res_sop["hierarchy_rollups"]}
        assert {"Твёрдые сыры", "Кисломолочка", "Западный округ", "Восточный округ"} <= set(
            parents.keys()
        )
        assert parents["Твёрдые сыры"]["SALES"] + parents["Кисломолочка"]["SALES"] == pytest.approx(
            sum(pt["SALES"] for pt in res_sop["period_totals"]), abs=0.1
        )

        # Link Treasury cash flow cube dynamically to S&OP solved MARGIN across M1..M6
        tr = dict(presets[1], id="tgt_bdds_cube")
        tr["cube_links"] = [
            {
                "source_cube_id": "src_sop_cube",
                "source_measure_id": "MARGIN",
                "target_measure_id": "NET_OCF",
                "target_prefix": "VAL",
                "aggregation": "sum_per_period",
                "multiplier": 0.001,
                "offset": -2.0,
            }
        ]
        r_tr = client.post("/api/hypercubes/solve", json=tr)
        assert r_tr.status_code == 200
        tr_res = r_tr.json()
        assert tr_res["status"] == "OPTIMAL"
        assert len(tr_res["applied_cube_links"]) == 1

        # Multi-sheet .xlsx export includes Hierarchy sheet + Period Totals + Slices
        r_xlsx = client.post("/api/hypercubes/export-xlsx", json=tr)
        assert r_xlsx.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
        assert {"Сводка и KPI", "Итоги по периодам", "Иерархии", "Срезы N-D"} <= set(wb.sheetnames)


def test_workspace_scoped_rbac_persistent_jobs_and_demo_onboarding(tmp_path: Path) -> None:
    """Verify per-workspace RBAC override, DB-persisted async job recovery & 1-click onboarding."""
    db_file = tmp_path / "rbac_ws.db"
    cfg = Settings(
        data_dir=tmp_path,
        db_path=db_file,
        neural_weights_path=tmp_path / "nn.npz",
        require_auth=True,
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        dir_tok = client.post(
            "/api/auth/register-initial",
            json={"username": "admin_dir", "password": "strong-dir-pass"},
        ).json()["token"]
        dir_hdr = {"Authorization": f"Bearer {dir_tok}"}

        # Create analyst user & restricted workspace
        client.post(
            "/api/auth/users",
            headers=dir_hdr,
            json={"username": "maria", "password": "maria-pass-1", "role": "analyst"},
        )
        client.post(
            "/api/workspaces",
            headers=dir_hdr,
            json={"id": "finance_locked", "name": "Закрытый контур CFO"},
        )
        # Downgrade 'maria' to 'viewer' strictly inside 'finance_locked'
        r_wsr = client.post(
            "/api/auth/workspace-roles",
            headers=dir_hdr,
            json={"username": "maria", "workspace_id": "finance_locked", "role": "viewer"},
        )
        assert r_wsr.status_code == 200

        m_tok = client.post(
            "/api/auth/login",
            json={"username": "maria", "password": "maria-pass-1"},
        ).json()["token"]

        # Maria can run 1-click onboarding on 'default' (analyst), but gets 403 on 'finance_locked' (viewer)
        assert (
            client.post(
                "/api/onboarding/demo-holding",
                headers={"Authorization": f"Bearer {m_tok}", "X-Workspace-Id": "finance_locked"},
            ).status_code
            == 403
        )
        r_onb = client.post(
            "/api/onboarding/demo-holding",
            headers={"Authorization": f"Bearer {m_tok}"},
        )
        assert r_onb.status_code == 200
        body_onb = r_onb.json()
        assert len(body_onb["hypercubes"]) == 2
        assert len(body_onb["universal_models"]) == 2
        assert body_onb["aps_total_cost"] > 0

        # Submit persistent async worker job
        presets = client.get(
            "/api/hypercubes/presets", headers={"Authorization": f"Bearer {m_tok}"}
        ).json()
        r_job = client.post(
            "/api/universal/jobs",
            headers={"Authorization": f"Bearer {m_tok}"},
            json={"kind": "hypercube", "hypercube": presets[0]},
        )
        assert r_job.status_code == 200
        job_id = r_job.json()["job_id"]
        for _ in range(30):
            st = client.get(
                f"/api/universal/jobs/{job_id}",
                headers={"Authorization": f"Bearer {m_tok}"},
            ).json()
            if st["status"] == "COMPLETED":
                break
            time.sleep(0.05)

        listed_jobs = client.get(
            "/api/universal/jobs", headers={"Authorization": f"Bearer {m_tok}"}
        ).json()
        assert any(j["job_id"] == job_id and j["status"] == "COMPLETED" for j in listed_jobs)

    # Simulate process restart: fresh OptimizationJobManager over same SQLite DB recovers completed job
    fresh_mgr = OptimizationJobManager(OptiForgeRepository(db_file), NeuroSchedulePolicy())
    recovered = fresh_mgr.get_universal_job(job_id)
    assert recovered is not None
    assert recovered["status"] == "COMPLETED"
    assert recovered["result"]["status"] == "OPTIMAL"


@pytest.mark.asyncio
async def test_postgres_ddl_bootstrap_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify PostgreSQL asyncpg adapter runs every SaaS DDL statement cleanly."""
    executed_sql: list[str] = []

    class _FakePgConn:
        async def execute(self, sql: str) -> None:
            executed_sql.append(sql)

        async def fetchval(self, _sql: str) -> str:
            return "PostgreSQL 16.4"

        async def close(self) -> None:
            return None

    async def _fake_connect(_dsn: str, **_kwargs: object) -> _FakePgConn:
        return _FakePgConn()

    import asyncpg

    monkeypatch.setattr(asyncpg, "connect", _fake_connect)
    info = await bootstrap_postgres_schema("postgresql://optiforge:pass@localhost:5432/optiforge")
    assert info["connected"] is True
    assert "PostgreSQL 16" in info["server_version"]
    assert any("CREATE TABLE IF NOT EXISTS hypercubes" in s for s in executed_sql)
    assert any("CREATE TABLE IF NOT EXISTS workspace_roles" in s for s in executed_sql)
    assert any("CREATE TABLE IF NOT EXISTS universal_jobs" in s for s in executed_sql)


def test_elastic_infeasibility_iis_and_aps_pareto_frontier(tmp_path: Path) -> None:
    """Verify Elastic Relaxation IIS pinpoints exact shortfall & APS Pareto computes 5 trade-offs."""
    from app.universal.models import BusinessConstraint, DecisionVariable, UniversalModel
    from app.universal.solver import solve_universal_model

    # Conflicting constraint: DEMAND >= 150 while CAP <= 100 -> exact shortage is 50 units
    bad_model = UniversalModel(
        id="inf_1",
        name="Impossible Demand",
        variables=[
            DecisionVariable(id="X1", name="Линия 1", lower_bound=0, upper_bound=200, obj_coeff=10),
        ],
        constraints=[
            BusinessConstraint(
                id="CAP", name="Мощность <= 100", operator="<=", rhs=100.0, coefficients={"X1": 1.0}
            ),
            BusinessConstraint(
                id="MIN_DEMAND",
                name="Спрос >= 150",
                operator=">=",
                rhs=150.0,
                coefficients={"X1": 1.0},
            ),
        ],
    )
    res_inf = solve_universal_model(bad_model)
    assert res_inf.status == "INFEASIBLE"
    assert len(res_inf.infeasibility_diagnostics) >= 1
    assert sum(d.shortage_amount for d in res_inf.infeasibility_diagnostics) == pytest.approx(
        50.0, abs=1e-2
    )

    # API test for APS Pareto Frontier (5 points)
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "pareto.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        onb = client.post("/api/onboarding/demo-holding").json()
        ds_id = onb["dataset_id"]
        r_par = client.post(f"/api/schedule/{ds_id}/pareto")
        assert r_par.status_code == 200
        pts = r_par.json()["points"]
        assert len(pts) == 5
        assert any(p["is_pareto_optimal"] for p in pts)
