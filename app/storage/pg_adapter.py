"""PostgreSQL production SaaS pool adapter, versioned migrations & full cluster sync via asyncpg."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from app.storage.migrations import apply_postgres_migrations
from app.storage.repository import OptiForgeRepository

logger = logging.getLogger("optiforge.postgres")


class PostgresClusterAdapter:
    """AsyncPG connection-pooled adapter for multi-node SaaS state persistence & hydration."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.pool: Any = None
        self.applied_migrations: list[str] = []
        self.server_version: str = ""

    @asynccontextmanager
    async def _acquire(self):
        import asyncpg

        if self.pool is not None:
            async with self.pool.acquire() as conn:
                yield conn
            return
        conn = await asyncpg.connect(self.dsn, timeout=8.0)
        try:
            yield conn
        finally:
            await conn.close()

    async def connect(self) -> dict[str, Any]:
        """Create asyncpg connection pool (or direct connect fallback) and run DDL migrations."""
        import asyncpg

        if self.pool is None:
            try:
                self.pool = await asyncpg.create_pool(
                    self.dsn,
                    min_size=1,
                    max_size=8,
                    command_timeout=15.0,
                    timeout=8.0,
                )
            except Exception:
                self.pool = None
        async with self._acquire() as conn:
            self.applied_migrations = await apply_postgres_migrations(conn)
            await conn.execute(
                "INSERT INTO workspaces (id, name) VALUES ('default', 'Корпоративный контур (Default)') "
                "ON CONFLICT (id) DO NOTHING"
            )
            self.server_version = str(await conn.fetchval("SELECT version()"))
        return {
            "connected": True,
            "mode": "postgres_pool" if self.pool is not None else "postgres_direct",
            "server_version": self.server_version,
            "applied_migrations": self.applied_migrations,
        }

    async def close(self) -> None:
        """Close asyncpg pool cleanly on app shutdown."""
        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    async def mirror_workspace(
        self,
        repo: OptiForgeRepository,
        workspace_id: str = "default",
    ) -> dict[str, Any]:
        """Replicate all workspace entities, auth records & artifacts to PostgreSQL."""
        async with self._acquire() as conn:
            await apply_postgres_migrations(conn)
            return await _sync_repo_to_pg_conn(conn, repo, workspace_id=workspace_id)

    async def hydrate_local_if_empty(self, repo: OptiForgeRepository) -> dict[str, int]:
        """Restore datasets/models/cubes/users from PostgreSQL when booting a stateless container."""
        restored = {
            "workspaces": 0,
            "users": 0,
            "datasets": 0,
            "universal_models": 0,
            "hypercubes": 0,
        }
        async with self._acquire() as conn:
            if not hasattr(conn, "fetch"):
                return restored
            for r in await conn.fetch("SELECT id, name FROM workspaces"):
                repo.create_workspace(str(r["id"]), str(r["name"]))
                restored["workspaces"] += 1

            if not repo.list_users():
                for u in await conn.fetch(
                    "SELECT username, role, display_name, password_hash, salt, created_at FROM users"
                ):
                    with repo._conn() as s_conn:
                        s_conn.execute(
                            "INSERT OR IGNORE INTO users (username, role, display_name, password_hash, salt, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                u["username"],
                                u["role"],
                                u["display_name"],
                                u["password_hash"],
                                u["salt"],
                                u["created_at"].isoformat(),
                            ),
                        )
                    restored["users"] += 1

            # Sync datasets/models/hypercubes if absent locally
            local_ds = {d.id for d in repo.list_datasets()}
            for r in await conn.fetch("SELECT id, workspace_id, payload_json FROM datasets"):
                if str(r["id"]) not in local_ds:
                    from app.domain.models import ProblemDataset

                    payload = r["payload_json"]
                    raw_s = payload if isinstance(payload, str) else json.dumps(payload)
                    repo.save_dataset(
                        ProblemDataset.model_validate_json(raw_s),
                        workspace_id=str(r["workspace_id"]),
                    )
                    restored["datasets"] += 1

            local_um = {m.id for m in repo.list_universal_models()}
            for r in await conn.fetch(
                "SELECT id, workspace_id, payload_json, last_result_json FROM universal_models"
            ):
                if str(r["id"]) not in local_um:
                    from app.universal.models import UniversalModel, UniversalSolveResult

                    raw_m = r["payload_json"]
                    m_s = raw_m if isinstance(raw_m, str) else json.dumps(raw_m)
                    raw_res = r["last_result_json"]
                    res_obj = None
                    if raw_res and raw_res != "null":
                        res_s = raw_res if isinstance(raw_res, str) else json.dumps(raw_res)
                        if res_s != "null":
                            res_obj = UniversalSolveResult.model_validate_json(res_s)
                    repo.save_universal_model(
                        UniversalModel.model_validate_json(m_s),
                        last_result=res_obj,
                        workspace_id=str(r["workspace_id"]),
                        bypass_lock=True,
                    )
                    restored["universal_models"] += 1

            local_hc = {str(h["id"]) for h in repo.list_hypercubes()}
            for r in await conn.fetch(
                "SELECT id, workspace_id, payload_json, last_result_json FROM hypercubes"
            ):
                if str(r["id"]) not in local_hc:
                    from app.universal.hypercube import HypercubeModel, HypercubeSolveResponse

                    raw_h = r["payload_json"]
                    h_s = raw_h if isinstance(raw_h, str) else json.dumps(raw_h)
                    raw_res = r["last_result_json"]
                    res_obj = None
                    if raw_res and raw_res != "null":
                        res_s = raw_res if isinstance(raw_res, str) else json.dumps(raw_res)
                        if res_s != "null":
                            res_obj = HypercubeSolveResponse.model_validate_json(res_s)
                    hc = HypercubeModel.model_validate_json(h_s).model_copy(
                        update={"workspace_id": str(r["workspace_id"]), "expected_version": None}
                    )
                    repo.save_hypercube(hc, last_result=res_obj)
                    restored["hypercubes"] += 1

        return restored


