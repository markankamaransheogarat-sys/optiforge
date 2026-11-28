"""Tests for Pillar 7: Interactive Gantt Rescheduler, Snapshot Rollback, Control Tower Alerts & Diagnostics."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.models import JobSpec, MachineSpec, ProblemDataset
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "p7.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    return TestClient(create_app(cfg))


def test_manual_gantt_rescheduler_and_forbidden_machine_guard(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        ds = ProblemDataset(
            name="Линия ручной перестановки",
            machines=[
                MachineSpec(id="L1", name="Линия 1", speed_factor=1.0),
                MachineSpec(id="L2", name="Линия 2", speed_factor=1.5),
            ],
            jobs=[
                JobSpec(
                    id="J1",
                    sku="SKU-1",
                    family="F1",
                    base_duration_min=60,
                    due_min=200,
                    allowed_machines=["L1"],
                ),
                JobSpec(
                    id="J2",
                    sku="SKU-2",
                    family="F2",
                    base_duration_min=90,
                    due_min=220,
                    allowed_machines=["L1", "L2"],
                ),
            ],
        )
        saved_ds = client.post("/api/datasets", json=ds.model_dump()).json()
        ds_id = saved_ds["id"]

        # Valid move of J2 onto L2
        mv_resp = client.post(
            f"/api/schedule/{ds_id}/manual-adjust",
            json={"moves": [{"job_id": "J2", "target_machine_id": "L2", "target_position": 0}]},
        )
        assert mv_resp.status_code == 200, mv_resp.text
        body = mv_resp.json()
        assert body["moved_jobs"] == ["J2"]
        j2_op = next(op for op in body["result"]["operations"] if op["job_id"] == "J2")
        assert j2_op["machine_id"] == "L2"

        # Guardrail: forbidden move of J1 onto L2 must fail cleanly with 422
        bad_resp = client.post(
            f"/api/schedule/{ds_id}/manual-adjust",
            json={"moves": [{"job_id": "J1", "target_machine_id": "L2", "target_position": 0}]},
        )
        assert bad_resp.status_code == 422


def test_universal_scenario_time_travel_rollback(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        m_v1 = {
            "name": "Бюджет производства",
            "domain_category": "fpa",
            "version_tag": "План v1",
            "sense": "maximize",
            "variables": [
                {
                    "id": "x1",
                    "name": "Выпуск",
                    "var_type": "continuous",
                    "lower_bound": 0.0,
                    "upper_bound": 100.0,
                    "obj_coeff": 10.0,
                }
            ],
            "constraints": [
                {
                    "id": "c1",
                    "name": "Лимит",
                    "operator": "<=",
                    "rhs": 50.0,
                    "coefficients": {"x1": 1.0},
                }
            ],
        }
        r1 = client.post("/api/universal/models?solve_now=true", json=m_v1)
        assert r1.status_code == 200
        model_id = r1.json()["model"]["id"]
        assert r1.json()["result"]["objective_value"] == 500.0

        # Mutate rhs -> 20 and save as v2
        m_v2 = {
            **r1.json()["model"],
            "version_tag": "Стресс v2",
            "constraints": [{**m_v1["constraints"][0], "rhs": 20.0}],
        }
        r2 = client.post("/api/universal/models?solve_now=true", json=m_v2)
        assert r2.status_code == 200
        assert r2.json()["model"]["version_num"] == 2
        assert r2.json()["result"]["objective_value"] == 200.0

        # List scenarios and restore the initial v1 snapshot
        scns = client.get(f"/api/universal/models/{model_id}/scenarios").json()
        assert len(scns) >= 2
        scn_v1 = next(s for s in scns if s["version_tag"] == "План v1")
        assert scn_v1["has_snapshot"] is True

        rest_resp = client.post(
            f"/api/universal/models/{model_id}/scenarios/{scn_v1['scenario_id']}/restore"
        )
        assert rest_resp.status_code == 200, rest_resp.text
        rest_body = rest_resp.json()
        assert rest_body["model"]["version_num"] == 3
        assert rest_body["model"]["constraints"][0]["rhs"] == 50.0
        assert rest_body["result"]["objective_value"] == 500.0

        audit = client.get("/api/audit-trail?limit=10").json()
        assert any(a["action"] == "RESTORE_SNAPSHOT" for a in audit)


def test_control_tower_alerts_and_system_diagnostics(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # Inject an infeasible model to trigger Control Tower CRIT alert
        infeasible = {
            "name": "Конфликтная модель",
            "domain_category": "fpa",
            "sense": "maximize",
            "variables": [
                {
                    "id": "x1",
                    "name": "X",
                    "var_type": "continuous",
                    "lower_bound": 0.0,
                    "upper_bound": 100.0,
                    "obj_coeff": 5.0,
                }
            ],
            "constraints": [
                {
                    "id": "lo",
                    "name": "Мин",
                    "operator": ">=",
                    "rhs": 50.0,
                    "coefficients": {"x1": 1.0},
                },
                {
                    "id": "hi",
                    "name": "Макс",
                    "operator": "<=",
                    "rhs": 10.0,
                    "coefficients": {"x1": 1.0},
                },
            ],
        }
        r_save = client.post("/api/universal/models?solve_now=true", json=infeasible)
        assert r_save.status_code == 200

        # Also create an APS dataset + schedule run with tight deadline -> late_jobs_count > 0
        tight_ds = ProblemDataset(
            name="Поздний цех",
            machines=[MachineSpec(id="M1", name="М1", speed_factor=1.0)],
            jobs=[
                JobSpec(id="JL1", sku="S1", family="F1", base_duration_min=100, due_min=30),
            ],
        )
        ds_id = client.post("/api/datasets", json=tight_ds.model_dump()).json()["id"]
        opt_r = client.post("/api/optimize", json={"dataset_id": ds_id, "time_limit_sec": 0.4})
        assert opt_r.status_code == 200

        alerts = client.get("/api/executive/alerts").json()
        assert alerts["critical_count"] >= 1
        assert any(a["category"] == "production" for a in alerts["alerts"])
        assert any(a["severity"] == "critical" for a in alerts["alerts"])

        diag = client.get("/api/system/diagnostics").json()
        assert diag["status"] == "healthy"
        assert diag["highs_lp_benchmark_ms"] >= 0.0
        assert diag["disk_free_gb"] > 0.0
