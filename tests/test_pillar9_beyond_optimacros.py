"""Tests for Pillar 9 (Beyond-Optimacros Tier-S):
1. Official Python Client SDK & Prometheus /metrics
2. Closed-Loop APS Shop-Floor -> FP&A Cash/EBITDA Hypercube Bridge
3. Scoped Revocable Service API Keys (ofk_...) & Workspace Enforcement
4. Multi-Currency FX Rate Engine & FX_RATE() AST Formula
"""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.models import JobSpec, MachineSpec, ProblemDataset
from app.main import create_app
from sdk import OptiForgeAPIError, OptiForgeClient


def _make_client(tmp_path: Path, *, require_auth: bool = False) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "p9.db",
        neural_weights_path=tmp_path / "nn.npz",
        require_auth=require_auth,
    )
    return TestClient(create_app(cfg))


def test_scoped_revocable_service_api_keys(tmp_path: Path) -> None:
    with _make_client(tmp_path, require_auth=True) as client:
        reg = client.post(
            "/api/auth/register-initial",
            json={"username": "cfo", "password": "secret123", "display_name": "CFO"},
        )
        assert reg.status_code == 200
        dir_tok = reg.json()["token"]
        dir_hdrs = {"Authorization": f"Bearer {dir_tok}"}

        # Issue an analyst key scoped to workspace 'default'
        k_resp = client.post(
            "/api/auth/api-keys",
            headers=dir_hdrs,
            json={"name": "1C-Connector", "role": "analyst"},
        )
        assert k_resp.status_code == 200, k_resp.text
        key_data = k_resp.json()
        assert key_data["secret_key"].startswith("ofk_")
        svc_hdrs = {"Authorization": f"Bearer {key_data['secret_key']}"}

        # Works inside allowed workspace 'default'
        assert client.get("/api/datasets", headers=svc_hdrs).status_code == 200

        # Blocked on another workspace 'plant_b' (403)
        r_cross = client.get(
            "/api/datasets",
            headers={**svc_hdrs, "X-Workspace-Id": "plant_b"},
        )
        assert r_cross.status_code == 403

        # Revoke key immediately -> subsequent access fails with 401
        rev = client.delete(f"/api/auth/api-keys/{key_data['key_id']}", headers=dir_hdrs)
        assert rev.status_code == 200
        assert client.get("/api/datasets", headers=svc_hdrs).status_code == 401


def test_closed_loop_aps_to_fpa_bridge(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        ds = ProblemDataset(
            name="Молочный цех",
            machines=[MachineSpec(id="LINE_1", name="Линия 1", hourly_cost=2500.0)],
            jobs=[
                JobSpec(id="J1", sku="Кефир", family="F1", base_duration_min=90, due_min=300),
                JobSpec(id="J2", sku="Творог", family="F2", base_duration_min=120, due_min=400),
            ],
        )
        ds_id = client.post("/api/datasets", json=ds.model_dump()).json()["id"]
        opt = client.post("/api/optimize", json={"dataset_id": ds_id, "time_limit_sec": 0.4})
        assert opt.status_code == 200

        bridge = client.post(
            f"/api/schedule/{ds_id}/sync-to-fpa",
            json={"revenue_per_order": 150_000.0},
        )
        assert bridge.status_code == 200, bridge.text
        body = bridge.json()
        assert body["total_aps_revenue_rub"] == 300_000.0
        assert body["cube_result"]["status"] == "OPTIMAL"
        # Verify generated FP&A cube persisted and has EBITDA + CASH_BAL cells
        saved_cubes = client.get("/api/hypercubes").json()
        assert any(c["id"] == body["cube_id"] for c in saved_cubes)
        assert any("EBITDA" in cell["values"] for cell in body["cube_result"]["cells"])


def test_multicurrency_fx_engine_and_prometheus_metrics(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        cube = {
            "name": "Мультивалютная выручка",
            "sense": "maximize",
            "periods": ["M1", "M2"],
            "base_currency": "RUB",
            "currency_dimension_id": "CUR",
            "fx_rates": {"USD": {"M1": 90.0, "M2": 100.0}},
            "dimensions": [{"id": "CUR", "name": "Валюта", "members": ["RUB", "USD"]}],
            "measures": [
                {
                    "id": "REV",
                    "name": "Выручка в валюте",
                    "kind": "decision",
                    "lower_bound": 10.0,
                    "upper_bound": 10.0,
                    "obj_coeff": 1.0,
                },
                {
                    "id": "REV_RUB_FORMULA",
                    "name": "Пересчёт по курсу (AST)",
                    "kind": "formula",
                    "formula_expr": "REV * FX_RATE()",
                },
            ],
        }
        r = client.post("/api/hypercubes/solve", json=cube)
        assert r.status_code == 200, r.text
        res = r.json()
        assert res["base_currency"] == "RUB"
        # M1 total = 10 RUB * 1 + 10 USD * 90 = 910; M2 total = 10 RUB + 10 USD * 100 = 1010
        assert res["fx_converted_totals"][0]["REV"] == 910.0
        assert res["fx_converted_totals"][1]["REV"] == 1010.0
        usd_m2 = next(c for c in res["cells"] if c["slice_key"] == "USD" and c["period"] == "M2")
        assert usd_m2["values"]["REV_RUB_FORMULA"] == 1000.0

        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert "optiforge_http_requests_total" in metrics.text
        assert "optiforge_datasets_total" in metrics.text


def test_official_python_sdk_against_live_server(tmp_path: Path) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    cfg = Settings(db_path=tmp_path / "sdk.db", neural_weights_path=tmp_path / "sdk_nn.npz")
    server = uvicorn.Server(
        uvicorn.Config(create_app(cfg), host="127.0.0.1", port=port, log_level="warning")
    )
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    try:
        for _ in range(40):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)

        with OptiForgeClient(f"http://127.0.0.1:{port}", workspace_id="default") as sdk:
            assert sdk.health()["status"] == "ok"
            diag = sdk.diagnostics()
            assert diag["status"] == "healthy"
            sol = sdk.solve_hypercube(
                {
                    "name": "SDK Cube",
                    "periods": ["M1"],
                    "measures": [
                        {
                            "id": "X",
                            "name": "X",
                            "kind": "decision",
                            "upper_bound": 25.0,
                            "obj_coeff": 4.0,
                        }
                    ],
                }
            )
            assert sol["objective_value"] == 100.0

            try:
                sdk.get_dataset("nonexistent-id-404")
                raise AssertionError("Expected OptiForgeAPIError on missing dataset")
            except OptiForgeAPIError as exc:
                assert exc.status_code == 404
    finally:
        server.should_exit = True
        th.join(timeout=3.0)