async def _sync_repo_to_pg_conn(
    conn: Any,
    repo: OptiForgeRepository,
    *,
    workspace_id: str = "default",
) -> dict[str, Any]:
    """Replicate workspaces, auth, datasets, runs, universal models, cubes & UX to Postgres."""
    for ws in repo.list_workspaces():
        await conn.execute(
            "INSERT INTO workspaces (id, name) VALUES ($1, $2) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name",
            ws["id"],
            ws["name"],
        )

    # Sync users and workspace roles
    with repo._conn() as s_conn:
        user_rows = s_conn.execute(
            "SELECT username, role, display_name, password_hash, salt FROM users"
        ).fetchall()
        key_rows = s_conn.execute(
            "SELECT key_id, workspace_id, name, key_prefix, key_hash, role, created_by, revoked FROM api_keys WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
        revoked_rows = s_conn.execute(
            "SELECT jti, username, expires_at FROM revoked_tokens"
        ).fetchall()
    for u in user_rows:
        await conn.execute(
            "INSERT INTO users (username, role, display_name, password_hash, salt) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (username) DO UPDATE SET role = EXCLUDED.role, display_name = EXCLUDED.display_name, password_hash = EXCLUDED.password_hash, salt = EXCLUDED.salt",
            u["username"],
            u["role"],
            u["display_name"],
            u["password_hash"],
            u["salt"],
        )
    for wr in repo.list_workspace_roles(workspace_id=workspace_id):
        await conn.execute(
            "INSERT INTO workspace_roles (username, workspace_id, role) VALUES ($1, $2, $3) "
            "ON CONFLICT (username, workspace_id) DO UPDATE SET role = EXCLUDED.role",
            wr["username"],
            wr["workspace_id"],
            wr["role"],
        )
    for ak in key_rows:
        await conn.execute(
            "INSERT INTO api_keys (key_id, workspace_id, name, key_prefix, key_hash, role, created_by, revoked) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) "
            "ON CONFLICT (key_id) DO UPDATE SET revoked = EXCLUDED.revoked",
            ak["key_id"],
            ak["workspace_id"],
            ak["name"],
            ak["key_prefix"],
            ak["key_hash"],
            ak["role"],
            ak["created_by"],
            bool(ak["revoked"]),
        )
    for rt in revoked_rows:
        await conn.execute(
            "INSERT INTO revoked_tokens (jti, username, expires_at) VALUES ($1, $2, $3) ON CONFLICT (jti) DO NOTHING",
            rt["jti"],
            rt["username"],
            int(rt["expires_at"]),
        )

    ds_count = 0
    for d_sum in repo.list_datasets(workspace_id=workspace_id):
        ds = repo.get_dataset(d_sum.id, workspace_id=workspace_id)
        await conn.execute(
            "INSERT INTO datasets (id, workspace_id, name, description, payload_json) "
            "VALUES ($1, $2, $3, $4, $5::jsonb) "
            "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description, payload_json = EXCLUDED.payload_json",
            ds.id or d_sum.id,
            workspace_id,
            ds.name,
            ds.description,
            ds.model_dump_json(),
        )
        ds_count += 1

    runs_count = 0
    for r_sum in repo.list_runs(workspace_id=workspace_id, limit=100):
        run_obj = repo.get_run(str(r_sum["run_id"]), workspace_id=workspace_id)
        await conn.execute(
            "INSERT INTO optimization_runs (run_id, workspace_id, dataset_id, method, total_cost, runtime_sec, payload_json) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb) ON CONFLICT (run_id) DO NOTHING",
            run_obj.run_id,
            workspace_id,
            run_obj.dataset_id,
            run_obj.method.value,
            float(run_obj.kpis.total_cost),
            float(run_obj.runtime_sec),
            run_obj.model_dump_json(),
        )
        runs_count += 1

    um_count = 0
    for u_sum in repo.list_universal_models(workspace_id=workspace_id):
        um, u_res = repo.get_universal_model(u_sum.id, workspace_id=workspace_id)
        await conn.execute(
            "INSERT INTO universal_models (id, workspace_id, domain_category, version_tag, name, description, payload_json, last_result_json) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb) "
            "ON CONFLICT (id) DO UPDATE SET version_tag = EXCLUDED.version_tag, name = EXCLUDED.name, payload_json = EXCLUDED.payload_json, last_result_json = EXCLUDED.last_result_json, updated_at = NOW()",
            um.id or u_sum.id,
            workspace_id,
            um.domain_category,
            um.version_tag,
            um.name,
            um.description,
            um.model_dump_json(),
            u_res.model_dump_json() if u_res else json.dumps(None),
        )
        um_count += 1

    hc_count = 0
    for h_sum in repo.list_hypercubes(workspace_id=workspace_id):
        hc, h_res = repo.get_hypercube(str(h_sum["id"]), workspace_id=workspace_id)
        await conn.execute(
            "INSERT INTO hypercubes (id, workspace_id, name, description, payload_json, last_result_json) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb) "
            "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, payload_json = EXCLUDED.payload_json, last_result_json = EXCLUDED.last_result_json, updated_at = NOW()",
            hc.id or str(h_sum["id"]),
            workspace_id,
            hc.name,
            hc.description,
            hc.model_dump_json(),
            h_res.model_dump_json() if h_res else json.dumps(None),
        )
        hc_count += 1

    ux_count = 0
    for dash in repo.list_ux_dashboards(workspace_id=workspace_id):
        await conn.execute(
            "INSERT INTO ux_dashboards (id, workspace_id, name, payload_json) VALUES ($1, $2, $3, $4::jsonb) "
            "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, payload_json = EXCLUDED.payload_json, updated_at = NOW()",
            str(dash["id"]),
            workspace_id,
            str(dash.get("name", "")),
            json.dumps(dash, ensure_ascii=False),
        )
        ux_count += 1

    for pipe in repo.list_sync_pipelines(workspace_id=workspace_id):
        await conn.execute(
            "INSERT INTO sync_pipelines (id, workspace_id, name, payload_json, last_status, last_summary) "
            "VALUES ($1, $2, $3, $4::jsonb, $5, $6) "
            "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, payload_json = EXCLUDED.payload_json, last_status = EXCLUDED.last_status, last_summary = EXCLUDED.last_summary, updated_at = NOW()",
            str(pipe["id"]),
            workspace_id,
            str(pipe.get("name", "")),
            json.dumps(pipe, ensure_ascii=False),
            str(pipe.get("last_status", "IDLE")),
            str(pipe.get("last_summary", "")),
        )

    return {
        "synced": True,
        "workspace_id": workspace_id,
        "datasets": ds_count,
        "runs": runs_count,
        "universal_models": um_count,
        "hypercubes": hc_count,
        "ux_dashboards": ux_count,
    }


async def bootstrap_postgres_schema(dsn: str) -> dict[str, Any]:
    """Connect to PostgreSQL via asyncpg and apply idempotent OptiForge SaaS migrations."""
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=8.0)
    try:
        applied = await apply_postgres_migrations(conn)
        await conn.execute(
            "INSERT INTO workspaces (id, name) VALUES ('default', 'Корпоративный контур (Default)') "
            "ON CONFLICT (id) DO NOTHING"
        )
        ver = await conn.fetchval("SELECT version()")
        return {
            "connected": True,
            "mode": "postgres_pool",
            "server_version": str(ver),
            "applied_migrations": applied,
        }
    finally:
        await conn.close()


async def mirror_workspace_to_postgres(
    dsn: str,
    repo: OptiForgeRepository,
    workspace_id: str = "default",
) -> dict[str, Any]:
    """Replicate active workspace models, hypercubes, datasets & auth tables into PostgreSQL."""
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=8.0)
    try:
        await apply_postgres_migrations(conn)
        return await _sync_repo_to_pg_conn(conn, repo, workspace_id=workspace_id)
    finally:
        await conn.close()
