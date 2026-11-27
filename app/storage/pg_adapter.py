"""PostgreSQL production SaaS schema bootstrapper & health probe via asyncpg."""

from __future__ import annotations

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
