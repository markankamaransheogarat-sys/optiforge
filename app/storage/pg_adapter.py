"""PostgreSQL production SaaS schema bootstrapper & live workspace sync via asyncpg."""

from __future__ import annotations

import json
from typing import Any

from app.storage.repository import OptiForgeRepository


async def bootstrap_postgres_schema(dsn: str) -> dict[str, Any]:
    """Connect to PostgreSQL via asyncpg and apply idempotent OptiForge SaaS DDL."""
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=8.0)
    try:
        ddl = OptiForgeRepository.get_postgres_migration_ddl()
        for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
            await conn.execute(stmt)
        await conn.execute(
            "INSERT INTO workspaces (id, name) VALUES ('default', 'Корпоративный контур (Default)') "
            "ON CONFLICT (id) DO NOTHING"
        )
        ver = await conn.fetchval("SELECT version()")
        return {"connected": True, "server_version": str(ver)}
    finally:
        await conn.close()


async def mirror_workspace_to_postgres(
    dsn: str,
    repo: OptiForgeRepository,
    workspace_id: str = "default",
) -> dict[str, Any]:
    """Replicate active workspace models, hypercubes & datasets into PostgreSQL JSONB tables."""
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=8.0)
    try:
        ddl = OptiForgeRepository.get_postgres_migration_ddl()
        for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
            await conn.execute(stmt)

        for ws in repo.list_workspaces():
            await conn.execute(
                "INSERT INTO workspaces (id, name) VALUES ($1, $2) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name",
                ws["id"],
                ws["name"],
            )

        ds_count = 0
        for d_sum in repo.list_datasets(workspace_id=workspace_id):
            ds = repo.get_dataset(d_sum.id)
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

        um_count = 0
        for u_sum in repo.list_universal_models(workspace_id=workspace_id):
            um, u_res = repo.get_universal_model(u_sum.id)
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
            hc, h_res = repo.get_hypercube(str(h_sum["id"]))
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

        return {
            "synced": True,
            "workspace_id": workspace_id,
            "datasets": ds_count,
            "universal_models": um_count,
            "hypercubes": hc_count,
        }
    finally:
        await conn.close()
