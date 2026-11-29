"""Tests for Pillar 10: Production Backend Hardening, Security, Migrations, S3 & Redis."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.realtime import WorkspaceEventBus
from app.config import Settings
from app.domain.models import JobSpec, MachineSpec, ProblemDataset
from app.main import create_app
from app.universal.models import BusinessConstraint, DecisionVariable, UniversalModel


def _make_client(tmp_path: Path, **kwargs: object) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "p10.db",
        data_dir=tmp_path,
        neural_weights_path=tmp_path / "nn.npz",
        rate_limit_rpm=int(kwargs.pop("rate_limit_rpm", 0)),  # type: ignore[arg-type]
        login_rate_limit_rpm=int(kwargs.pop("login_rate_limit_rpm", 0)),  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )
    return TestClient(create_app(cfg))


def test_strict_workspace_idor_isolation(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        h_a = {"X-Workspace-Id": "tenant_a"}
        h_b = {"X-Workspace-Id": "tenant_b"}

        # 1. Dataset + optimization run in tenant_a cannot be read/deleted/run in tenant_b
        ds = ProblemDataset(
            id="ds_a_secret",
            name="Секретный цех A",
            machines=[MachineSpec(id="M1", name="Линия 1")],
            jobs=[JobSpec(id="J1", sku="SKU-A", base_duration_min=60, due_min=200)],
        )
        assert client.post("/api/datasets", headers=h_a, json=ds.model_dump()).status_code == 200
        opt = client.post(
            "/api/optimize",
            headers=h_a,
            json={"dataset_id": "ds_a_secret", "time_limit_sec": 0.3},
        )
        assert opt.status_code == 200
        run_id = opt.json()["run_id"]

        assert client.get("/api/datasets/ds_a_secret", headers=h_b).status_code == 404
        assert client.delete("/api/datasets/ds_a_secret", headers=h_b).status_code == 404
        assert client.get(f"/api/runs/{run_id}", headers=h_b).status_code == 404
        # Cross-tenant overwrite with same ID must be rejected
        ds_hijack = ds.model_copy(update={"name": "Hijacked"})
        assert (
            client.post("/api/datasets", headers=h_b, json=ds_hijack.model_dump()).status_code
            == 404
        )

        # 2. Universal model isolation
        um = UniversalModel(
            id="um_a_secret",
            name="Модель A",
            variables=[DecisionVariable(id="x", name="X", upper_bound=10, obj_coeff=2)],
            constraints=[
                BusinessConstraint(id="c1", name="C1", operator="<=", rhs=5, coefficients={"x": 1})
            ],
        )
        assert (
            client.post("/api/universal/models", headers=h_a, json=um.model_dump()).status_code
            == 200
        )
        assert client.get("/api/universal/models/um_a_secret", headers=h_b).status_code == 404
        assert client.delete("/api/universal/models/um_a_secret", headers=h_b).status_code == 404

        # 3. Hypercube & cross-cube link isolation
        cube_a = {
            "id": "hc_a_secret",
            "name": "Куб A",
            "periods": ["M1"],
            "measures": [
                {
                    "id": "REV",
                    "name": "Выручка",
                    "kind": "decision",
                    "upper_bound": 100,
                    "obj_coeff": 1,
                }
            ],
        }
        assert client.post("/api/hypercubes", headers=h_a, json=cube_a).status_code == 200
        assert client.get("/api/hypercubes/hc_a_secret", headers=h_b).status_code == 404

        cube_b_linked = {
            "name": "Куб B с попыткой утечки",
            "periods": ["M1"],
            "measures": [{"id": "INP", "name": "Вход", "kind": "parameter"}],
            "cube_links": [
                {
                    "source_cube_id": "hc_a_secret",
                    "source_measure_id": "REV",
                    "target_measure_id": "INP",
                }
            ],
        }
        r_leak = client.post("/api/hypercubes/solve", headers=h_b, json=cube_b_linked)
        assert r_leak.status_code == 422

        # 4. UX Dashboard & Process chain isolation
        dash = client.post("/api/ux/dashboards", headers=h_a, json={"id": "ux_a", "name": "UX A"})
        assert dash.status_code == 200
        assert client.delete("/api/ux/dashboards/ux_a", headers=h_b).status_code == 404


def test_session_logout_and_refresh_revocation(tmp_path: Path) -> None:
    with _make_client(
        tmp_path,
        require_auth=True,
        session_secret="super-strong-prod-secret-key-at-least-32-chars",
    ) as client:
        reg = client.post(
            "/api/auth/register-initial",
            json={"username": "admin", "password": "pw123456", "display_name": "Admin"},
        )
        assert reg.status_code == 200
        tok1 = reg.json()["token"]

        assert (
            client.get("/api/datasets", headers={"Authorization": f"Bearer {tok1}"}).status_code
            == 200
        )

        # Refresh rotates token and immediately revokes tok1
        ref = client.post("/api/auth/refresh", headers={"Authorization": f"Bearer {tok1}"})
        assert ref.status_code == 200
        tok2 = ref.json()["token"]
        assert tok2 != tok1
        assert (
            client.get("/api/datasets", headers={"Authorization": f"Bearer {tok1}"}).status_code
            == 401
        )
        assert (
            client.get("/api/datasets", headers={"Authorization": f"Bearer {tok2}"}).status_code
            == 200
        )

        # Logout revokes tok2 immediately
        lo = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok2}"})
        assert lo.status_code == 200
        assert (
            client.get("/api/datasets", headers={"Authorization": f"Bearer {tok2}"}).status_code
            == 401
        )


def test_rate_limiter_request_id_and_cors_headers(tmp_path: Path) -> None:
    with _make_client(
        tmp_path,
        rate_limit_rpm=4,
        login_rate_limit_rpm=2,
        cors_origins=("https://erp.company.ru",),
    ) as client:
        r1 = client.get(
            "/api/health",
            headers={"Origin": "https://erp.company.ru", "X-Request-Id": "trace-abc-123"},
        )
        assert r1.status_code == 200
        assert r1.headers.get("X-Request-Id") == "trace-abc-123"
        assert r1.headers.get("access-control-allow-origin") == "https://erp.company.ru"

        # Exceed login_rate_limit_rpm=2
        for _ in range(2):
            client.post("/api/auth/login", json={"username": "u", "password": "p"})
        r_429 = client.post("/api/auth/login", json={"username": "u", "password": "p"})
        assert r_429.status_code == 429
        assert "Retry-After" in r_429.headers

        m = client.get("/metrics")
        assert m.status_code == 200
        assert "optiforge_rate_limited_total 1" in m.text
        assert 'optiforge_http_requests_by_status{class="4xx"}' in m.text


def test_production_config_safety_fail_fast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPTIFORGE_SESSION_SECRET", raising=False)
    bad = Settings(env_mode="prod", db_path=tmp_path / "b.db", data_dir=tmp_path)
    with pytest.raises(RuntimeError, match="OPTIFORGE_SESSION_SECRET"):
        bad.validate_production_safety()

    monkeypatch.setenv("OPTIFORGE_SESSION_SECRET", "prod-secret-key-more-than-32-characters-long")
    good = Settings(
        env_mode="prod",
        require_auth=True,
        cors_origins=("https://epm.corp.local",),
        db_path=tmp_path / "g.db",
        data_dir=tmp_path,
    )
    good.validate_production_safety()


def test_hypercube_oom_dos_guard_and_storage_and_scheduler(tmp_path: Path) -> None:
    with _make_client(tmp_path, max_hypercube_cells=500) as client:
        # 20*20*20 = 8000 slices -> rejected BEFORE allocating product
        huge_cube = {
            "name": "DoS Cube",
            "periods": ["M1", "M2"],
            "dimensions": [
                {"id": f"D{i}", "name": f"D{i}", "members": [f"E{j}" for j in range(20)]}
                for i in range(4)
            ],
            "measures": [{"id": "X", "name": "X", "kind": "decision"}],
        }
        r = client.post("/api/hypercubes/solve", json=huge_cube)
        assert r.status_code == 422

        # Diagnostics shows applied SQLite migrations & ObjectStore status
        diag = client.get("/api/system/diagnostics").json()
        assert diag["status"] == "healthy"
        assert len(diag["schema_migrations"]) >= 4
        assert diag["object_store"]["backend"] == "local"

        # Board pack download indexes artifact into ObjectStore
        bp = client.get("/api/executive/board-pack?format=md&download=true")
        assert bp.status_code == 200
        arts = client.get("/api/storage/artifacts").json()
        assert any(a["category"] == "board_pack" for a in arts)
        st = client.get("/api/storage/status").json()
        assert st["artifact_count"] >= 1

        # Pipeline toggle & scheduler status
        pipe = client.post(
            "/api/integrations/pipelines",
            json={
                "name": "1C Hourly",
                "source_type": "rest_json",
                "url_or_dsn": "https://example.com/feed.json",
                "interval_min": 15,
                "enabled": True,
            },
        )
        assert pipe.status_code == 200
        pid = pipe.json()["id"]
        assert (
            client.get("/api/integrations/scheduler/status").json()["active_scheduled_pipelines"]
            == 1
        )
        toggled = client.post(f"/api/integrations/pipelines/{pid}/toggle", json={"enabled": False})
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False
        assert (
            client.get("/api/integrations/scheduler/status").json()["active_scheduled_pipelines"]
            == 0
        )


def test_redis_pubsub_bus_and_graceful_fallback() -> None:
    async def _check_bus(redis_url: str, *, expect_ok: bool) -> None:
        bus = WorkspaceEventBus(redis_url=redis_url)
        ok = await bus.start_redis()
        assert ok is expect_ok
        assert bus.redis_connected is expect_ok
        await bus.stop_redis()

    # 1. Invalid Redis URL falls back gracefully without raising
    asyncio.run(_check_bus("redis://127.0.0.1:59999/0", expect_ok=False))

    # 2. If redis-server binary exists locally, verify real Redis Pub/Sub connectivity
    redis_bin = shutil.which("redis-server")
    if redis_bin:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        proc = subprocess.Popen(  # noqa: S603
            [
                redis_bin,
                "--bind",
                "127.0.0.1",
                "--port",
                str(port),
                "--save",
                "",
                "--appendonly",
                "no",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(25):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.05)

            asyncio.run(_check_bus(f"redis://127.0.0.1:{port}/0", expect_ok=True))
        finally:
            proc.terminate()
            proc.wait(timeout=3)
