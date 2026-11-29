"""Versioned database schema migration runner for SQLite and PostgreSQL."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any


def _sqlite_has_column(conn: sqlite3.Connection, table: str, col: str) -> bool:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    return col in cols


def _m001_workspace_columns_sqlite(conn: sqlite3.Connection) -> None:
    for tbl in (
        "datasets",
        "universal_models",
        "audit_trail",
        "script_logs",
        "optimization_runs",
    ):
        if not _sqlite_has_column(conn, tbl, "workspace_id"):
            conn.execute(
                f"ALTER TABLE {tbl} ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default'"
            )


def _m002_scenario_snapshots_sqlite(conn: sqlite3.Connection) -> None:
    if not _sqlite_has_column(conn, "universal_scenarios", "model_snapshot_json"):
        conn.execute("ALTER TABLE universal_scenarios ADD COLUMN model_snapshot_json TEXT")


def _m003_revoked_tokens_and_indexes_sqlite(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS revoked_tokens (
            jti TEXT PRIMARY KEY,
            username TEXT NOT NULL DEFAULT '',
            expires_at INTEGER NOT NULL,
            revoked_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_revoked_tokens_exp
        ON revoked_tokens(expires_at);
        CREATE INDEX IF NOT EXISTS idx_datasets_workspace
        ON datasets(workspace_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_runs_workspace
        ON optimization_runs(workspace_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_univ_workspace
        ON universal_models(workspace_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_hc_workspace
        ON hypercubes(workspace_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_api_keys_workspace
        ON api_keys(workspace_id, created_at DESC);
        """
    )
    # Backfill optimization_runs.workspace_id from parent dataset if missing/default
    conn.execute(
        """
        UPDATE optimization_runs
        SET workspace_id = (
            SELECT d.workspace_id FROM datasets d WHERE d.id = optimization_runs.dataset_id
        )
        WHERE EXISTS (
            SELECT 1 FROM datasets d WHERE d.id = optimization_runs.dataset_id AND d.workspace_id != optimization_runs.workspace_id
        )
        """
    )


