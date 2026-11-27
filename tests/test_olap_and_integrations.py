"""Tests for OLAP dimensions, MultiCube, version deltas, SQLite OLTP connector, and D01.01 logs."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.errors import SchemaImportError
from app.domain.models import JobSpec, MachineSpec, ProblemDataset
from app.engine.compiled import compile_problem
from app.engine.evaluator import build_detailed_schedule
from app.integrations.connectors import validate_readonly_sql
from app.main import create_app


def test_sql_readonly_guard_rejects_mutations() -> None:
    assert validate_readonly_sql("SELECT * FROM orders;") == "SELECT * FROM orders"
    with pytest.raises(SchemaImportError):
        validate_readonly_sql("DROP TABLE orders")
    with pytest.raises(SchemaImportError):
        validate_readonly_sql("SELECT 1; DELETE FROM orders")


def test_root_cause_wait_breakdown() -> None:
    ds = ProblemDataset(
        name="rc",
        machines=[
            MachineSpec(id="M1", name="Mix", maintenance_start_min=45.0, maintenance_end_min=90.0),
            MachineSpec(id="M2", name="Pack"),
        ],
        jobs=[
            JobSpec(
                id="J1", sku="Base", base_duration_min=40.0, due_min=60.0, allowed_machines=["M1"]
            ),
            JobSpec(
                id="J2",
                sku="Finish",
                base_duration_min=30.0,
                due_min=60.0,
                allowed_machines=["M2"],
                predecessor_ids=["J1"],
            ),
        ],
    )
    prob = compile_problem(ds)
    _, _, ops = build_detailed_schedule(prob, [[0], [1]])
    by_id = {o.job_id: o for o in ops}
    assert by_id["J2"].wait_predecessor_min == pytest.approx(40.0)
    assert by_id["J2"].tardiness_min == pytest.approx(10.0)
    assert "передела" in by_id["J2"].bottleneck_reason.lower()


def test_oltp_sqlite_import_logs_and_multicube_delta(tmp_path: Path) -> None:
    # Build external OLTP SQLite source DB with 2 valid rows + 1 bad row (duration=0)
    src_db = tmp_path / "external_erp.db"
    conn = sqlite3.connect(src_db)
    conn.execute(
        "CREATE TABLE erp_orders (id TEXT, sku TEXT, family TEXT, duration REAL, due REAL, priority REAL)"
    )
    conn.executemany(
        "INSERT INTO erp_orders VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("E-1", "Труба 50мм", "ПРОКАТ", 45.0, 120.0, 300.0),
            ("E-2", "Лист 2мм", "ПРОКАТ", 60.0, 150.0, 200.0),
            ("E-BAD", "Битая строка", "ПРОКАТ", -5.0, 100.0, 100.0),
        ],
    )
    conn.commit()
    conn.close()

    settings = Settings(
        data_dir=tmp_path / "app_data",
        db_path=tmp_path / "app_data" / "opt.db",
        neural_weights_path=tmp_path / "app_data" / "weights.npz",
    )
    with TestClient(create_app(settings)) as client:
        prev = client.post(
            "/api/integrations/sql/preview",
            json={
                "engine": "sqlite",
                "dsn": str(src_db),
                "query": "SELECT id, sku, family, duration, due, priority FROM erp_orders",
            },
        )
        assert prev.status_code == 200
        assert prev.json()["row_count"] == 3

        imp = client.post(
            "/api/integrations/sql/import",
            json={
                "engine": "sqlite",
                "dsn": str(src_db),
                "query": "SELECT id, sku, family, duration, due, priority FROM erp_orders",
                "dataset_name": "Выгрузка ERP",
            },
        )
        assert imp.status_code == 200
        ds_id = imp.json()["id"]
        assert len(imp.json()["jobs"]) == 2  # E-BAD captured in import_errors

        logs = client.get("/api/scripts/logs").json()
        assert len(logs) >= 1
        sql_log = logs[0]
        assert sql_log["error_count"] == 1
        errs = client.get(f"/api/scripts/logs/{sql_log['log_id']}/errors").json()
        assert len(errs) == 1
        assert errs[0]["row_num"] == 3

        # Run two versions and verify MultiCube Δ comparison + Flowchart
        r1 = client.post(
            "/api/optimize",
            json={"dataset_id": ds_id, "method": "edd", "time_limit_sec": 0.3, "workers": 1},
        ).json()
        r2 = client.post(
            "/api/optimize",
            json={"dataset_id": ds_id, "method": "alns", "time_limit_sec": 0.4, "workers": 1},
        ).json()

        mc = client.get(
            f"/api/olap/{ds_id}/multicube?run_id={r2['run_id']}&compare_run_id={r1['run_id']}"
        )
        assert mc.status_code == 200
        bundle = mc.json()
        assert bundle["dimensions"]["DIM_SKU"]["count"] == 2
        assert len(bundle["flowchart"]["stages"]) == 1
        assert bundle["version_delta"] is not None
        assert len(bundle["version_delta"]["kpi_deltas"]) >= 5
