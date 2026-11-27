"""End-to-end integration tests for OptiForge FastAPI endpoints & SSE stream."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "test.db",
        neural_weights_path=tmp_path / "weights.npz",
    )
    app = create_app(settings)
    return TestClient(app)


def test_full_api_workflow(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # 1. Clean initial workspace + templates available separately
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"
        assert client.get("/api/datasets").json() == []

        templates = client.get("/api/templates").json()
        assert len(templates) >= 3
        blank = client.get("/api/templates/blank.xlsx")
        assert blank.status_code == 200
        assert blank.content[:2] == b"PK"

        # 2. Inspect + Commit mapped CSV upload with real dates and precedence
        csv_bytes = (
            b"OrderID,Product,Group,Minutes,StartAt,DueAt,PrevOrder\n"
            b"T1,Mix,A,40,01.12.2026 08:00,01.12.2026 10:00,\n"
            b"T2,Fill,B,50,01.12.2026 08:00,01.12.2026 11:00,T1\n"
            b"T3,Pack,A,30,01.12.2026 08:00,01.12.2026 10:30,\n"
        )
        insp = client.post(
            "/api/import/inspect",
            files={"file": ("factory.csv", csv_bytes, "text/csv")},
        )
        assert insp.status_code == 200
        insp_data = insp.json()
        sheet = insp_data["sheet_names"][0]

        spec = {
            "dataset_name": "Завод Тест",
            "jobs_sheet": sheet,
            "jobs_mapping": {
                "OrderID": "id",
                "Product": "sku",
                "Group": "family",
                "Minutes": "base_duration_min",
                "StartAt": "release_min",
                "DueAt": "due_min",
                "PrevOrder": "predecessor_ids",
            },
            "explicit_machine_ids": ["Л1", "Л2"],
            "default_setup_min": 0.0,
            "makespan_per_hour": 0.0,
        }
        up = client.post(
            "/api/import/commit",
            files={"file": ("factory.csv", csv_bytes, "text/csv")},
            data={"spec_json": json.dumps(spec)},
        )
        assert up.status_code == 200
        ds_id = up.json()["id"]
        assert up.json()["schedule_start_iso"] == "2026-12-01T08:00:00"

        # 3. Sync optimize (including precedence DAG)
        opt = client.post(
            "/api/optimize",
            json={
                "dataset_id": ds_id,
                "method": "neuro_alns",
                "time_limit_sec": 0.4,
                "workers": 1,
                "compare_baselines": True,
            },
        )
        assert opt.status_code == 200
        res = opt.json()
        assert res["validation"]["is_valid"] is True
        assert len(res["operations"]) == 3
        ops_by_id = {o["job_id"]: o for o in res["operations"]}
        assert ops_by_id["T2"]["start_min"] >= ops_by_id["T1"]["end_min"]
        run_id = res["run_id"]

        # 4. Export XLSX report
        exp = client.get(f"/api/runs/{run_id}/export.xlsx")
        assert exp.status_code == 200
        assert exp.content[:2] == b"PK"

        # 5. Async optimize + SSE stream
        async_start = client.post(
            "/api/optimize/async",
            json={
                "dataset_id": ds_id,
                "method": "alns",
                "time_limit_sec": 0.3,
                "workers": 1,
            },
        )
        assert async_start.status_code == 200
        sse_res = client.get(async_start.json()["stream_url"])
        assert sse_res.status_code == 200
        assert "event: completed" in sse_res.text

        # 6. Neural train & 7-method benchmark
        tr = client.post(
            "/api/neural/train",
            json={"num_instances": 4, "epochs": 15, "include_stored_datasets": True},
        )
        assert tr.status_code == 200
        assert tr.json()["epochs"] == 15

        bench = client.post(f"/api/benchmark/{ds_id}?time_limit_sec=0.3")
        assert bench.status_code == 200
        assert len(bench.json()["results"]) == 7

        # 7. Paste tab-delimited Excel rows + explicit load of 150-order template
        pasted = client.post(
            "/api/datasets/paste",
            json={
                "name": "Цех из Excel",
                "raw_text": (
                    "код\tтовар\tсемейство\tдлительность\tдедлайн\tприоритет\n"
                    "П-1\tКефир\tМОЛОКО\t30\t120\t20000\n"
                    "П-2\tЙогурт\tЯГОДЫ\t45\t150\t25000\n"
                ),
            },
        )
        assert pasted.status_code == 200
        assert len(pasted.json()["jobs"]) == 2

        loaded_tmpl = client.post("/api/templates/preset-fmcg-bottling/load")
        assert loaded_tmpl.status_code == 200
        fmcg_opt = client.post(
            "/api/optimize",
            json={
                "dataset_id": "preset-fmcg-bottling",
                "method": "neuro_alns",
                "time_limit_sec": 0.6,
                "workers": 1,
            },
        )
        assert fmcg_opt.status_code == 200
        fmcg_json = fmcg_opt.json()
        assert len(fmcg_json["operations"]) == 150
        assert fmcg_json["validation"]["is_valid"] is True