def _m004_object_artifacts_sqlite(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS artifact_index (
            object_key TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            category TEXT NOT NULL DEFAULT 'general',
            content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            storage_backend TEXT NOT NULL DEFAULT 'local',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_artifact_workspace
        ON artifact_index(workspace_id, created_at DESC);
        """
    )


SQLITE_MIGRATIONS: tuple[tuple[str, str, Callable[[sqlite3.Connection], None]], ...] = (
    ("001", "Add workspace_id columns to core entities", _m001_workspace_columns_sqlite),
    ("002", "Add immutable scenario snapshot column", _m002_scenario_snapshots_sqlite),
    (
        "003",
        "Add revoked_tokens table and multi-tenant indexes",
        _m003_revoked_tokens_and_indexes_sqlite,
    ),
    ("004", "Add artifact_index table for S3/Local object metadata", _m004_object_artifacts_sqlite),
)


def apply_sqlite_migrations(conn: sqlite3.Connection) -> list[str]:
    """Run pending idempotent SQLite migrations and return applied version IDs."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    existing = {str(r[0]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    applied_now: list[str] = []
    now = datetime.now(UTC).isoformat()
    for version, name, fn in SQLITE_MIGRATIONS:
        if version in existing:
            continue
        fn(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, now),
        )
        applied_now.append(version)
    return applied_now


POSTGRES_MIGRATIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "001",
        "Initial core SaaS schema",
        (
            "CREATE TABLE IF NOT EXISTS workspaces (id VARCHAR(64) PRIMARY KEY, name TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS users (username VARCHAR(128) PRIMARY KEY, role VARCHAR(32) NOT NULL DEFAULT 'analyst', display_name TEXT NOT NULL DEFAULT '', password_hash TEXT NOT NULL, salt TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS kv_settings (key VARCHAR(255) PRIMARY KEY, value_json JSONB NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS datasets (id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', payload_json JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS optimization_runs (run_id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', dataset_id VARCHAR(64) NOT NULL, method VARCHAR(32) NOT NULL, total_cost DOUBLE PRECISION NOT NULL, runtime_sec DOUBLE PRECISION NOT NULL, payload_json JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS universal_models (id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', domain_category VARCHAR(32) NOT NULL, version_tag VARCHAR(64) NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', payload_json JSONB NOT NULL, last_result_json JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS universal_scenarios (scenario_id VARCHAR(64) PRIMARY KEY, model_id VARCHAR(64) NOT NULL, version_tag VARCHAR(64) NOT NULL, status VARCHAR(32) NOT NULL, solver_engine VARCHAR(32) NOT NULL, objective_value DOUBLE PRECISION NOT NULL, runtime_sec DOUBLE PRECISION NOT NULL, result_json JSONB NOT NULL, model_snapshot_json JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS hypercubes (id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', payload_json JSONB NOT NULL, last_result_json JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
        ),
    ),
    (
        "002",
        "Collaboration, RBAC, pipelines, UX builder & API keys",
        (
            "CREATE TABLE IF NOT EXISTS workspace_roles (username VARCHAR(128) NOT NULL, workspace_id VARCHAR(64) NOT NULL, role VARCHAR(32) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(username, workspace_id))",
            "CREATE TABLE IF NOT EXISTS universal_jobs (job_id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', kind VARCHAR(32) NOT NULL, status VARCHAR(32) NOT NULL, result_json JSONB, error TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), finished_at TIMESTAMPTZ)",
            "CREATE TABLE IF NOT EXISTS comments (id BIGSERIAL PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', entity_type VARCHAR(32) NOT NULL, entity_id VARCHAR(64) NOT NULL, cell_key TEXT NOT NULL DEFAULT '', author VARCHAR(128) NOT NULL, body TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS sync_pipelines (id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', name TEXT NOT NULL, payload_json JSONB NOT NULL, last_run_at TIMESTAMPTZ, last_status VARCHAR(32) NOT NULL DEFAULT 'IDLE', last_summary TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS ux_dashboards (id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', name TEXT NOT NULL, payload_json JSONB NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS process_chains (id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', name TEXT NOT NULL, payload_json JSONB NOT NULL, last_status VARCHAR(32) NOT NULL DEFAULT 'IDLE', last_summary TEXT NOT NULL DEFAULT '', updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS api_keys (key_id VARCHAR(64) PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', name TEXT NOT NULL, key_prefix VARCHAR(32) NOT NULL, key_hash VARCHAR(128) NOT NULL, role VARCHAR(32) NOT NULL, created_by VARCHAR(128) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), revoked BOOLEAN NOT NULL DEFAULT FALSE)",
            "CREATE TABLE IF NOT EXISTS audit_trail (id BIGSERIAL PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', entity_type VARCHAR(32) NOT NULL, entity_id VARCHAR(64) NOT NULL, actor VARCHAR(128) NOT NULL, action VARCHAR(32) NOT NULL, field TEXT NOT NULL DEFAULT '', old_value TEXT NOT NULL DEFAULT '', new_value TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
        ),
    ),
    (
        "003",
        "Revoked tokens, object artifacts & multi-tenant indexes",
        (
            "CREATE TABLE IF NOT EXISTS revoked_tokens (jti VARCHAR(64) PRIMARY KEY, username VARCHAR(128) NOT NULL DEFAULT '', expires_at BIGINT NOT NULL, revoked_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE TABLE IF NOT EXISTS artifact_index (object_key TEXT PRIMARY KEY, workspace_id VARCHAR(64) NOT NULL DEFAULT 'default', category VARCHAR(32) NOT NULL DEFAULT 'general', content_type VARCHAR(128) NOT NULL DEFAULT 'application/octet-stream', size_bytes BIGINT NOT NULL DEFAULT 0, storage_backend VARCHAR(32) NOT NULL DEFAULT 'local', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "CREATE INDEX IF NOT EXISTS idx_pg_datasets_ws ON datasets(workspace_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_pg_runs_ws ON optimization_runs(workspace_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_pg_univ_ws ON universal_models(workspace_id, updated_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_pg_hc_ws ON hypercubes(workspace_id, updated_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_pg_apikeys_hash ON api_keys(key_hash)",
        ),
    ),
)


async def apply_postgres_migrations(conn: Any) -> list[str]:
    """Run pending idempotent PostgreSQL DDL migrations via asyncpg connection."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version VARCHAR(32) PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    existing: set[str] = set()
    if hasattr(conn, "fetch"):
        rows = await conn.fetch("SELECT version FROM schema_migrations")
        existing = {str(r["version"]) for r in rows}
    applied_now: list[str] = []
    for version, name, statements in POSTGRES_MIGRATIONS:
        if version in existing:
            continue
        for stmt in statements:
            await conn.execute(stmt)
        if hasattr(conn, "fetch"):
            await conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES ($1, $2) ON CONFLICT (version) DO NOTHING",
                version,
                name,
            )
        applied_now.append(version)
    return applied_now


def render_postgres_full_ddl() -> str:
    """Render consolidated PostgreSQL schema DDL across all migrations."""
    parts: list[str] = []
    for _, _, statements in POSTGRES_MIGRATIONS:
        for stmt in statements:
            parts.append(f"{stmt};")
    return "\n".join(parts)
