"""Tests for Sparse N-D Hypercube, Rolling Carryover, Autonomous NL Compiler, SaaS Tenancy, Async Jobs & ERP Mapping."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.integrations.connectors import fetch_http_json_table
from app.main import create_app
from app.universal.hypercube import compile_and_solve_hypercube, list_hypercube_presets


def test_hypercube_rolling_carryover_and_treasury_cash_gap() -> None:
    """N-D Hypercube compiler solves S&OP stock carryover & Treasury cash gap accurately."""
    presets = list_hypercube_presets()
    sop = presets[0]
    res_sop = compile_and_solve_hypercube(sop)
    assert res_sop.status == "OPTIMAL"
    assert res_sop.total_variables == 4 * 6 * 3  # 4 slices x 6 periods x 3 continuous/rolling vars
    assert len(res_sop.period_totals) == 6

    # Verify strict rolling carryover: STOCK[t] == STOCK[t-1] + PROD[t] - SALES[t]
    by_slice: dict[str, list[dict[str, float]]] = {}
    for cell in res_sop.cells:
        by_slice.setdefault(cell.slice_key, []).append(cell.values)

    for s_key, rows in by_slice.items():
        init = sop.measures[2].initial_stock.get(s_key, sop.measures[2].initial_stock["default"])
        assert rows[0]["STOCK"] == pytest.approx(
            init + rows[0]["PROD"] - rows[0]["SALES"], abs=1e-3
        )
        for t in range(1, len(rows)):
            assert rows[t]["STOCK"] == pytest.approx(
                rows[t - 1]["STOCK"] + rows[t]["PROD"] - rows[t]["SALES"], abs=1e-3
            )
        # Derived AST formula check on gross margin
        assert rows[0]["MARGIN"] == pytest.approx(
            rows[0]["SALES"] * 85.0 - rows[0]["PROD"] * 42.0 - rows[0]["STOCK"] * 1.5,
            abs=1e-2,
        )

    # Treasury cash flow rolling gap check (Производство has -14 OCF in M2)
    treasury = presets[1]
    res_tr = compile_and_solve_hypercube(treasury)
    assert res_tr.status == "OPTIMAL"
    prod_rows = [c.values for c in res_tr.cells if c.slice_key == "Производство"]
    # Reserve requires CASH >= 6.0 each month -> negative cash gap in M2 forces positive credit draw
    assert all(r["CASH"] >= 5.999 for r in prod_rows)
    assert sum(r["CREDIT"] for r in prod_rows) > 0.0


def test_autonomous_nl_compiler_without_external_llm(tmp_path: Path) -> None:
    """Autonomous NLP-to-MILP compiler constructs fresh equations & hits exact HiGHS optimum with 0 LLM."""
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "nl.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        r = client.post(
            "/api/copilot/build-model",
            json={
                "prompt": "Смартфон прибыль 500, мин 10; Планшет прибыль 800; Станок максимум 120: Смартфон 2, Планшет 3",
                "domain_category": "production",
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["mode"] == "autonomous_nl_compiler"
        pr = body["preview_result"]
        assert pr["status"] == "OPTIMAL"
        # Optimum: Смартфон = 10 (min bound), Планшет = (120 - 20)/3 = 33.3333 -> obj = 5000 + 26666.67 = 31666.67
        assert pr["objective_value"] == pytest.approx(31666.6667, abs=0.1)


def test_multitenant_workspace_isolation_async_jobs_sso_and_erp_connector(tmp_path: Path) -> None:
    """Verify tenant isolation, background worker job queue, SSO header auth, Postgres DDL & ERP mapping."""
    # Seed sandbox SQLite ERP table using non-standard Russian 1C-style column names
    erp_db = tmp_path / "erp_1c.db"
    conn = sqlite3.connect(erp_db)
    conn.execute(
        "CREATE TABLE orders_1c (ЗаказКод TEXT, Изделие TEXT, ДлитМин REAL, ДедлайнМин REAL)"
    )
    conn.execute("INSERT INTO orders_1c VALUES ('1C-101', 'Творог 5%', 45, 180)")
    conn.execute("INSERT INTO orders_1c VALUES ('1C-102', 'Сметана 20%', 60, 240)")
    conn.commit()
    conn.close()

    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "saas.db",
        neural_weights_path=tmp_path / "nn.npz",
        require_auth=True,
        sso_trusted_header="X-Forwarded-User",
        sso_default_role="analyst",
        allowed_sqlite_dir=tmp_path,
    )
    app = create_app(cfg)
    sso_hdr = {"X-Forwarded-User": "ivan.petrov@holding.ru"}

    with TestClient(app) as client:
        # Unauthenticated blocked, trusted SSO header accepted
        assert client.get("/api/workspaces").status_code == 401
        r_ws_list = client.get("/api/workspaces", headers=sso_hdr)
        assert r_ws_list.status_code == 200

        # Create isolated tenant workspace 'siberia'
        assert (
            client.post(
                "/api/workspaces",
                headers=sso_hdr,
                json={"id": "siberia", "name": "Сибирский филиал"},
            ).status_code
            == 200
        )
        sib_hdr = {**sso_hdr, "X-Workspace-Id": "siberia"}

        # Save Hypercube inside 'siberia' and verify 'default' workspace stays isolated
        sop_cube = client.get("/api/hypercubes/presets", headers=sib_hdr).json()[0]
        sop_cube["id"] = "sib_sop_cube"
        r_save_hc = client.post("/api/hypercubes", headers=sib_hdr, json=sop_cube)
        assert r_save_hc.status_code == 200
        assert len(client.get("/api/hypercubes", headers=sib_hdr).json()) == 1
        assert len(client.get("/api/hypercubes", headers=sso_hdr).json()) == 0

        # Queue async Hypercube job on worker pool & poll completion
        r_job = client.post(
            "/api/universal/jobs",
            headers=sib_hdr,
            json={"kind": "hypercube", "hypercube": sop_cube},
        )
        assert r_job.status_code == 200
        job_id = r_job.json()["job_id"]
        job_res = None
        for _ in range(30):
            st = client.get(f"/api/universal/jobs/{job_id}", headers=sib_hdr).json()
            if st["status"] == "COMPLETED":
                job_res = st["result"]
                break
            time.sleep(0.05)
        assert job_res is not None
        assert job_res["status"] == "OPTIMAL"

        # Preview & Import ERP SQLite with custom Russian column field-mapping into 'siberia'
        r_prev = client.post(
            "/api/integrations/erp/preview",
            headers=sib_hdr,
            json={
                "source_type": "sqlite",
                "url_or_dsn": str(erp_db),
                "query": "SELECT * FROM orders_1c",
            },
        )
        assert r_prev.status_code == 200
        assert r_prev.json()["columns"] == ["ЗаказКод", "Изделие", "ДлитМин", "ДедлайнМин"]

        r_imp = client.post(
            "/api/integrations/erp/import-dataset",
            headers=sib_hdr,
            json={
                "source_type": "sqlite",
                "url_or_dsn": str(erp_db),
                "query": "SELECT * FROM orders_1c",
                "dataset_name": "Заказы из 1C ERP",
                "field_mapping": {
                    "ЗаказКод": "id",
                    "Изделие": "sku",
                    "ДлитМин": "base_duration_min",
                    "ДедлайнМин": "due_min",
                },
            },
        )
        assert r_imp.status_code == 200
        assert len(r_imp.json()["dataset"]["jobs"]) == 2
        assert len(client.get("/api/datasets", headers=sib_hdr).json()) == 1
        assert len(client.get("/api/datasets", headers=sso_hdr).json()) == 0

        # Architecture endpoint exposes Postgres DDL & SSO state
        arch = client.get("/api/system/architecture", headers=sib_hdr).json()
        assert arch["sso_enabled"] is True
        assert "CREATE TABLE IF NOT EXISTS hypercubes" in arch["postgres_ddl"]

        # Canvas coordinates persist per workspace
        r_put_c = client.put(
            "/api/ibp/canvas",
            headers=sib_hdr,
            json={
                "nodes": [{"id": "sales_sop", "title": "Sales", "x": 120, "y": 90, "color": "#000"}]
            },
        )
        assert r_put_c.status_code == 200
        assert client.get("/api/ibp/canvas", headers=sib_hdr).json()["nodes"][0]["x"] == 120.0

        # Audit trail, Cockpit & IBP Links remain isolated per workspace + support custom canvas block IDs
        tmpls = client.get("/api/universal/templates", headers=sib_hdr).json()
        m_sib = dict(tmpls[0], id="sib_model_1")
        assert client.post("/api/universal/models", headers=sib_hdr, json=m_sib).status_code == 200

        assert len(client.get("/api/audit-trail", headers=sib_hdr).json()) >= 1
        assert len(client.get("/api/audit-trail", headers=sso_hdr).json()) == 0
        sib_cockpit = client.get("/api/executive/cockpit", headers=sib_hdr).json()
        def_cockpit = client.get("/api/executive/cockpit", headers=sso_hdr).json()
        assert len(sib_cockpit["saved_models"]) == 1
        assert len(def_cockpit["saved_models"]) == 0

        r_links = client.put(
            "/api/ibp/links",
            headers=sib_hdr,
            json=[
                {
                    "id": "L_CUSTOM_NODE",
                    "name": "Custom Block -> FP&A",
                    "source_domain": "custom_hub_7",
                    "source_metric": "sum_vars",
                    "target_domain": "fpa",
                    "target_constraint_id": "CAP_SUPPLY",
                    "multiplier": 1.0,
                    "offset": 0.0,
                }
            ],
        )
        assert r_links.status_code == 200
        assert len(client.get("/api/ibp/links", headers=sib_hdr).json()) == 1
        assert len(client.get("/api/ibp/links", headers=sso_hdr).json()) == 4
        assert client.post("/api/ibp/cascade/run", headers=sib_hdr, json={}).status_code == 200


@pytest.mark.asyncio
async def test_odata_value_array_unwrap(monkeypatch: pytest.MonkeyPatch) -> None:
    """1C:ERP / OData {value: [...]} response envelope is cleanly unpacked."""

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "value": [{"id": "J1", "sku": "Cheese", "base_duration_min": 30, "due_min": 120}]
            }

    class _FakeClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def get(self, _url: str, **_kwargs: object) -> _FakeResp:
            return _FakeResp()

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    tbl = await fetch_http_json_table(
        url="https://example.com/1c/odata?$format=json", allow_private=True
    )
    assert tbl["row_count"] == 1
    assert tbl["rows"][0]["sku"] == "Cheese"
