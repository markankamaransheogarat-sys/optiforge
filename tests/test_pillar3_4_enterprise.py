"""Tests for Pillar 3 & 4: Bi-Directional ERP Sync Pipelines, Write-Back, Optimistic Lock (409), Comments & PG Sync."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_optimistic_concurrency_409_and_collaboration_comments(tmp_path: Path) -> None:
    """Concurrent stale expected_version raises 409 Conflict; comments record @mentions & audit."""
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "occ.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        # 1. UniversalModel optimistic lock
        tmpl = dict(client.get("/api/universal/templates").json()[0], id="occ_u1")
        r1 = client.post("/api/universal/models", json=tmpl)
        assert r1.status_code == 200
        assert r1.json()["model"]["version_num"] == 1

        # Valid update with expected_version=1 bumps to v2
        m_v2 = dict(r1.json()["model"], expected_version=1, name="Updated v2")
        r2 = client.post("/api/universal/models", json=m_v2)
        assert r2.status_code == 200
        assert r2.json()["model"]["version_num"] == 2

        # Stale concurrent update with expected_version=1 -> 409 Conflict
        stale = dict(r2.json()["model"], expected_version=1, name="Stale overwrite")
        r_conflict = client.post("/api/universal/models", json=stale)
        assert r_conflict.status_code == 409

        # 2. HypercubeModel optimistic lock + cell comments
        hc = dict(client.get("/api/hypercubes/presets").json()[0], id="occ_hc1")
        rh1 = client.post("/api/hypercubes", json=hc)
        assert rh1.status_code == 200
        assert rh1.json()["hypercube"]["version_num"] == 1

        hc2 = dict(rh1.json()["hypercube"], expected_version=1, name="HC v2")
        rh2 = client.post("/api/hypercubes", json=hc2)
        assert rh2.status_code == 200
        assert rh2.json()["hypercube"]["version_num"] == 2

        hc_stale = dict(rh2.json()["hypercube"], expected_version=1)
        assert client.post("/api/hypercubes", json=hc_stale).status_code == 409

        # Cell collaboration comment
        r_com = client.post(
            "/api/comments",
            json={
                "entity_type": "hypercube",
                "entity_id": "occ_hc1",
                "cell_key": "SALES|Центр|М2",
                "body": "@cfo проверьте квоту отгрузки",
            },
        )
        assert r_com.status_code == 200
        coms = client.get("/api/comments?entity_type=hypercube&entity_id=occ_hc1").json()
        assert len(coms) == 1
        assert "@cfo" in coms[0]["body"]
        audit = client.get("/api/audit-trail").json()
        assert any(a["action"] == "COMMENT" for a in audit)


def test_bidirectional_erp_sync_pipeline_with_writeback_and_postgres_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scheduled ERP pipeline pulls SQLite -> optimizes ALNS -> POSTs writeback webhook + mirrors PG."""
    erp_db = tmp_path / "erp_pipe.db"
    conn = sqlite3.connect(erp_db)
    conn.execute("CREATE TABLE orders (id TEXT, sku TEXT, base_duration_min REAL, due_min REAL)")
    conn.execute("INSERT INTO orders VALUES ('P-1', 'Масло 82%', 35, 160)")
    conn.execute("INSERT INTO orders VALUES ('P-2', 'Кефир 2.5%', 40, 220)")
    conn.commit()
    conn.close()

    posted_writebacks: list[tuple[str, dict]] = []

    class _FakeWbResp:
        status_code = 202

        def raise_for_status(self) -> None:
            return None

    class _FakeHttpClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def __aenter__(self) -> _FakeHttpClient:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def post(self, url: str, *, json: dict, **_kwargs: object) -> _FakeWbResp:
            posted_writebacks.append((url, json))
            return _FakeWbResp()

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", _FakeHttpClient)

    pg_queries: list[str] = []

    class _FakePgConn:
        async def execute(self, sql: str, *_args: object) -> None:
            pg_queries.append(sql)

        async def fetchval(self, _sql: str) -> str:
            return "PostgreSQL 16.4"

        async def close(self) -> None:
            return None

    async def _fake_pg_connect(_dsn: str, **_kwargs: object) -> _FakePgConn:
        return _FakePgConn()

    import asyncpg

    monkeypatch.setattr(asyncpg, "connect", _fake_pg_connect)

    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "pipe.db",
        neural_weights_path=tmp_path / "nn.npz",
        allowed_sqlite_dir=tmp_path,
        database_url="postgresql://optiforge:pass@localhost:5432/optiforge",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        r_save = client.post(
            "/api/integrations/pipelines",
            json={
                "id": "pipe_1c_orders",
                "name": "Синк заказов 1С",
                "source_type": "sqlite",
                "url_or_dsn": str(erp_db),
                "query": "SELECT * FROM orders",
                "dataset_name": "План из пайплайна",
                "auto_reoptimize": True,
                "writeback_url": "https://erp.example.com/1c/writeback",
                "interval_min": 15,
            },
        )
        assert r_save.status_code == 200

        r_run = client.post("/api/integrations/pipelines/pipe_1c_orders/run")
        assert r_run.status_code == 200
        body = r_run.json()
        assert body["status"] == "OK"
        assert body["writeback_status"] == "HTTP 202"
        assert len(posted_writebacks) == 1
        assert len(posted_writebacks[0][1]["operations"]) == 2

        pipes = client.get("/api/integrations/pipelines").json()
        assert pipes[0]["last_status"] == "OK"

        # SSRF blocked on cloud metadata writeback URL
        client.post(
            "/api/integrations/pipelines",
            json={
                "id": "pipe_ssrf",
                "name": "Bad SSRF",
                "source_type": "sqlite",
                "url_or_dsn": str(erp_db),
                "query": "SELECT * FROM orders",
                "writeback_url": "http://169.254.169.254/latest/meta-data",
            },
        )
        assert client.post("/api/integrations/pipelines/pipe_ssrf/run").status_code == 422

        # Live workspace PostgreSQL mirror sync
        r_pg = client.post("/api/system/postgres-sync")
        assert r_pg.status_code == 200
        assert r_pg.json()["synced"] is True
        assert r_pg.json()["datasets"] == 1
        assert any("INSERT INTO datasets" in q for q in pg_queries)
