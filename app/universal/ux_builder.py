"""Optimacros-style Custom UX Dashboard Builder & Multi-Step Process/Action Chains."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.config import Settings
from app.engine.dq_firewall import audit_dataset_quality
from app.engine.neural import NeuroSchedulePolicy
from app.integrations.pipelines import execute_sync_pipeline
from app.storage.repository import OptiForgeRepository
from app.universal.cascade import run_ibp_cascade
from app.universal.hypercube import compile_and_solve_hypercube_with_links
from app.universal.models import IBPCascadeRequest


class DashboardWidgetSpec(BaseModel):
    """Single modular widget placed on a user-built UX Dashboard."""

    id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=120)
    kind: Literal["kpi_card", "hypercube_table", "chart_trend", "bottlenecks", "action_button"]
    hypercube_id: str | None = None
    measure_id: str | None = None
    process_id: str | None = None


class UxDashboardSpec(BaseModel):
    """Persisted user-designed UX dashboard layout."""

    id: str | None = None
    workspace_id: str = Field(default="default", max_length=64)
    name: str = Field(default="Новый UX-дашборд", min_length=1, max_length=140)
    description: str = Field(default="", max_length=400)
    widgets: list[DashboardWidgetSpec] = Field(default_factory=list)
    updated_at: str | None = None


class ProcessStepSpec(BaseModel):
    """Single procedural step in an Optimacros Action / Process chain."""

    step_type: Literal[
        "run_ibp_cascade",
        "solve_hypercube",
        "run_dq_audit",
        "run_erp_pipeline",
        "sync_aps_to_fpa",
    ]
    target_id: str = Field(default="", max_length=64)
    label: str = Field(default="", max_length=140)


class ProcessChainSpec(BaseModel):
    """Executable multi-step business process macro."""

    id: str | None = None
    workspace_id: str = Field(default="default", max_length=64)
    name: str = Field(default="Регламентный процесс", min_length=1, max_length=140)
    steps: list[ProcessStepSpec] = Field(..., min_length=1, max_length=20)
    last_status: str = "IDLE"
    last_summary: str = ""
    updated_at: str | None = None


class ProcessExecutionStepResult(BaseModel):
    """Telemetry from one executed step inside a ProcessChain."""

    order: int
    step_type: str
    label: str
    status: Literal["OK", "ERROR"]
    duration_sec: float
    summary: str


class ProcessExecutionReport(BaseModel):
    """Complete execution report returned after running a ProcessChain."""

    process_id: str
    process_name: str
    status: Literal["OK", "PARTIAL_ERROR"]
    total_runtime_sec: float
    steps: list[ProcessExecutionStepResult]
    executed_at: str


async def execute_process_chain(
    chain: ProcessChainSpec,
    settings: Settings,
    repo: OptiForgeRepository,
    policy: NeuroSchedulePolicy,
    *,
    workspace_id: str = "default",
    actor: str = "planner@optiforge.local",
) -> ProcessExecutionReport:
    """Execute each procedural step sequentially and update audit & script logs."""
    t_all = time.monotonic()
    step_results: list[ProcessExecutionStepResult] = []
    has_err = False

    for idx, step in enumerate(chain.steps, start=1):
        t0 = time.monotonic()
        lbl = step.label or step.step_type
        try:
            if step.step_type == "run_ibp_cascade":
                c_res = run_ibp_cascade(IBPCascadeRequest(), repo, workspace_id=workspace_id)
                summary = f"EBITDA={c_res.consolidated_ebitda_est:,.2f}, Согласован={c_res.is_all_feasible}"
            elif step.step_type == "solve_hypercube":
                target = step.target_id
                if not target:
                    cubes = repo.list_hypercubes(workspace_id=workspace_id)
                    if not cubes:
                        raise ValueError("Нет сохранённых гиперкубов в воркспейсе")
                    target = str(cubes[0]["id"])
                cube, _ = repo.get_hypercube(target)
                h_res = compile_and_solve_hypercube_with_links(cube, repo)
                repo.save_hypercube(
                    cube.model_copy(update={"expected_version": cube.version_num}),
                    last_result=h_res,
                    actor=actor,
                )
                summary = f"Куб «{cube.name}»: {h_res.status}, Цель={h_res.objective_value:,.2f}"
            elif step.step_type == "run_dq_audit":
                target = step.target_id
                if not target:
                    ds_list = repo.list_datasets(workspace_id=workspace_id)
                    if not ds_list:
                        raise ValueError("Нет производственных датасетов для DQ-аудита")
                    target = ds_list[0].id
                ds = repo.get_dataset(target)
                dq = audit_dataset_quality(ds)
                summary = f"DQ Score «{ds.name}»: {dq.score_pct}% ({dq.status})"
            elif step.step_type == "sync_aps_to_fpa":
                from app.engine.fpa_bridge import sync_aps_schedule_to_fpa

                target = step.target_id
                if not target:
                    ds_list = repo.list_datasets(workspace_id=workspace_id)
                    if not ds_list:
                        raise ValueError("Нет производственных датасетов для передачи в FP&A")
                    target = ds_list[0].id
                ds = repo.get_dataset(target)
                runs = repo.list_runs(target, limit=1)
                latest_run = repo.get_run(runs[0]["run_id"]) if runs else None
                bridge_res = sync_aps_schedule_to_fpa(
                    ds, latest_run, repo, workspace_id=workspace_id, actor=actor
                )
                summary = (
                    f"APS->FP&A куб «{bridge_res.cube_name}»: "
                    f"EBITDA={bridge_res.net_aps_ebitda_rub:,.0f} ₽"
                )
            else:  # run_erp_pipeline
                if not step.target_id:
                    pipes = repo.list_sync_pipelines(workspace_id=workspace_id)
                    if not pipes:
                        raise ValueError("Нет сохранённых ERP-пайплайнов")
                    p = pipes[0]
                else:
                    p = repo.get_sync_pipeline(step.target_id)
                p_out = await execute_sync_pipeline(p, settings, repo, policy, actor=actor)
                summary = str(p_out.get("summary", "OK"))

            step_results.append(
                ProcessExecutionStepResult(
                    order=idx,
                    step_type=step.step_type,
                    label=lbl,
                    status="OK",
                    duration_sec=round(time.monotonic() - t0, 3),
                    summary=summary,
                )
            )
        except Exception as exc:
            has_err = True
            step_results.append(
                ProcessExecutionStepResult(
                    order=idx,
                    step_type=step.step_type,
                    label=lbl,
                    status="ERROR",
                    duration_sec=round(time.monotonic() - t0, 3),
                    summary=str(exc),
                )
            )

    total_sec = round(time.monotonic() - t_all, 3)
    overall: Literal["OK", "PARTIAL_ERROR"] = "PARTIAL_ERROR" if has_err else "OK"
    summary_txt = f"{sum(1 for s in step_results if s.status == 'OK')}/{len(step_results)} шагов OK за {total_sec}с"
    if chain.id:
        repo.update_process_chain_status(chain.id, overall, summary_txt)

    repo.record_script_log(
        script_code="PROCESS_CHAIN",
        script_name=f"Процесс «{chain.name}»",
        category="calc",
        status="OK" if not has_err else "ERROR",
        duration_sec=total_sec,
        rows_processed=len(step_results),
        username=actor,
        summary=summary_txt,
    )

    return ProcessExecutionReport(
        process_id=chain.id or "",
        process_name=chain.name,
        status=overall,
        total_runtime_sec=total_sec,
        steps=step_results,
        executed_at=datetime.now(UTC).isoformat(),
    )


def default_ux_items(workspace_id: str = "default") -> dict[str, Any]:
    """Return sensible starter dashboard & process templates for UX Builder."""
    dash = UxDashboardSpec(
        id=f"ux-exec-{workspace_id}",
        workspace_id=workspace_id,
        name="Финансово-операционный дашборд (UX)",
        description="Собран из модулей гиперкубов, узких мест и кнопки сквозного пересчёта.",
        widgets=[
            DashboardWidgetSpec(
                id="w1",
                title="Ключевые KPI активного куба",
                kind="kpi_card",
            ),
            DashboardWidgetSpec(
                id="w2",
                title="Топ узких горлышек (Shadow Prices)",
                kind="bottlenecks",
            ),
            DashboardWidgetSpec(
                id="w3",
                title="Запуск сквозного процесса закрытия",
                kind="action_button",
            ),
        ],
    )
    proc = ProcessChainSpec(
        id=f"proc-close-{workspace_id}",
        workspace_id=workspace_id,
        name="Ежедневный цикл S&OP + Контроль DQ",
        steps=[
            ProcessStepSpec(
                step_type="run_dq_audit",
                label="1. Data Quality Firewall",
            ),
            ProcessStepSpec(
                step_type="run_ibp_cascade",
                label="2. Сквозной IBP-каскад холдинга",
            ),
            ProcessStepSpec(
                step_type="solve_hypercube",
                label="3. Пересчёт активного гиперкуба HiGHS",
            ),
        ],
    )
    return {"dashboard": dash, "process": proc}
