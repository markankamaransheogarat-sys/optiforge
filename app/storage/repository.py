"""SQLite (WAL mode) repository for datasets and optimization run artifacts."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.domain.errors import ResourceNotFoundError
from app.domain.models import DatasetSummary, OptimizationResult, ProblemDataset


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
                """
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

    def save_dataset(self, dataset: ProblemDataset) -> ProblemDataset:
        """Create or update a dataset and return it with assigned id."""
        ds_id = dataset.id or f"ds-{uuid.uuid4().hex[:10]}"
        saved = dataset.model_copy(update={"id": ds_id})
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO datasets (id, name, description, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    payload_json = excluded.payload_json
                """,
                (ds_id, saved.name, saved.description, saved.model_dump_json(), now),
            )
        return saved

    def get_dataset(self, dataset_id: str) -> ProblemDataset:
        """Fetch a dataset by ID or raise ResourceNotFoundError."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT payload_json FROM datasets WHERE id = ?", (dataset_id,)
            ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Dataset '{dataset_id}' not found")
        return ProblemDataset.model_validate_json(row["payload_json"])

    def list_datasets(self) -> list[DatasetSummary]:
        """List all persisted datasets with summary metrics."""
        with self._conn() as conn:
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

    def delete_dataset(self, dataset_id: str) -> None:
        """Delete a dataset and cascading runs."""
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))
            if cur.rowcount == 0:
                raise ResourceNotFoundError(f"Dataset '{dataset_id}' not found")

    def save_run(self, result: OptimizationResult) -> OptimizationResult:
        """Persist a completed optimization run."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO optimization_runs
                (run_id, dataset_id, method, total_cost, runtime_sec, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.run_id,
                    result.dataset_id,
                    result.method.value,
                    result.kpis.total_cost,
                    result.runtime_sec,
                    result.model_dump_json(),
                    result.created_at,
                ),
            )
        return result

    def get_run(self, run_id: str) -> OptimizationResult:
        """Fetch an optimization run by ID."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT payload_json FROM optimization_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise ResourceNotFoundError(f"Optimization run '{run_id}' not found")
        return OptimizationResult.model_validate_json(row["payload_json"])

    def list_runs(self, dataset_id: str | None = None, limit: int = 25) -> list[dict]:
        """List recent optimization runs (compact summaries)."""
        with self._conn() as conn:
            if dataset_id:
                rows = conn.execute(
                    "SELECT run_id, dataset_id, method, total_cost, runtime_sec, payload_json, created_at "
                    "FROM optimization_runs WHERE dataset_id = ? ORDER BY created_at DESC LIMIT ?",
                    (dataset_id, limit),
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
