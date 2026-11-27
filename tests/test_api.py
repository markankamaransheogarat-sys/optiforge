"""End-to-end integration tests for OptiForge FastAPI endpoints & SSE stream."""

from __future__ import annotations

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
        # 1. Health & presets
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        ds_list = client.get("/api/datasets").json()
        assert len(ds_list) >= 3

        # 2. Upload CSV
        csv_bytes = (
            b"id,sku,family,base_duration_min,due_min,priority_weight\n"
            b"T1,SKU-1,FAM_A,40,120,250\n"
            b"T2,SKU-2,FAM_B,50,140,180\n"
            b"T3,SKU-3,FAM_A,30,100,300\n"
        )
        up = client.post(
            "/api/datasets/upload",
            files={"file": ("test_orders.csv", csv_bytes, "text/csv")},
        )
        assert up.status_code == 200
        ds_id = up.json()["id"]

        # 3. Sync optimize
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
        stream_url = async_start.json()["stream_url"]
        sse_res = client.get(stream_url)
        assert sse_res.status_code == 200
        assert "event: completed" in sse_res.text

        # 6. Neural train & benchmark
        tr = client.post(
            "/api/neural/train",
            json={"num_instances": 4, "epochs": 15, "include_stored_datasets": True},
        )
        assert tr.status_code == 200
        assert tr.json()["epochs"] == 15

        bench = client.post(f"/api/benchmark/{ds_id}?time_limit_sec=0.3")
        assert bench.status_code == 200
        assert len(bench.json()["results"]) == 6

        # 7. Paste tab-delimited Excel rows in Russian + 150-order FMCG stress optimize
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
