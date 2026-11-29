"""Bi-directional ERP Sync Pipelines: Auto-Pull -> Re-Optimize -> Write-Back Webhook."""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.api.jobs import execute_optimization_sync
from app.config import Settings
from app.domain.models import OptimizationRequest, SolverMethod
from app.engine.neural import NeuroSchedulePolicy
from app.integrations.connectors import (
    fetch_http_json_table,
    fetch_sql_table,
    rows_dicts_to_problem_dataset,
    validate_http_url,
)
from app.storage.repository import OptiForgeRepository


class SyncPipelineCreate(BaseModel):
    """Scheduled or manual bi-directional ERP integration & auto-reoptimization rule."""

    id: str | None = None
    name: str = Field(..., min_length=1, max_length=120)
    source_type: str = Field(..., pattern="^(1c_odata|rest_json|sqlite|postgresql)$")
    url_or_dsn: str = Field(..., min_length=3, max_length=500)
    query: str = Field(default="SELECT * FROM jobs LIMIT 500", max_length=4000)
    auth_header: str = Field(default="", max_length=500)
    dataset_name: str = Field(default="Авто-план из ERP", min_length=1, max_length=120)
    field_mapping: dict[str, str] = Field(default_factory=dict)
    auto_reoptimize: bool = True
    writeback_url: str = Field(default="", max_length=500)
    writeback_auth: str = Field(default="", max_length=500)
    interval_min: int = Field(default=0, ge=0, le=1440)
    enabled: bool = True


async def execute_sync_pipeline(
    pipeline: dict[str, Any],
    settings: Settings,
    repo: OptiForgeRepository,
    policy: NeuroSchedulePolicy,
    *,
    actor: str = "scheduler@optiforge.local",
) -> dict[str, Any]:
    """Pull ERP feed, save mapped dataset, optionally re-optimize and POST plan to writeback_url."""
    t0 = time.monotonic()
    pid = str(pipeline["id"])
    ws = str(pipeline.get("workspace_id") or "default")
    src_type = str(pipeline["source_type"])
    url_or_dsn = str(pipeline["url_or_dsn"]).strip()
    query = str(pipeline.get("query") or "SELECT * FROM jobs LIMIT 500")
    auth_hdr = str(pipeline.get("auth_header") or "").strip()

    wb_url = str(pipeline.get("writeback_url") or "").strip()

    try:
        if wb_url:
            validate_http_url(wb_url, allow_private=settings.allow_private_urls)
        if src_type in ("1c_odata", "rest_json"):
            target_url = url_or_dsn
            if src_type == "1c_odata" and "$format=" not in target_url:
                sep = "&" if "?" in target_url else "?"
                target_url = f"{target_url}{sep}$format=json"
            hdrs = {"Authorization": auth_hdr} if auth_hdr else None
            table = await fetch_http_json_table(
                url=target_url,
                limit=2000,
                headers=hdrs,
                allow_private=settings.allow_private_urls,
            )
        else:
            table = await fetch_sql_table(
                engine=src_type,
                dsn=url_or_dsn,
                query=query,
                limit=2000,
                allowed_sqlite_root=settings.allowed_sqlite_dir,
            )

        ds, row_errors = rows_dicts_to_problem_dataset(
            raw_rows=table["rows"],
            dataset_name=str(pipeline.get("dataset_name") or pipeline["name"]),
            source_label=f"PIPELINE:{src_type.upper()}",
            mapping=pipeline.get("field_mapping") or None,
        )
        saved_ds = repo.save_dataset(ds, workspace_id=ws)

        opt_summary = "без оптимизации"
        plan_payload: dict[str, Any] = {
            "pipeline_id": pid,
            "workspace_id": ws,
            "dataset_id": saved_ds.id,
            "jobs_count": len(saved_ds.jobs),
        }

        if pipeline.get("auto_reoptimize", True):
            res = await asyncio.to_thread(
                execute_optimization_sync,
                saved_ds,
                OptimizationRequest(
                    dataset_id=saved_ds.id or "pipe",
                    method=SolverMethod.ALNS,
                    time_limit_sec=0.8,
                    workers=1,
                    compare_baselines=False,
                ),
                policy,
            )
            repo.save_run(res)
            opt_summary = f"издержки={res.kpis.total_cost:.0f} ₽, OTIF={res.kpis.on_time_pct}%"
            plan_payload.update(
                {
                    "run_id": res.run_id,
                    "kpis": res.kpis.model_dump(),
                    "operations": [op.model_dump() for op in res.operations],
                    "procurement_plan": [pr.model_dump() for pr in res.procurement_plan],
                }
            )

        wb_status = "none"
        wb_url = str(pipeline.get("writeback_url") or "").strip()
        if wb_url:
            safe_wb = validate_http_url(wb_url, allow_private=settings.allow_private_urls)
            wb_hdrs = {"Content-Type": "application/json"}
            wb_auth = str(pipeline.get("writeback_auth") or "").strip()
            if wb_auth:
                wb_hdrs["Authorization"] = wb_auth
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
                wb_resp = await client.post(safe_wb, json=plan_payload, headers=wb_hdrs)
                wb_resp.raise_for_status()
                wb_status = f"HTTP {wb_resp.status_code}"

        summary = f"Импорт {len(saved_ds.jobs)} зак. (ошибок {len(row_errors)}); {opt_summary}; writeback={wb_status}"
        repo.update_sync_pipeline_status(pid, "OK", summary)
        repo.record_script_log(
            script_code="SYNC_PIPELINE",
            script_name=f"Пайплайн «{pipeline['name']}»",
            category="import",
            status="OK",
            duration_sec=time.monotonic() - t0,
            rows_processed=len(saved_ds.jobs),
            dataset_id=saved_ds.id,
            username=actor,
            summary=summary,
        )
        return {
            "pipeline_id": pid,
            "status": "OK",
            "dataset_id": saved_ds.id,
            "writeback_status": wb_status,
            "summary": summary,
        }
    except Exception as exc:
        repo.update_sync_pipeline_status(pid, "ERROR", str(exc)[:300])
        raise


