"""SQLite (WAL mode) repository for datasets and optimization run artifacts."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.domain.errors import DatasetValidationError, OptimisticLockError, ResourceNotFoundError
from app.domain.models import DatasetSummary, OptimizationResult, ProblemDataset
from app.storage.migrations import apply_sqlite_migrations, render_postgres_full_ddl
from app.universal.hypercube import HypercubeModel, HypercubeSolveResponse
from app.universal.models import (
    AuditTrailEntry,
    CommentEntry,
    UniversalModel,
    UniversalModelSummary,
    UniversalScenarioRecord,
    UniversalSolveResult,
)


class OptiForgeRepository:
    """Thread-safe SQLite repository with WAL mode and JSON payload storage."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS datasets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS optimization_runs (
                    run_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    method TEXT NOT NULL,
                    total_cost REAL NOT NULL,
                    runtime_sec REAL NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_runs_dataset_created
                ON optimization_runs(dataset_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS script_logs (
                    log_id TEXT PRIMARY KEY,
                    dataset_id TEXT,
                    script_code TEXT NOT NULL,
                    script_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    username TEXT NOT NULL DEFAULT 'planner@optiforge',
                    status TEXT NOT NULL,
                    duration_sec REAL NOT NULL,
                    rows_processed INTEGER NOT NULL DEFAULT 0,
                    error_count INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS import_errors (
                    error_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    log_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    row_num INTEGER NOT NULL DEFAULT 0,
                    column_name TEXT NOT NULL DEFAULT '',
                    raw_value TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL,
                    FOREIGN KEY (log_id) REFERENCES script_logs(log_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_script_logs_created
                ON script_logs(created_at DESC);

                CREATE TABLE IF NOT EXISTS universal_models (
                    id TEXT PRIMARY KEY,
                    domain_category TEXT NOT NULL DEFAULT 'general',
                    version_tag TEXT NOT NULL DEFAULT 'План',
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    last_result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS universal_scenarios (
                    scenario_id TEXT PRIMARY KEY,
                    model_id TEXT NOT NULL,
                    version_tag TEXT NOT NULL,
                    status TEXT NOT NULL,
                    solver_engine TEXT NOT NULL,
                    objective_value REAL NOT NULL,
                    runtime_sec REAL NOT NULL,
                    result_json TEXT NOT NULL,
                    model_snapshot_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (model_id) REFERENCES universal_models(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_univ_scenarios_model
                ON universal_scenarios(model_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS kv_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    role TEXT NOT NULL DEFAULT 'analyst',
                    display_name TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_trail (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    field TEXT NOT NULL DEFAULT '',
                    old_value TEXT NOT NULL DEFAULT '',
                    new_value TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_audit_trail_created
                ON audit_trail(created_at DESC);

                CREATE TABLE IF NOT EXISTS workspaces (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS hypercubes (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    last_result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS workspace_roles (
                    username TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (username, workspace_id)
                );

                CREATE TABLE IF NOT EXISTS universal_jobs (
                    job_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS comments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    cell_key TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL,
                    body TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sync_pipelines (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    last_run_at TEXT,
                    last_status TEXT NOT NULL DEFAULT 'IDLE',
                    last_summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ux_dashboards (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS process_chains (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    last_status TEXT NOT NULL DEFAULT 'IDLE',
                    last_summary TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS api_keys (
                    key_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    name TEXT NOT NULL,
                    key_prefix TEXT NOT NULL,
                    key_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'analyst',
                    created_by TEXT NOT NULL DEFAULT 'director',
                    created_at TEXT NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            # Run versioned idempotent schema migrations (adds workspace_id, snapshots, revoked_tokens, indexes)
            apply_sqlite_migrations(conn)
            now = datetime.now(UTC).isoformat()
            conn.execute(
                "INSERT OR IGNORE INTO workspaces (id, name, created_at) VALUES (?, ?, ?)",
                ("default", "Корпоративный контур (Default)", now),
            )

    def seed_presets(self, presets: list[ProblemDataset]) -> None:
        """Insert built-in presets if not already stored."""
        for ds in presets:
            ds_id = ds.id or f"preset-{uuid.uuid4().hex[:8]}"
            ds_copy = ds.model_copy(update={"id": ds_id})
            with self._conn() as conn:
                row = conn.execute("SELECT id FROM datasets WHERE id = ?", (ds_id,)).fetchone()
                if row is None:
                    now = datetime.now(UTC).isoformat()
                    conn.execute(
                        "INSERT INTO datasets (id, name, description, payload_json, created_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            ds_id,
                            ds_copy.name,
                            ds_copy.description,
                            ds_copy.model_dump_json(),
                            now,
                        ),
                    )

    def save_dataset(
        self, dataset: ProblemDataset, workspace_id: str = "default"
    ) -> ProblemDataset:
        """Create or update a dataset and return it with assigned id."""
        ds_id = dataset.id or f"ds-{uuid.uuid4().hex[:10]}"
        saved = dataset.model_copy(update={"id": ds_id})
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT workspace_id FROM datasets WHERE id = ?", (ds_id,)
            ).fetchone()
            if existing is not None and existing["workspace_id"] != workspace_id:
                raise ResourceNotFoundError(
                    f"Dataset '{ds_id}' not found in workspace '{workspace_id}'"
                )
            conn.execute(
                """
                INSERT INTO datasets (id, workspace_id, name, description, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    payload_json = excluded.payload_json
                """,
                (ds_id, workspace_id, saved.name, saved.description, saved.model_dump_json(), now),
            )
        return saved

    def get_dataset(self, dataset_id: str, *, workspace_id: str | None = None) -> ProblemDataset:
        """Fetch a dataset by ID (optionally scoped to workspace_id) or raise ResourceNotFoundError."""
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT payload_json FROM datasets WHERE id = ? AND workspace_id = ?",
                    (dataset_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT payload_json FROM datasets WHERE id = ?", (dataset_id,)
                ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Dataset '{dataset_id}' not found")
        return ProblemDataset.model_validate_json(row["payload_json"])

    def list_datasets(self, workspace_id: str | None = None) -> list[DatasetSummary]:
        """List all persisted datasets with summary metrics."""
        with self._conn() as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT id, payload_json, created_at FROM datasets WHERE workspace_id = ? ORDER BY created_at DESC",
                    (workspace_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, payload_json, created_at FROM datasets ORDER BY created_at DESC"
                ).fetchall()
        summaries: list[DatasetSummary] = []
        for r in rows:
            ds = ProblemDataset.model_validate_json(r["payload_json"])
            total_base_hours = round(sum(j.base_duration_min for j in ds.jobs) / 60.0, 2)
            summaries.append(
                DatasetSummary(
                    id=r["id"],
                    name=ds.name,
                    description=ds.description,
                    machine_count=len(ds.machines),
                    job_count=len(ds.jobs),
                    setup_rule_count=len(ds.setup_rules),
                    material_count=len(ds.materials),
                    total_base_hours=total_base_hours,
                    created_at=r["created_at"],
                )
            )
        return summaries

    def delete_dataset(self, dataset_id: str, *, workspace_id: str | None = None) -> None:
        """Delete a dataset and cascading runs."""
        with self._conn() as conn:
            if workspace_id is not None:
                cur = conn.execute(
                    "DELETE FROM datasets WHERE id = ? AND workspace_id = ?",
                    (dataset_id, workspace_id),
                )
            else:
                cur = conn.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))
            if cur.rowcount == 0:
                raise ResourceNotFoundError(f"Dataset '{dataset_id}' not found")

    def save_run(
        self, result: OptimizationResult, *, workspace_id: str | None = None
    ) -> OptimizationResult:
        """Persist a completed optimization run."""
        with self._conn() as conn:
            ws = workspace_id
            if ws is None:
                row = conn.execute(
                    "SELECT workspace_id FROM datasets WHERE id = ?", (result.dataset_id,)
                ).fetchone()
                ws = str(row["workspace_id"]) if row else "default"
            conn.execute(
                """
                INSERT OR REPLACE INTO optimization_runs
                (run_id, workspace_id, dataset_id, method, total_cost, runtime_sec, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.run_id,
                    ws,
                    result.dataset_id,
                    result.method.value,
                    result.kpis.total_cost,
                    result.runtime_sec,
                    result.model_dump_json(),
                    result.created_at,
                ),
            )
        return result

    def get_run(self, run_id: str, *, workspace_id: str | None = None) -> OptimizationResult:
        """Fetch an optimization run by ID."""
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT payload_json FROM optimization_runs WHERE run_id = ? AND workspace_id = ?",
                    (run_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT payload_json FROM optimization_runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Optimization run '{run_id}' not found")
        return OptimizationResult.model_validate_json(row["payload_json"])

    def list_runs(
        self,
        dataset_id: str | None = None,
        limit: int = 25,
        *,
        workspace_id: str | None = None,
    ) -> list[dict]:
        """List recent optimization runs (compact summaries)."""
        with self._conn() as conn:
            if dataset_id and workspace_id is not None:
                rows = conn.execute(
                    "SELECT run_id, dataset_id, method, total_cost, runtime_sec, payload_json, created_at "
                    "FROM optimization_runs WHERE dataset_id = ? AND workspace_id = ? ORDER BY created_at DESC LIMIT ?",
                    (dataset_id, workspace_id, limit),
                ).fetchall()
            elif dataset_id:
                rows = conn.execute(
                    "SELECT run_id, dataset_id, method, total_cost, runtime_sec, payload_json, created_at "
                    "FROM optimization_runs WHERE dataset_id = ? ORDER BY created_at DESC LIMIT ?",
                    (dataset_id, limit),
                ).fetchall()
            elif workspace_id is not None:
                rows = conn.execute(
                    "SELECT run_id, dataset_id, method, total_cost, runtime_sec, payload_json, created_at "
                    "FROM optimization_runs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
                    (workspace_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT run_id, dataset_id, method, total_cost, runtime_sec, payload_json, created_at "
                    "FROM optimization_runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out: list[dict] = []
        for r in rows:
            payload = json.loads(r["payload_json"])
            out.append(
                {
                    "run_id": r["run_id"],
                    "dataset_id": r["dataset_id"],
                    "dataset_name": payload.get("dataset_name", ""),
                    "method": r["method"],
                    "total_cost": r["total_cost"],
                    "runtime_sec": r["runtime_sec"],
                    "improvement_vs_edd_pct": payload.get("improvement_vs_edd_pct", 0.0),
                    "on_time_pct": payload.get("kpis", {}).get("on_time_pct", 0.0),
                    "makespan_min": payload.get("kpis", {}).get("makespan_min", 0.0),
                    "is_valid": payload.get("validation", {}).get("is_valid", False),
                    "created_at": r["created_at"],
                }
            )
        return out

    def record_script_log(
        self,
        *,
        script_code: str,
        script_name: str,
        category: str,
        status: str,
        duration_sec: float,
        rows_processed: int = 0,
        dataset_id: str | None = None,
        username: str = "planner@optiforge.local",
        summary: str = "",
        errors: list[dict] | None = None,
    ) -> str:
        """Persist a script execution audit record and optional row-level import errors."""
        log_id = f"log-{uuid.uuid4().hex[:10]}"
        err_list = errors or []
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO script_logs
                (log_id, dataset_id, script_code, script_name, category, username,
                 status, duration_sec, rows_processed, error_count, summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    dataset_id,
                    script_code,
                    script_name,
                    category,
                    username,
                    status,
                    round(duration_sec, 3),
                    rows_processed,
                    len(err_list),
                    summary,
                    now,
                ),
            )
            for err in err_list[:500]:
                conn.execute(
                    """
                    INSERT INTO import_errors
                    (log_id, source_name, row_num, column_name, raw_value, message)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        log_id,
                        str(err.get("source_name") or ""),
                        int(err.get("row_num") or 0),
                        str(err.get("column_name") or ""),
                        str(err.get("raw_value") or ""),
                        str(err.get("message") or ""),
                    ),
                )
        return log_id

    def list_script_logs(self, limit: int = 50) -> list[dict]:
        """Fetch recent script execution logs for the D01.01 audit grid."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT log_id, dataset_id, script_code, script_name, category, username,
                       status, duration_sec, rows_processed, error_count, summary, created_at
                FROM script_logs
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_log_errors(self, log_id: str) -> list[dict]:
        """Fetch detailed row-level errors for a specific script log entry."""
        with self._conn() as conn:
            exists = conn.execute(
                "SELECT 1 FROM script_logs WHERE log_id = ?", (log_id,)
            ).fetchone()
            if exists is None:
                raise ResourceNotFoundError(f"Запись журнала '{log_id}' не найдена")
            rows = conn.execute(
                """
                SELECT error_id, log_id, source_name, row_num, column_name, raw_value, message
                FROM import_errors
                WHERE log_id = ?
                ORDER BY error_id ASC
                """,
                (log_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- Universal Models & Scenarios ----------

    def save_universal_model(
        self,
        model: UniversalModel,
        last_result: UniversalSolveResult | None = None,
        *,
        actor: str = "planner@optiforge.local",
        bypass_lock: bool = False,
        workspace_id: str = "default",
    ) -> UniversalModel:
        """Create or update a Universal Business Model in SQLite with lock & audit protection."""
        now = datetime.now(UTC).isoformat()
        model_id = model.id or f"univ-{uuid.uuid4().hex[:10]}"
        saved = model.model_copy(update={"id": model_id})
        payload_json = saved.model_dump_json()
        res_json = last_result.model_dump_json() if last_result is not None else None

        with self._conn() as conn:
            existing = conn.execute(
                "SELECT workspace_id, payload_json, created_at, last_result_json FROM universal_models WHERE id = ?",
                (model_id,),
            ).fetchone()
            next_version = 1
            if existing is not None:
                if existing["workspace_id"] != workspace_id:
                    raise ResourceNotFoundError(
                        f"Универсальная модель '{model_id}' не найдена в воркспейсе '{workspace_id}'"
                    )
                old_m = UniversalModel.model_validate_json(existing["payload_json"])
                if (
                    model.expected_version is not None
                    and model.expected_version != old_m.version_num
                ):
                    raise OptimisticLockError(
                        f"Конфликт версий: модель «{old_m.name}» уже обновлена до v{old_m.version_num} (у вас v{model.expected_version}). Перезагрузите модель."
                    )
                if not bypass_lock and old_m.workflow_status == "LOCKED":
                    raise DatasetValidationError(
                        f"Модель '{old_m.name}' заморожена (LOCKED) пользователем '{old_m.locked_by or 'director'}'. Снимите блокировку перед правкой."
                    )
                next_version = old_m.version_num + 1
            saved = saved.model_copy(update={"version_num": next_version, "expected_version": None})
            payload_json = saved.model_dump_json()
            created_at = existing["created_at"] if existing else now
            if res_json is None and existing is not None:
                res_json = existing["last_result_json"]

            conn.execute(
                """
                INSERT INTO universal_models
                (id, workspace_id, domain_category, version_tag, name, description,
                 payload_json, last_result_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    workspace_id=excluded.workspace_id,
                    domain_category=excluded.domain_category,
                    version_tag=excluded.version_tag,
                    name=excluded.name,
                    description=excluded.description,
                    payload_json=excluded.payload_json,
                    last_result_json=COALESCE(excluded.last_result_json, universal_models.last_result_json),
                    updated_at=excluded.updated_at
                """,
                (
                    model_id,
                    workspace_id,
                    saved.domain_category,
                    saved.version_tag,
                    saved.name,
                    saved.description,
                    payload_json,
                    res_json,
                    created_at,
                    now,
                ),
            )
            action_name = "UPDATE_MODEL" if existing is not None else "CREATE_MODEL"
            old_lbl = (
                f"{UniversalModel.model_validate_json(existing['payload_json']).version_tag} ({len(UniversalModel.model_validate_json(existing['payload_json']).variables)} перем.)"
                if existing is not None
                else "—"
            )
            conn.execute(
                """
                INSERT INTO audit_trail (workspace_id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    "universal_model",
                    model_id,
                    actor,
                    action_name,
                    saved.name,
                    old_lbl,
                    f"{saved.version_tag} [{saved.workflow_status}] ({len(saved.variables)} перем.)",
                    now,
                ),
            )
        return saved

    def get_universal_model(
        self, model_id: str, *, workspace_id: str | None = None
    ) -> tuple[UniversalModel, UniversalSolveResult | None]:
        """Fetch saved universal model and its latest solve result."""
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT payload_json, last_result_json FROM universal_models WHERE id = ? AND workspace_id = ?",
                    (model_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT payload_json, last_result_json FROM universal_models WHERE id = ?",
                    (model_id,),
                ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Универсальная модель '{model_id}' не найдена")
        model = UniversalModel.model_validate_json(row["payload_json"])
        last_res = (
            UniversalSolveResult.model_validate_json(row["last_result_json"])
            if row["last_result_json"]
            else None
        )
        return model, last_res

    def list_universal_models(self, workspace_id: str | None = None) -> list[UniversalModelSummary]:
        """List all persisted universal models ordered by most recently updated."""
        with self._conn() as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, domain_category, version_tag, name, description,
                           payload_json, last_result_json, updated_at
                    FROM universal_models
                    WHERE workspace_id = ?
                    ORDER BY updated_at DESC
                    """,
                    (workspace_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, domain_category, version_tag, name, description,
                           payload_json, last_result_json, updated_at
                    FROM universal_models
                    ORDER BY updated_at DESC
                    """
                ).fetchall()
        summaries: list[UniversalModelSummary] = []
        for row in rows:
            m = UniversalModel.model_validate_json(row["payload_json"])
            last_res = (
                UniversalSolveResult.model_validate_json(row["last_result_json"])
                if row["last_result_json"]
                else None
            )
            summaries.append(
                UniversalModelSummary(
                    id=row["id"],
                    domain_category=row["domain_category"],
                    version_tag=row["version_tag"],
                    workflow_status=m.workflow_status,
                    locked_by=m.locked_by,
                    version_num=m.version_num,
                    name=row["name"],
                    description=row["description"],
                    sense=m.sense,
                    variables_count=len(m.variables),
                    constraints_count=len(m.constraints),
                    last_status=last_res.status if last_res else None,
                    last_objective=last_res.objective_value if last_res else None,
                    last_engine=last_res.solver_engine if last_res else None,
                    updated_at=row["updated_at"],
                )
            )
        return summaries

    def delete_universal_model(self, model_id: str, *, workspace_id: str | None = None) -> None:
        """Delete a persisted universal model and its scenario history."""
        with self._conn() as conn:
            if workspace_id is not None:
                cur = conn.execute(
                    "DELETE FROM universal_models WHERE id = ? AND workspace_id = ?",
                    (model_id, workspace_id),
                )
            else:
                cur = conn.execute("DELETE FROM universal_models WHERE id = ?", (model_id,))
            if cur.rowcount == 0:
                raise ResourceNotFoundError(f"Универсальная модель '{model_id}' не найдена")

    def save_universal_scenario(
        self,
        model_id: str,
        result: UniversalSolveResult,
        model_snapshot: UniversalModel | None = None,
    ) -> UniversalScenarioRecord:
        """Record a versioned scenario run snapshot and update model's last result."""
        scenario_id = f"scn-{uuid.uuid4().hex[:10]}"
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            snap_json: str | None = (
                model_snapshot.model_dump_json() if model_snapshot is not None else None
            )
            if snap_json is None:
                m_row = conn.execute(
                    "SELECT payload_json FROM universal_models WHERE id = ?", (model_id,)
                ).fetchone()
                if m_row is not None:
                    snap_json = m_row["payload_json"]
            conn.execute(
                """
                INSERT INTO universal_scenarios
                (scenario_id, model_id, version_tag, status, solver_engine,
                 objective_value, runtime_sec, result_json, model_snapshot_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scenario_id,
                    model_id,
                    result.version_tag,
                    result.status,
                    result.solver_engine,
                    float(result.objective_value),
                    float(result.runtime_sec),
                    result.model_dump_json(),
                    snap_json,
                    now,
                ),
            )
            conn.execute(
                "UPDATE universal_models SET last_result_json = ?, updated_at = ? WHERE id = ?",
                (result.model_dump_json(), now, model_id),
            )
        return UniversalScenarioRecord(
            scenario_id=scenario_id,
            model_id=model_id,
            version_tag=result.version_tag,
            status=result.status,
            solver_engine=result.solver_engine,
            objective_value=float(result.objective_value),
            runtime_sec=float(result.runtime_sec),
            has_snapshot=snap_json is not None,
            created_at=now,
        )

    def list_universal_scenarios(
        self, model_id: str, limit: int = 20, *, workspace_id: str | None = None
    ) -> list[UniversalScenarioRecord]:
        """Return historical scenario runs for a saved universal model."""
        with self._conn() as conn:
            if workspace_id is not None:
                owner = conn.execute(
                    "SELECT workspace_id FROM universal_models WHERE id = ?", (model_id,)
                ).fetchone()
                if owner is None or owner["workspace_id"] != workspace_id:
                    raise ResourceNotFoundError(f"Универсальная модель '{model_id}' не найдена")
            rows = conn.execute(
                """
                SELECT scenario_id, model_id, version_tag, status, solver_engine,
                       objective_value, runtime_sec,
                       (model_snapshot_json IS NOT NULL) AS has_snapshot,
                       created_at
                FROM universal_scenarios
                WHERE model_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (model_id, limit),
            ).fetchall()
        return [
            UniversalScenarioRecord(**{**dict(r), "has_snapshot": bool(r["has_snapshot"])})
            for r in rows
        ]

    def restore_universal_scenario(
        self,
        model_id: str,
        scenario_id: str,
        *,
        actor: str = "planner@optiforge.local",
        workspace_id: str = "default",
    ) -> tuple[UniversalModel, UniversalSolveResult]:
        """Restore a UniversalModel back to an immutable historical scenario snapshot."""
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT model_id, version_tag, result_json, model_snapshot_json
                FROM universal_scenarios
                WHERE scenario_id = ?
                """,
                (scenario_id,),
            ).fetchone()
            if row is None or row["model_id"] != model_id:
                raise ResourceNotFoundError(
                    f"Снимок сценария '{scenario_id}' для модели '{model_id}' не найден"
                )
            if not row["model_snapshot_json"]:
                raise DatasetValidationError("Данный сценарий не содержит полного снимка модели")

            cur_row = conn.execute(
                "SELECT payload_json, workspace_id FROM universal_models WHERE id = ?",
                (model_id,),
            ).fetchone()
            if cur_row is None or cur_row["workspace_id"] != workspace_id:
                raise ResourceNotFoundError(f"Универсальная модель '{model_id}' не найдена")

            cur_model = UniversalModel.model_validate_json(cur_row["payload_json"])
            snap_model = UniversalModel.model_validate_json(row["model_snapshot_json"])
            snap_res = UniversalSolveResult.model_validate_json(row["result_json"])
            restored = snap_model.model_copy(
                update={
                    "id": model_id,
                    "version_num": cur_model.version_num + 1,
                    "expected_version": None,
                }
            )
            now = datetime.now(UTC).isoformat()
            conn.execute(
                """
                UPDATE universal_models
                SET domain_category = ?, version_tag = ?, name = ?, description = ?,
                    payload_json = ?, last_result_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    restored.domain_category,
                    restored.version_tag,
                    restored.name,
                    restored.description,
                    restored.model_dump_json(),
                    row["result_json"],
                    now,
                    model_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO audit_trail (workspace_id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cur_row["workspace_id"] or workspace_id,
                    "universal_model",
                    model_id,
                    actor,
                    "RESTORE_SNAPSHOT",
                    restored.name,
                    f"v{cur_model.version_num} ({cur_model.version_tag})",
                    f"v{restored.version_num} ({restored.version_tag} / {scenario_id})",
                    now,
                ),
            )
        return restored, snap_res

    def get_universal_scenario_result(self, scenario_id: str) -> UniversalSolveResult:
        """Fetch full solved result payload for a historical scenario snapshot."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT result_json FROM universal_scenarios WHERE scenario_id = ?",
                (scenario_id,),
            ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Сценарий '{scenario_id}' не найден")
        return UniversalSolveResult.model_validate_json(row["result_json"])

    # ---------- Settings KV & Users (RBAC) ----------

    def save_kv(self, key: str, value: object) -> None:
        """Persist arbitrary JSON-serializable setting (IBP links, OLAP formulas)."""
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json=excluded.value_json,
                    updated_at=excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), now),
            )

    def get_kv(self, key: str) -> object | None:
        """Retrieve stored JSON setting or None."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT value_json FROM kv_settings WHERE key = ?", (key,)
            ).fetchone()
        return json.loads(row["value_json"]) if row else None

    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
        return dk.hex()

    def upsert_user(
        self,
        username: str,
        password: str,
        role: str = "analyst",
        display_name: str = "",
    ) -> dict[str, str]:
        """Create or update an RBAC user with scrypt-hashed password."""
        clean_user = username.strip().lower()
        clean_role = role if role in ("director", "analyst", "viewer") else "analyst"
        salt = secrets.token_hex(16)
        pw_hash = self._hash_password(password, salt)
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO users (username, role, display_name, password_hash, salt, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET
                    role=excluded.role,
                    display_name=excluded.display_name,
                    password_hash=excluded.password_hash,
                    salt=excluded.salt
                """,
                (clean_user, clean_role, display_name or clean_user, pw_hash, salt, now),
            )
        return {
            "username": clean_user,
            "role": clean_role,
            "display_name": display_name or clean_user,
        }

    def verify_user(self, username: str, password: str) -> dict[str, str] | None:
        """Verify user credentials and return public profile if valid."""
        clean_user = username.strip().lower()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT username, role, display_name, password_hash, salt FROM users WHERE username = ?",
                (clean_user,),
            ).fetchone()
        if row is None:
            return None
        cand_hash = self._hash_password(password, row["salt"])
        if not hmac.compare_digest(cand_hash, row["password_hash"]):
            return None
        return {
            "username": row["username"],
            "role": row["role"],
            "display_name": row["display_name"],
        }

    def list_users(self) -> list[dict[str, str]]:
        """List non-sensitive user metadata."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT username, role, display_name, created_at FROM users ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def record_audit(
        self,
        *,
        entity_type: str,
        entity_id: str,
        actor: str,
        action: str,
        field: str = "",
        old_value: str = "",
        new_value: str = "",
        workspace_id: str = "default",
    ) -> None:
        """Append immutable cell/governance audit entry."""
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO audit_trail (workspace_id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    entity_type,
                    entity_id,
                    actor,
                    action,
                    field,
                    old_value,
                    new_value,
                    now,
                ),
            )

    def list_audit_trail(
        self, limit: int = 50, workspace_id: str | None = None
    ) -> list[AuditTrailEntry]:
        """Fetch latest cell & workflow governance audit trail entries."""
        with self._conn() as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at
                    FROM audit_trail
                    WHERE workspace_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (workspace_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at
                    FROM audit_trail
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [AuditTrailEntry(**dict(r)) for r in rows]

    # ---------- Multi-Tenant Workspaces & N-D Hypercubes ----------

    def list_workspaces(self) -> list[dict[str, str]]:
        """List all isolated workspaces (tenants / business units)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, name, created_at FROM workspaces ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_workspace(self, workspace_id: str, name: str) -> dict[str, str]:
        """Create or rename an isolated workspace cleanly."""
        clean_id = "".join(c for c in workspace_id.strip() if c.isalnum() or c in ("_", "-"))[:64]
        if not clean_id:
            raise DatasetValidationError("ID воркспейса должен содержать латинские буквы или цифры")
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO workspaces (id, name, created_at) VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name = excluded.name
                """,
                (clean_id, name.strip() or clean_id, now),
            )
        return {"id": clean_id, "name": name.strip() or clean_id, "created_at": now}

    def save_hypercube(
        self,
        cube: HypercubeModel,
        last_result: HypercubeSolveResponse | None = None,
        *,
        actor: str = "planner@optiforge.local",
    ) -> HypercubeModel:
        """Persist an N-dimensional hypercube blueprint & optional solve result."""
        now = datetime.now(UTC).isoformat()
        cid = cube.id or f"cube-{uuid.uuid4().hex[:10]}"
        saved = cube.model_copy(update={"id": cid})
        res_json = last_result.model_dump_json() if last_result is not None else None
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT workspace_id, payload_json, created_at, last_result_json FROM hypercubes WHERE id = ?",
                (cid,),
            ).fetchone()
            next_version = 1
            if existing is not None:
                if existing["workspace_id"] != saved.workspace_id:
                    raise ResourceNotFoundError(
                        f"Гиперкуб '{cid}' не найден в воркспейсе '{saved.workspace_id}'"
                    )
                old_c = HypercubeModel.model_validate_json(existing["payload_json"])
                if cube.expected_version is not None and cube.expected_version != old_c.version_num:
                    raise OptimisticLockError(
                        f"Конфликт версий: гиперкуб «{old_c.name}» уже обновлён до v{old_c.version_num} (у вас v{cube.expected_version}). Перезагрузите куб."
                    )
                next_version = old_c.version_num + 1
            saved = saved.model_copy(update={"version_num": next_version, "expected_version": None})
            created_at = existing["created_at"] if existing else now
            if res_json is None and existing is not None:
                res_json = existing["last_result_json"]
            conn.execute(
                """
                INSERT INTO hypercubes
                (id, workspace_id, name, description, payload_json, last_result_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    workspace_id=excluded.workspace_id,
                    name=excluded.name,
                    description=excluded.description,
                    payload_json=excluded.payload_json,
                    last_result_json=COALESCE(excluded.last_result_json, hypercubes.last_result_json),
                    updated_at=excluded.updated_at
                """,
                (
                    cid,
                    saved.workspace_id,
                    saved.name,
                    saved.description,
                    saved.model_dump_json(),
                    res_json,
                    created_at,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO audit_trail (workspace_id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    saved.workspace_id,
                    "hypercube",
                    cid,
                    actor,
                    "UPDATE_CUBE" if existing else "CREATE_CUBE",
                    saved.name,
                    "—",
                    f"{len(saved.dimensions)}D × {len(saved.periods)} пер. ({len(saved.measures)} показ.)",
                    now,
                ),
            )
        return saved

    def get_hypercube(
        self, cube_id: str, *, workspace_id: str | None = None
    ) -> tuple[HypercubeModel, HypercubeSolveResponse | None]:
        """Fetch saved HypercubeModel and its last solve snapshot."""
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT payload_json, last_result_json FROM hypercubes WHERE id = ? AND workspace_id = ?",
                    (cube_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT payload_json, last_result_json FROM hypercubes WHERE id = ?",
                    (cube_id,),
                ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Гиперкуб '{cube_id}' не найден")
        cube = HypercubeModel.model_validate_json(row["payload_json"])
        res = (
            HypercubeSolveResponse.model_validate_json(row["last_result_json"])
            if row["last_result_json"]
            else None
        )
        return cube, res

    def list_hypercubes(self, workspace_id: str | None = None) -> list[dict[str, str | int]]:
        """List saved multi-dimensional hypercubes scoped optionally by workspace."""
        with self._conn() as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT id, workspace_id, name, description, payload_json, updated_at FROM hypercubes WHERE workspace_id = ? ORDER BY updated_at DESC",
                    (workspace_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, workspace_id, name, description, payload_json, updated_at FROM hypercubes ORDER BY updated_at DESC"
                ).fetchall()
        out: list[dict[str, str | int]] = []
        for r in rows:
            c = HypercubeModel.model_validate_json(r["payload_json"])
            out.append(
                {
                    "id": r["id"],
                    "workspace_id": r["workspace_id"],
                    "name": r["name"],
                    "description": r["description"],
                    "dimensions_count": len(c.dimensions),
                    "periods_count": len(c.periods),
                    "measures_count": len(c.measures),
                    "updated_at": r["updated_at"],
                }
            )
        return out

    # ---------- Per-Workspace RBAC & Persistent Universal Job Queue ----------

    def set_workspace_role(self, username: str, workspace_id: str, role: str) -> dict[str, str]:
        """Assign tenant-scoped RBAC role override for a user."""
        clean_user = username.strip().lower()
        clean_role = role if role in ("director", "analyst", "viewer") else "analyst"
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO workspace_roles (username, workspace_id, role, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(username, workspace_id) DO UPDATE SET role = excluded.role
                """,
                (clean_user, workspace_id, clean_role, now),
            )
        return {"username": clean_user, "workspace_id": workspace_id, "role": clean_role}

    def get_workspace_role(self, username: str, workspace_id: str) -> str | None:
        """Fetch explicit tenant-scoped RBAC role override if configured."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT role FROM workspace_roles WHERE username = ? AND workspace_id = ?",
                (username.strip().lower(), workspace_id),
            ).fetchone()
        return str(row["role"]) if row else None

    def list_workspace_roles(self, workspace_id: str | None = None) -> list[dict[str, str]]:
        """List workspace RBAC assignments."""
        with self._conn() as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT username, workspace_id, role, created_at FROM workspace_roles WHERE workspace_id = ? ORDER BY username ASC",
                    (workspace_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT username, workspace_id, role, created_at FROM workspace_roles ORDER BY workspace_id, username ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def save_universal_job(
        self,
        *,
        job_id: str,
        workspace_id: str,
        kind: str,
        status: str,
        result_json: str | None = None,
        error: str | None = None,
        created_at: str | None = None,
        finished_at: str | None = None,
    ) -> None:
        """Persist background worker job status and output payload."""
        now = created_at or datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO universal_jobs
                (job_id, workspace_id, kind, status, result_json, error, created_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status=excluded.status,
                    result_json=COALESCE(excluded.result_json, universal_jobs.result_json),
                    error=excluded.error,
                    finished_at=excluded.finished_at
                """,
                (job_id, workspace_id, kind, status, result_json, error, now, finished_at),
            )

    def get_universal_job(
        self, job_id: str, *, workspace_id: str | None = None
    ) -> dict[str, object] | None:
        """Load persisted background worker job record by job_id."""
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT job_id, workspace_id, kind, status, result_json, error, created_at, finished_at FROM universal_jobs WHERE job_id = ? AND workspace_id = ?",
                    (job_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT job_id, workspace_id, kind, status, result_json, error, created_at, finished_at FROM universal_jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
        if row is None:
            return None
        return {
            "job_id": row["job_id"],
            "workspace_id": row["workspace_id"],
            "kind": row["kind"],
            "status": row["status"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error"],
            "created_at": row["created_at"],
            "finished_at": row["finished_at"],
        }

    def list_universal_jobs(
        self, workspace_id: str | None = None, limit: int = 20
    ) -> list[dict[str, object]]:
        """List recent background worker jobs."""
        with self._conn() as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT job_id, workspace_id, kind, status, error, created_at, finished_at FROM universal_jobs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
                    (workspace_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT job_id, workspace_id, kind, status, error, created_at, finished_at FROM universal_jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # ---------- Collaboration Comments & Scheduled Sync Pipelines ----------

    def add_comment(
        self,
        *,
        workspace_id: str,
        entity_type: str,
        entity_id: str,
        cell_key: str,
        author: str,
        body: str,
    ) -> CommentEntry:
        """Store a collaboration comment / @mention and log to audit trail."""
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO comments (workspace_id, entity_type, entity_id, cell_key, author, body, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (workspace_id, entity_type, entity_id, cell_key, author, body, now),
            )
            cid = int(cur.lastrowid or 0)
            conn.execute(
                """
                INSERT INTO audit_trail (workspace_id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    entity_type,
                    entity_id,
                    author,
                    "COMMENT",
                    cell_key or entity_id,
                    "—",
                    body[:80],
                    now,
                ),
            )
        return CommentEntry(
            id=cid,
            workspace_id=workspace_id,
            entity_type=entity_type,
            entity_id=entity_id,
            cell_key=cell_key,
            author=author,
            body=body,
            created_at=now,
        )

    def list_comments(
        self,
        *,
        workspace_id: str,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 50,
    ) -> list[CommentEntry]:
        """List collaboration comments filtered by workspace and optional entity."""
        with self._conn() as conn:
            if entity_type and entity_id:
                rows = conn.execute(
                    """
                    SELECT id, workspace_id, entity_type, entity_id, cell_key, author, body, created_at
                    FROM comments
                    WHERE workspace_id = ? AND entity_type = ? AND entity_id = ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (workspace_id, entity_type, entity_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, workspace_id, entity_type, entity_id, cell_key, author, body, created_at
                    FROM comments
                    WHERE workspace_id = ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (workspace_id, limit),
                ).fetchall()
        return [CommentEntry(**dict(r)) for r in rows]

    def save_sync_pipeline(self, pipeline: dict[str, object]) -> dict[str, object]:
        """Save or update a scheduled bi-directional ERP sync pipeline."""
        now = datetime.now(UTC).isoformat()
        pid = str(pipeline.get("id") or f"pipe-{uuid.uuid4().hex[:8]}")
        ws = str(pipeline.get("workspace_id") or "default")
        name = str(pipeline.get("name") or "Авто-синхронизация ERP")
        payload = {**pipeline, "id": pid, "workspace_id": ws, "name": name}
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT workspace_id, created_at, last_run_at, last_status, last_summary FROM sync_pipelines WHERE id = ?",
                (pid,),
            ).fetchone()
            if existing is not None and existing["workspace_id"] != ws:
                raise ResourceNotFoundError(f"Пайплайн '{pid}' не найден в воркспейсе '{ws}'")
            created_at = existing["created_at"] if existing else now
            last_run = existing["last_run_at"] if existing else None
            last_st = existing["last_status"] if existing else "IDLE"
            last_sum = existing["last_summary"] if existing else ""
            conn.execute(
                """
                INSERT INTO sync_pipelines
                (id, workspace_id, name, payload_json, last_run_at, last_status, last_summary, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    workspace_id=excluded.workspace_id,
                    name=excluded.name,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
                """,
                (
                    pid,
                    ws,
                    name,
                    json.dumps(payload, ensure_ascii=False),
                    last_run,
                    last_st,
                    last_sum,
                    created_at,
                    now,
                ),
            )
        return {
            **payload,
            "last_run_at": last_run,
            "last_status": last_st,
            "last_summary": last_sum,
        }

    def list_sync_pipelines(self, workspace_id: str | None = None) -> list[dict[str, object]]:
        """List saved bi-directional ERP sync pipelines."""
        with self._conn() as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT payload_json, last_run_at, last_status, last_summary FROM sync_pipelines WHERE workspace_id = ? ORDER BY updated_at DESC",
                    (workspace_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json, last_run_at, last_status, last_summary FROM sync_pipelines ORDER BY updated_at DESC"
                ).fetchall()
        out = []
        for r in rows:
            p = json.loads(r["payload_json"])
            p["last_run_at"] = r["last_run_at"]
            p["last_status"] = r["last_status"]
            p["last_summary"] = r["last_summary"]
            out.append(p)
        return out

    def get_sync_pipeline(
        self, pipeline_id: str, *, workspace_id: str | None = None
    ) -> dict[str, object]:
        """Fetch one sync pipeline by ID or raise ResourceNotFoundError."""
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT payload_json, last_run_at, last_status, last_summary FROM sync_pipelines WHERE id = ? AND workspace_id = ?",
                    (pipeline_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT payload_json, last_run_at, last_status, last_summary FROM sync_pipelines WHERE id = ?",
                    (pipeline_id,),
                ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Пайплайн '{pipeline_id}' не найден")
        p = json.loads(row["payload_json"])
        p["last_run_at"] = row["last_run_at"]
        p["last_status"] = row["last_status"]
        p["last_summary"] = row["last_summary"]
        return p

    def toggle_sync_pipeline(
        self, pipeline_id: str, enabled: bool, *, workspace_id: str | None = None
    ) -> dict[str, object]:
        """Enable or pause a scheduled ERP sync pipeline."""
        p = self.get_sync_pipeline(pipeline_id, workspace_id=workspace_id)
        p["enabled"] = bool(enabled)
        return self.save_sync_pipeline(p)

    def update_sync_pipeline_status(self, pipeline_id: str, status: str, summary: str) -> None:
        """Record execution result of an ERP sync pipeline run."""
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE sync_pipelines SET last_run_at = ?, last_status = ?, last_summary = ?, updated_at = ? WHERE id = ?",
                (now, status, summary, now, pipeline_id),
            )

    def save_ux_dashboard(self, payload: dict[str, object]) -> dict[str, object]:
        """Persist a custom user-built UX dashboard layout."""
        now = datetime.now(UTC).isoformat()
        did = str(payload.get("id") or f"ux-{uuid.uuid4().hex[:8]}")
        ws = str(payload.get("workspace_id") or "default")
        name = str(payload.get("name") or "Новый UX-дашборд")
        clean = {**payload, "id": did, "workspace_id": ws, "name": name, "updated_at": now}
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT workspace_id FROM ux_dashboards WHERE id = ?", (did,)
            ).fetchone()
            if existing is not None and existing["workspace_id"] != ws:
                raise ResourceNotFoundError(f"Дашборд '{did}' не найден в воркспейсе '{ws}'")
            conn.execute(
                """
                INSERT INTO ux_dashboards (id, workspace_id, name, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    workspace_id=excluded.workspace_id,
                    name=excluded.name,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
                """,
                (did, ws, name, json.dumps(clean, ensure_ascii=False), now),
            )
        return clean

    def list_ux_dashboards(self, workspace_id: str = "default") -> list[dict[str, object]]:
        """List saved UX dashboards in workspace."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM ux_dashboards WHERE workspace_id = ? ORDER BY updated_at DESC",
                (workspace_id,),
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def delete_ux_dashboard(self, dash_id: str, *, workspace_id: str | None = None) -> None:
        """Delete a UX dashboard by ID."""
        with self._conn() as conn:
            if workspace_id is not None:
                cur = conn.execute(
                    "DELETE FROM ux_dashboards WHERE id = ? AND workspace_id = ?",
                    (dash_id, workspace_id),
                )
            else:
                cur = conn.execute("DELETE FROM ux_dashboards WHERE id = ?", (dash_id,))
            if cur.rowcount == 0:
                raise ResourceNotFoundError(f"Дашборд '{dash_id}' не найден")

    def save_process_chain(self, payload: dict[str, object]) -> dict[str, object]:
        """Persist a multi-step Optimacros-style Action/Process chain."""
        now = datetime.now(UTC).isoformat()
        pid = str(payload.get("id") or f"proc-{uuid.uuid4().hex[:8]}")
        ws = str(payload.get("workspace_id") or "default")
        name = str(payload.get("name") or "Процесс")
        clean = {**payload, "id": pid, "workspace_id": ws, "name": name, "updated_at": now}
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT workspace_id, last_status, last_summary FROM process_chains WHERE id = ?",
                (pid,),
            ).fetchone()
            if existing is not None and existing["workspace_id"] != ws:
                raise ResourceNotFoundError(f"Процесс '{pid}' не найден в воркспейсе '{ws}'")
            st = existing["last_status"] if existing else "IDLE"
            sm = existing["last_summary"] if existing else ""
            conn.execute(
                """
                INSERT INTO process_chains (id, workspace_id, name, payload_json, last_status, last_summary, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    workspace_id=excluded.workspace_id,
                    name=excluded.name,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
                """,
                (pid, ws, name, json.dumps(clean, ensure_ascii=False), st, sm, now),
            )
        return {**clean, "last_status": st, "last_summary": sm}

    def list_process_chains(self, workspace_id: str = "default") -> list[dict[str, object]]:
        """List saved multi-step Process chains in workspace."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT payload_json, last_status, last_summary FROM process_chains WHERE workspace_id = ? ORDER BY updated_at DESC",
                (workspace_id,),
            ).fetchall()
        out = []
        for r in rows:
            p = json.loads(r["payload_json"])
            p["last_status"] = r["last_status"]
            p["last_summary"] = r["last_summary"]
            out.append(p)
        return out

    def get_process_chain(
        self, process_id: str, *, workspace_id: str | None = None
    ) -> dict[str, object]:
        """Retrieve a Process chain by ID."""
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT payload_json, last_status, last_summary FROM process_chains WHERE id = ? AND workspace_id = ?",
                    (process_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT payload_json, last_status, last_summary FROM process_chains WHERE id = ?",
                    (process_id,),
                ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Процесс '{process_id}' не найден")
        p = json.loads(row["payload_json"])
        p["last_status"] = row["last_status"]
        p["last_summary"] = row["last_summary"]
        return p

    def update_process_chain_status(self, process_id: str, status: str, summary: str) -> None:
        """Update execution status and summary of a Process chain."""
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE process_chains SET last_status = ?, last_summary = ?, updated_at = ? WHERE id = ?",
                (status, summary, now, process_id),
            )

    def create_api_key(
        self,
        name: str,
        *,
        workspace_id: str = "default",
        role: str = "analyst",
        actor: str = "director",
    ) -> dict[str, object]:
        """Issue a workspace-scoped revocable Service API key (returned in plaintext once)."""
        if role not in ("director", "analyst", "viewer"):
            raise DatasetValidationError(f"Некорректная роль ключа: '{role}'")
        key_id = f"key-{uuid.uuid4().hex[:8]}"
        raw_secret = f"ofk_{secrets.token_urlsafe(24)}"
        prefix = raw_secret[:12]
        digest = hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO api_keys
                (key_id, workspace_id, name, key_prefix, key_hash, role, created_by, created_at, revoked)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (key_id, workspace_id, name, prefix, digest, role, actor, now),
            )
            conn.execute(
                """
                INSERT INTO audit_trail (workspace_id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    "api_key",
                    key_id,
                    actor,
                    "ISSUE_API_KEY",
                    name,
                    "—",
                    f"{prefix}... [{role}]",
                    now,
                ),
            )
        return {
            "key_id": key_id,
            "name": name,
            "workspace_id": workspace_id,
            "role": role,
            "key_prefix": prefix,
            "secret_key": raw_secret,
            "created_at": now,
        }

    def list_api_keys(self, workspace_id: str = "default") -> list[dict[str, object]]:
        """List non-sensitive metadata for workspace Service API keys."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT key_id, workspace_id, name, key_prefix, role, created_by, created_at, revoked
                FROM api_keys
                WHERE workspace_id = ?
                ORDER BY created_at DESC
                """,
                (workspace_id,),
            ).fetchall()
        return [{**dict(r), "revoked": bool(r["revoked"])} for r in rows]

    def verify_api_key(self, raw_key: str) -> tuple[str, str, str, str] | None:
        """Verify an 'ofk_...' Service API key; returns (key_id, name, workspace_id, role) or None."""
        digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT key_id, name, workspace_id, role, key_hash, revoked
                FROM api_keys
                WHERE key_hash = ?
                """,
                (digest,),
            ).fetchone()
        if row is None or bool(row["revoked"]):
            return None
        if not hmac.compare_digest(row["key_hash"], digest):
            return None
        return str(row["key_id"]), str(row["name"]), str(row["workspace_id"]), str(row["role"])

    def revoke_api_key(
        self,
        key_id: str,
        *,
        actor: str = "director",
        workspace_id: str | None = None,
    ) -> None:
        """Revoke an existing Service API key immediately."""
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT workspace_id, name FROM api_keys WHERE key_id = ? AND workspace_id = ?",
                    (key_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT workspace_id, name FROM api_keys WHERE key_id = ?", (key_id,)
                ).fetchone()
            if row is None:
                raise ResourceNotFoundError(f"API-ключ '{key_id}' не найден")
            conn.execute("UPDATE api_keys SET revoked = 1 WHERE key_id = ?", (key_id,))
            conn.execute(
                """
                INSERT INTO audit_trail (workspace_id, entity_type, entity_id, actor, action, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["workspace_id"],
                    "api_key",
                    key_id,
                    actor,
                    "REVOKE_API_KEY",
                    row["name"],
                    "ACTIVE",
                    "REVOKED",
                    now,
                ),
            )

    def revoke_session_token(self, jti: str, *, username: str = "", expires_at: int = 0) -> None:
        """Blacklist a session token ID (jti) for logout / token rotation."""
        now = datetime.now(UTC).isoformat()
        now_ts = int(datetime.now(UTC).timestamp())
        with self._conn() as conn:
            conn.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (now_ts - 60,))
            conn.execute(
                """
                INSERT OR REPLACE INTO revoked_tokens (jti, username, expires_at, revoked_at)
                VALUES (?, ?, ?, ?)
                """,
                (jti, username, int(expires_at), now),
            )

    def is_session_token_revoked(self, jti: str) -> bool:
        """Check whether a session token jti has been revoked."""
        if not jti:
            return False
        with self._conn() as conn:
            row = conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (jti,)).fetchone()
        return row is not None

    def record_artifact(
        self,
        *,
        object_key: str,
        workspace_id: str,
        category: str,
        content_type: str,
        size_bytes: int,
        storage_backend: str,
    ) -> None:
        """Index stored S3/Local binary artifact metadata for workspace listing."""
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO artifact_index
                (object_key, workspace_id, category, content_type, size_bytes, storage_backend, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    object_key,
                    workspace_id,
                    category,
                    content_type,
                    size_bytes,
                    storage_backend,
                    now,
                ),
            )

    def list_artifacts(
        self, workspace_id: str = "default", limit: int = 50
    ) -> list[dict[str, object]]:
        """List workspace binary artifacts indexed in S3/Local object store."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT object_key, workspace_id, category, content_type, size_bytes, storage_backend, created_at
                FROM artifact_index
                WHERE workspace_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (workspace_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_schema_migrations(self) -> list[dict[str, str]]:
        """Return applied schema migration versions from SQLite."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT version, name, applied_at FROM schema_migrations ORDER BY version ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def get_postgres_migration_ddl() -> str:
        """Return PostgreSQL production SaaS migration DDL equivalent for OptiForge schema."""
        return render_postgres_full_ddl()