async def run_scheduler_loop(
    app_state: Any,
    *,
    poll_interval_sec: float | None = None,
) -> None:
    """Periodic background scheduler running enabled ERP pipelines with interval_min > 0."""
    settings: Settings = app_state.settings
    interval = float(
        poll_interval_sec if poll_interval_sec is not None else settings.scheduler_poll_sec
    )
    interval = max(1.0, interval)
    if not getattr(settings, "scheduler_enabled", True):
        return
    while True:
        try:
            await asyncio.sleep(interval)
            repo: OptiForgeRepository = app_state.repo
            policy: NeuroSchedulePolicy = app_state.policy
            bus = getattr(app_state, "event_bus", None)
            now = datetime.now(UTC)
            for p in repo.list_sync_pipelines():
                if not p.get("enabled", True):
                    continue
                iv = int(p.get("interval_min") or 0)
                if iv <= 0:
                    continue
                last_s = p.get("last_run_at")
                due = True
                if last_s:
                    try:
                        elapsed_min = (
                            now - datetime.fromisoformat(str(last_s))
                        ).total_seconds() / 60.0
                        due = elapsed_min >= iv
                    except ValueError:
                        due = True
                if due:
                    with suppress(Exception):
                        rep = await execute_sync_pipeline(p, settings, repo, policy)
                        app_state.scheduler_runs_total = (
                            getattr(app_state, "scheduler_runs_total", 0) + 1
                        )
                        app_state.scheduler_last_run_at = datetime.now(UTC).isoformat()
                        if bus is not None:
                            await bus.broadcast(
                                str(p.get("workspace_id") or "default"),
                                "pipeline_synced",
                                rep,
                            )
        except asyncio.CancelledError:
            return
        except Exception:
            await asyncio.sleep(interval)
