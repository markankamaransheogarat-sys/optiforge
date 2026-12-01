"""FastAPI router exposing OptiForge REST & SSE endpoints."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.api.jobs import OptimizationJobManager, execute_optimization_sync
from app.api.realtime import WorkspaceEventBus
from app.config import Settings
from app.domain.errors import OptiForgeError
from app.domain.models import (
    JobSpec,
    MachineSpec,
    MonteCarloReport,
    ObjectiveWeights,
    OptimizationRequest,
    OptimizationResult,
    ProblemDataset,
    SolverMethod,
)
from app.engine.compiled import compile_problem
from app.engine.dq_firewall import DataQualityReport, audit_dataset_quality, autofix_dataset_quality
from app.engine.explainer import (
    ExplainReport,
    WhatIfRequest,
    WhatIfResponse,
    explain_schedule,
    run_what_if_stress_test,
)
from app.engine.fpa_bridge import (
    ApsToFpaSyncRequest,
    ApsToFpaSyncResponse,
    sync_aps_schedule_to_fpa,
)
from app.engine.montecarlo import run_monte_carlo_stress_test
from app.engine.neural import NeuroSchedulePolicy, train_neural_policy
from app.engine.pareto import ParetoFrontierResponse, compute_pareto_frontier
from app.engine.rescheduler import (
    ManualAdjustRequest,
    ManualAdjustResponse,
    apply_manual_gantt_moves,
)
from app.integrations.connectors import (
    fetch_http_json_table,
    fetch_sql_table,
    rows_dicts_to_problem_dataset,
    suggest_erp_column_mapping,
)
from app.integrations.pipelines import SyncPipelineCreate, execute_sync_pipeline
from app.io.presets import get_preset_dataset, list_presets
from app.io.spreadsheets import (
    build_dataset_from_mapping,
    export_dataset_template_xlsx,
    export_schedule_report_xlsx,
    inspect_spreadsheet_payload,
    parse_pasted_table,
    parse_spreadsheet_upload,
)
from app.olap.multicube import build_multicube_bundle
from app.storage.repository import OptiForgeRepository
from app.universal.alerts import (
    AlertDispatchRequest,
    AlertDispatchResponse,
    ControlTowerAlertsResponse,
    build_control_tower_alerts,
    dispatch_alerts_notification,
)
from app.universal.board_pack import build_board_pack_html, build_board_pack_markdown
from app.universal.cascade import (
    compare_universal_scenarios,
    get_persisted_ibp_links,
    run_ibp_cascade,
    save_persisted_ibp_links,
)
from app.universal.copilot import (
    analyze_with_copilot,
    build_executive_cockpit,
    build_model_from_prompt,
)
from app.universal.driver_tree import (
    apply_top_down_breakback,
    build_holding_driver_tree,
    run_cascade_compare_matrix,
)
from app.universal.excel_io import (
    export_hypercube_xlsx,
    export_universal_model_xlsx,
    import_universal_model_xlsx,
)
from app.universal.hypercube import (
    HypercubeModel,
    HypercubeSolveResponse,
    HypercubeViewportRequest,
    HypercubeViewportResponse,
    compile_and_solve_hypercube_with_links,
    list_hypercube_presets,
    slice_hypercube_viewport,
)
from app.universal.models import (
    AuditTrailEntry,
    BreakbackRequest,
    BreakbackResponse,
    CascadeMatrixResponse,
    CommentCreateRequest,
    CommentEntry,
    CopilotAnalyzeRequest,
    CopilotBuildRequest,
    CopilotMemoResponse,
    DriverTreeResponse,
    ExecutiveCockpitResponse,
    IBPCascadeRequest,
    IBPCascadeResponse,
    IBPLinkRule,
    ScenarioCompareResponse,
    UniversalModel,
    UniversalModelSummary,
    UniversalScenarioRecord,
    UniversalSolveResult,
    WorkflowTransitionRequest,
)
from app.universal.monte_carlo_biz import (
    BusinessMonteCarloRequest,
    BusinessMonteCarloResponse,
    run_business_monte_carlo,
)
from app.universal.onboarding import bootstrap_demo_holding
from app.universal.sensitivity import (
    SensitivityRequest,
    SensitivityResponse,
    analyze_universal_sensitivity,
)
from app.universal.solver import list_universal_templates, solve_universal_model
from app.universal.ux_builder import (
    ProcessChainSpec,
    ProcessExecutionReport,
    UxDashboardSpec,
    default_ux_items,
    execute_process_chain,
)
from app.universal.variance import (
    HypercubeVarianceRequest,
    HypercubeVarianceResponse,
    VarianceRequest,
    VarianceResponse,
    compute_hypercube_variance,
    compute_universal_variance,
)


def _sign_session_token(username: str, role: str, secret: str, ttl_sec: int = 86400 * 7) -> str:
    exp = int(time.time()) + max(60, int(ttl_sec))
    jti = secrets.token_hex(12)
    payload_b64 = base64.urlsafe_b64encode(f"{username}|{role}|{exp}|{jti}".encode()).decode()
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"sess.{payload_b64}.{sig}"


def _parse_session_token(token: str, secret: str) -> tuple[str, str, int, str] | None:
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "sess":
        return None
    _, payload_b64, sig = parts
    expected = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        raw = base64.urlsafe_b64decode(payload_b64.encode()).decode()
        chunks = raw.split("|")
        if len(chunks) == 3:
            username, role, exp_s = chunks
            jti = ""
        elif len(chunks) == 4:
            username, role, exp_s, jti = chunks
        else:
            return None
        exp = int(exp_s)
        if exp < int(time.time()):
            return None
        return username, role, exp, jti
    except Exception:
        return None


def _verify_session_token(
    token: str, secret: str, repo: OptiForgeRepository | None = None
) -> tuple[str, str] | None:
    parsed = _parse_session_token(token, secret)
    if parsed is None:
        return None
    username, role, _, jti = parsed
    if jti and repo is not None and repo.is_session_token_revoked(jti):
        return None
    return username, role


async def _verify_api_token(request: Request) -> None:
    """Enforce Bearer token / RBAC session auth and viewer write-protection."""
    path = request.url.path
    if path.endswith(
        ("/api/health", "/api/auth/login", "/api/auth/register-initial", "/api/auth/me")
    ):
        return

    settings = request.app.state.settings
    repo_inst = getattr(request.app.state, "repo", None)
    auth_hdr = request.headers.get("Authorization", "")
    supplied = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""

    actor_user = "planner@optiforge.local"
    actor_role = "director"

    if supplied and supplied.startswith("sess."):
        parsed = _verify_session_token(supplied, settings.session_secret, repo=repo_inst)
        if parsed is None:
            raise HTTPException(
                status_code=401, detail="Недействительная, отозванная или просроченная сессия"
            )
        actor_user, actor_role = parsed
    elif supplied and supplied.startswith("ofk_"):
        repo_inst = getattr(request.app.state, "repo", None)
        verified = repo_inst.verify_api_key(supplied) if repo_inst is not None else None
        if verified is None:
            raise HTTPException(status_code=401, detail="Недействительный или отозванный API-ключ")
        _, k_name, k_ws, k_role = verified
        if k_ws != "*" and _workspace_id(request) != k_ws:
            raise HTTPException(
                status_code=403,
                detail=f"API-ключ '{k_name}' ограничен контуром '{k_ws}'",
            )
        actor_user, actor_role = f"apikey:{k_name}", k_role
    elif supplied and settings.api_token and hmac.compare_digest(supplied, settings.api_token):
        actor_user, actor_role = "api-admin", "director"
    elif settings.sso_trusted_header and request.headers.get(settings.sso_trusted_header):
        actor_user = request.headers[settings.sso_trusted_header].strip()[:64]
        actor_role = (
            settings.sso_default_role
            if settings.sso_default_role in ("director", "analyst", "viewer")
            else "analyst"
        )
    elif settings.api_token or settings.require_auth:
        raise HTTPException(status_code=401, detail="Требуется авторизация (Bearer токен)")

    # Apply per-workspace RBAC permission override when configured
    repo_inst = getattr(request.app.state, "repo", None)
    if repo_inst is not None and actor_user:
        ws_override = repo_inst.get_workspace_role(actor_user, _workspace_id(request))
        if ws_override is not None:
            actor_role = ws_override

    request.state.actor_username = actor_user
    request.state.actor_role = actor_role

    # RBAC read-only protection for 'viewer' role on state-mutating operations
    if actor_role == "viewer" and request.method in ("POST", "PUT", "DELETE", "PATCH"):
        read_safe_posts = ("/api/copilot/analyze",)
        if not path.endswith(read_safe_posts):
            raise HTTPException(
                status_code=403,
                detail="Роль 'Наблюдатель (viewer)' не имеет прав на изменение моделей и запуск расчётов",
            )


def _workspace_id(request: Request) -> str:
    raw = request.headers.get("X-Workspace-Id", "default").strip()
    clean = "".join(c for c in raw if c.isalnum() or c in ("_", "-"))[:64]
    return clean or "default"


router = APIRouter(
    prefix="/api",
    tags=["optiforge"],
    dependencies=[Depends(_verify_api_token)],
)
ws_router = APIRouter(tags=["realtime"])


def _event_bus(app_owner: Any) -> WorkspaceEventBus:
    bus = getattr(app_owner.app.state, "event_bus", None)
    if bus is None:
        bus = WorkspaceEventBus()
        app_owner.app.state.event_bus = bus
    return bus


class NeuralTrainRequest(BaseModel):
    """Parameters for online self-supervised NeuroSchedule policy distillation."""

    num_instances: int = Field(default=16, ge=4, le=40)
    epochs: int = Field(default=70, ge=10, le=200)
    include_stored_datasets: bool = Field(default=True)
    seed: int = Field(default=42, ge=0, le=1_000_000)


def _deps(
    request: Request,
) -> tuple[Settings, OptiForgeRepository, NeuroSchedulePolicy, OptimizationJobManager]:
    state = request.app.state
    return state.settings, state.repo, state.policy, state.job_manager


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    """Liveness and capability check."""
    settings, repo, policy, _ = _deps(request)
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.version,
        "datasets_count": len(repo.list_datasets()),
        "neural_trained_epochs": policy.trained_epochs,
        "neural_val_loss": policy.last_val_loss,
    }


@router.get("/datasets")
async def list_datasets(request: Request) -> list[dict[str, Any]]:
    """List all stored datasets in active workspace."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    return [d.model_dump() for d in repo.list_datasets(workspace_id=ws)]


@router.get("/datasets/{dataset_id}")
async def get_dataset(dataset_id: str, request: Request) -> ProblemDataset:
    """Get full dataset JSON including machines, jobs, setups, and materials."""
    _, repo, _, _ = _deps(request)
    return repo.get_dataset(dataset_id, workspace_id=_workspace_id(request))


@router.post("/datasets")
async def create_or_update_dataset(dataset: ProblemDataset, request: Request) -> ProblemDataset:
    """Validate and save a ProblemDataset (e.g., edited in browser grid)."""
    _, repo, _, _ = _deps(request)
    compile_problem(dataset)
    return repo.save_dataset(dataset, workspace_id=_workspace_id(request))


@router.delete("/datasets/{dataset_id}")
async def delete_dataset(dataset_id: str, request: Request) -> dict[str, str]:
    """Delete a dataset by ID."""
    _, repo, _, _ = _deps(request)
    repo.delete_dataset(dataset_id, workspace_id=_workspace_id(request))
    return {"deleted": dataset_id}


class PasteTableRequest(BaseModel):
    """Raw CSV/TSV text pasted directly from Excel or Google Sheets."""

    raw_text: str = Field(..., min_length=5)
    name: str | None = Field(default=None, max_length=160)


@router.post("/datasets/paste")
async def paste_dataset(req: PasteTableRequest, request: Request) -> ProblemDataset:
    """Import copied Excel/CSV rows directly from clipboard text."""
    _, repo, _, _ = _deps(request)
    t0 = time.monotonic()
    try:
        ds = parse_pasted_table(req.raw_text, dataset_name=req.name)
        compile_problem(ds)
        saved = repo.save_dataset(ds, workspace_id=_workspace_id(request))
        repo.record_script_log(
            script_code="IMP_CLIPBOARD",
            script_name="Импорт из буфера Excel (Ctrl+V)",
            category="import",
            status="OK",
            duration_sec=time.monotonic() - t0,
            rows_processed=len(saved.jobs),
            dataset_id=saved.id,
            summary=f"Загружено {len(saved.jobs)} заказов",
        )
        return saved
    except Exception as exc:
        repo.record_script_log(
            script_code="IMP_CLIPBOARD",
            script_name="Импорт из буфера Excel (Ctrl+V)",
            category="import",
            status="ERROR",
            duration_sec=time.monotonic() - t0,
            summary=str(exc),
            errors=[{"source_name": "Clipboard", "message": str(exc)}],
        )
        raise


@router.post("/datasets/upload")
async def upload_dataset(
    request: Request,
    file: Annotated[UploadFile, File()],
    name: Annotated[str | None, Form()] = None,
) -> ProblemDataset:
    """Import an .xlsx, .csv, or .json table into OptiForge."""
    settings, repo, _, _ = _deps(request)
    t0 = time.monotonic()
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise OptiForgeError("Uploaded file exceeds 10 MB limit", details={"size": len(content)})
    try:
        ds = parse_spreadsheet_upload(file.filename or "upload.csv", content, dataset_name=name)
        compile_problem(ds)
        saved = repo.save_dataset(ds, workspace_id=_workspace_id(request))
        repo.record_script_log(
            script_code="IMP_FILE",
            script_name=f"Импорт файла ({file.filename})",
            category="import",
            status="OK",
            duration_sec=time.monotonic() - t0,
            rows_processed=len(saved.jobs),
            dataset_id=saved.id,
            summary=f"{len(saved.jobs)} заказов, {len(saved.machines)} линий",
        )
        return saved
    except Exception as exc:
        repo.record_script_log(
            script_code="IMP_FILE",
            script_name=f"Импорт файла ({file.filename})",
            category="import",
            status="ERROR",
            duration_sec=time.monotonic() - t0,
            summary=str(exc),
            errors=[{"source_name": file.filename or "upload", "message": str(exc)}],
        )
        raise


@router.post("/import/inspect")
async def inspect_import(
    request: Request,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Inspect uploaded XLSX/CSV/TSV and return sheets, headers, auto-mapping, and row preview."""
    settings, _, _, _ = _deps(request)
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise OptiForgeError("Файл превышает лимит 10 МБ", details={"size": len(content)})
    return inspect_spreadsheet_payload(file.filename or "upload.csv", content)


@router.post("/import/commit")
async def commit_import(
    request: Request,
    file: Annotated[UploadFile, File()],
    spec_json: Annotated[str, Form()],
) -> ProblemDataset:
    """Import uploaded XLSX/CSV using confirmed column mappings and explicit parameters."""
    settings, repo, _, _ = _deps(request)
    t0 = time.monotonic()
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise OptiForgeError("Файл превышает лимит 10 МБ", details={"size": len(content)})
    spec = json.loads(spec_json)
    try:
        ds = build_dataset_from_mapping(
            filename=file.filename or "upload.csv",
            content=content,
            dataset_name=spec.get("dataset_name") or (file.filename or "Новый план"),
            jobs_sheet=spec["jobs_sheet"],
            jobs_mapping=spec["jobs_mapping"],
            machines_sheet=spec.get("machines_sheet") or None,
            machines_mapping=spec.get("machines_mapping") or None,
            setups_sheet=spec.get("setups_sheet") or None,
            setups_mapping=spec.get("setups_mapping") or None,
            materials_sheet=spec.get("materials_sheet") or None,
            materials_mapping=spec.get("materials_mapping") or None,
            explicit_machine_ids=spec.get("explicit_machine_ids") or None,
            default_setup_min=float(spec.get("default_setup_min") or 0.0),
            default_setup_cost=float(spec.get("default_setup_cost") or 0.0),
            makespan_per_hour=float(spec.get("makespan_per_hour") or 0.0),
            schedule_start_iso=spec.get("schedule_start_iso") or None,
        )
        compile_problem(ds)
        saved = repo.save_dataset(ds, workspace_id=_workspace_id(request))
        repo.record_script_log(
            script_code="IMP_MAPPED",
            script_name=f"Импорт по маппингу ({file.filename})",
            category="import",
            status="OK",
            duration_sec=time.monotonic() - t0,
            rows_processed=len(saved.jobs),
            dataset_id=saved.id,
            summary=f"{len(saved.jobs)} заказов, {len(saved.machines)} линий, {len(saved.setup_rules)} переналадок",
        )
        return saved
    except Exception as exc:
        repo.record_script_log(
            script_code="IMP_MAPPED",
            script_name=f"Импорт по маппингу ({file.filename})",
            category="import",
            status="ERROR",
            duration_sec=time.monotonic() - t0,
            summary=str(exc),
            errors=[{"source_name": file.filename or "import", "message": str(exc)}],
        )
        raise


@router.get("/templates")
async def list_reference_templates() -> list[dict[str, Any]]:
    """List optional reference enterprise templates (not mixed with user workspace until loaded)."""
    return [
        {
            "id": ds.id,
            "name": ds.name,
            "description": ds.description,
            "machine_count": len(ds.machines),
            "job_count": len(ds.jobs),
        }
        for ds in list_presets()
    ]


@router.get("/templates/blank.xlsx")
async def download_blank_template() -> Response:
    """Download a clean multi-sheet blank Excel template with exact column headers."""
    blank = ProblemDataset(
        name="Шаблон производства",
        machines=[
            MachineSpec(id="ЛИНИЯ-1", name="Линия 1", speed_factor=1.0),
        ],
        jobs=[
            JobSpec(
                id="ЗАК-001",
                sku="Пример позиции (замените своими строками)",
                family="ГРУППА_А",
                quantity=100.0,
                base_duration_min=60.0,
                release_min=0.0,
                due_min=240.0,
                priority_weight=100.0,
                allowed_machines=["ЛИНИЯ-1"],
            )
        ],
        weights=ObjectiveWeights(makespan_per_hour=0.0),
    )
    xlsx_bytes = export_dataset_template_xlsx(blank)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="optiforge_blank_template.xlsx"'},
    )


@router.get("/templates/hard_cable_plant.xlsx")
async def download_hard_cable_plant() -> FileResponse:
    """Download the 4-stage (180 ops, 14 lines, 100 setups, 3 BOM materials) Cable Plant stress-test XLSX."""
    sample_path = (
        Path(__file__).resolve().parent.parent.parent / "samples" / "hard_cable_plant.xlsx"
    )
    return FileResponse(
        path=sample_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="hard_cable_plant.xlsx",
    )


@router.post("/templates/{template_id}/load")
async def load_reference_template(template_id: str, request: Request) -> ProblemDataset:
    """Explicitly copy an optional reference template into the user workspace."""
    _, repo, _, _ = _deps(request)
    ds = get_preset_dataset(template_id)
    compile_problem(ds)
    return repo.save_dataset(ds, workspace_id=_workspace_id(request))


@router.get("/datasets/{dataset_id}/template.xlsx")
async def download_dataset_template(dataset_id: str, request: Request) -> Response:
    """Export dataset as an editable multi-sheet Excel workbook."""
    _, repo, _, _ = _deps(request)
    ds = repo.get_dataset(dataset_id, workspace_id=_workspace_id(request))
    xlsx_bytes = await asyncio.to_thread(export_dataset_template_xlsx, ds)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{dataset_id}_template.xlsx"'},
    )


@router.post("/optimize")
async def optimize_sync(req: OptimizationRequest, request: Request) -> OptimizationResult:
    """Run synchronous optimization in worker thread and return full schedule, KPIs, and audit report."""
    _, repo, policy, _ = _deps(request)
    ws = _workspace_id(request)
    ds = repo.get_dataset(req.dataset_id, workspace_id=ws)
    result = await asyncio.to_thread(execute_optimization_sync, ds, req, policy)
    return repo.save_run(result, workspace_id=ws)


@router.post("/optimize/async")
async def optimize_async(req: OptimizationRequest, request: Request) -> dict[str, str]:
    """Start background optimization job and return run_id for SSE streaming."""
    _, _, _, job_manager = _deps(request)
    run_id = await job_manager.start_async_run(req, workspace_id=_workspace_id(request))
    return {"run_id": run_id, "stream_url": f"/api/runs/{run_id}/stream"}


@router.get("/runs/{run_id}/stream")
async def stream_run(run_id: str, request: Request) -> StreamingResponse:
    """Stream live convergence telemetry and final schedule over Server-Sent Events."""
    _, _, _, job_manager = _deps(request)
    ws = _workspace_id(request)

    async def _event_gen():
        async for ev in job_manager.subscribe(run_id, workspace_id=ws):
            yield f"event: {ev['type']}\ndata: {json.dumps(ev['data'])}\n\n"

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/runs")
async def list_runs(
    request: Request, dataset_id: str | None = None, limit: int = 25
) -> list[dict[str, Any]]:
    """List recent optimization runs."""
    _, repo, _, _ = _deps(request)
    return repo.list_runs(dataset_id=dataset_id, limit=limit, workspace_id=_workspace_id(request))


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> OptimizationResult:
    """Retrieve full optimization result by run_id."""
    _, repo, _, _ = _deps(request)
    return repo.get_run(run_id, workspace_id=_workspace_id(request))


@router.get("/runs/{run_id}/export.xlsx")
async def export_run_xlsx(run_id: str, request: Request) -> Response:
    """Export optimized schedule, machine utilization, and KPIs as Excel workbook."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    t0 = time.monotonic()
    run = repo.get_run(run_id, workspace_id=ws)
    xlsx_bytes = await asyncio.to_thread(export_schedule_report_xlsx, run)
    store = getattr(request.app.state, "object_store", None)
    if store is not None:
        key = f"exports/{ws}/{run.dataset_id}_{run.run_id}.xlsx"
        backend = store.put_bytes(
            key,
            xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        repo.record_artifact(
            object_key=key,
            workspace_id=ws,
            category="xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            size_bytes=len(xlsx_bytes),
            storage_backend=backend,
        )
    repo.record_script_log(
        script_code="EXP_XLSX",
        script_name=f"Экспорт плана и KPI в Excel ({run.method.value.upper()})",
        category="export",
        status="OK",
        duration_sec=time.monotonic() - t0,
        rows_processed=len(run.operations),
        dataset_id=run.dataset_id,
        summary=f"Файл {run.dataset_id}_{run.method.value}.xlsx",
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{run.dataset_id}_{run.method.value}.xlsx"'
        },
    )


@router.get("/neural/status")
async def neural_status(request: Request) -> dict[str, Any]:
    """Return NeuroSchedule MLP architecture, training stats, and feature importances."""
    _, _, policy, _ = _deps(request)
    return {
        "architecture": f"Residual MLP ({policy.in_dim} -> {policy.hidden_dim} -> {policy.hidden_dim} -> {policy.out_dim})",
        "optimizer": "AdamW + Cosine Annealing",
        "trained_epochs": policy.trained_epochs,
        "trained_samples": policy.trained_samples,
        "last_val_loss": policy.last_val_loss,
        "last_uplift_vs_edd_pct": policy.last_uplift_pct,
        "feature_importance": policy.feature_importance or policy.compute_feature_importance(),
    }


@router.post("/neural/train")
async def train_neural(req: NeuralTrainRequest, request: Request) -> dict[str, Any]:
    """Trigger self-supervised imitation training on elite ALNS solutions."""
    settings, repo, policy, _ = _deps(request)
    ws = _workspace_id(request)
    extra = (
        [repo.get_dataset(d.id, workspace_id=ws) for d in repo.list_datasets(workspace_id=ws)[:4]]
        if req.include_stored_datasets
        else None
    )
    t0 = time.monotonic()
    summary = await asyncio.to_thread(
        train_neural_policy,
        policy,
        num_instances=req.num_instances,
        epochs=req.epochs,
        extra_datasets=extra,
        save_path=settings.neural_weights_path,
        seed=req.seed,
    )
    store = getattr(request.app.state, "object_store", None)
    if store is not None:
        store.sync_file_up(
            settings.neural_weights_path,
            "models/neuro_policy.npz",
            content_type="application/octet-stream",
        )
    repo.record_script_log(
        script_code="TRAIN_MLP",
        script_name="Дообучение нейросети NeuroSchedule MLP",
        category="calc",
        status="OK",
        duration_sec=time.monotonic() - t0,
        rows_processed=summary.sample_count,
        summary=f"val_loss={summary.val_loss:.4f}, прирост vs EDD={summary.uplift_vs_edd_pct:+.2f}%",
    )
    return {
        "epochs": summary.epochs,
        "sample_count": summary.sample_count,
        "initial_loss": summary.initial_loss,
        "final_loss": summary.final_loss,
        "val_loss": summary.val_loss,
        "rank_correlation": summary.rank_correlation,
        "uplift_vs_edd_pct": summary.uplift_vs_edd_pct,
        "loss_history": summary.loss_history,
        "feature_importance": summary.feature_importance,
    }


@router.post("/benchmark/{dataset_id}")
async def benchmark_all_methods(
    dataset_id: str,
    request: Request,
    time_limit_sec: float = 1.5,
) -> dict[str, Any]:
    """Run head-to-head benchmark across EDD, SPT, WSPT, MIN_SETUP, ALNS, and NEURO_ALNS."""
    _, repo, policy, _ = _deps(request)
    ds = repo.get_dataset(dataset_id, workspace_id=_workspace_id(request))
    results: list[dict[str, Any]] = []
    for method in (
        SolverMethod.EDD,
        SolverMethod.SPT,
        SolverMethod.WSPT,
        SolverMethod.ATCS,
        SolverMethod.MIN_SETUP,
        SolverMethod.ALNS,
        SolverMethod.NEURO_ALNS,
    ):
        opt_req = OptimizationRequest(
            dataset_id=dataset_id,
            method=method,
            time_limit_sec=min(max(time_limit_sec, 0.3), 8.0),
            workers=1 if method not in (SolverMethod.ALNS, SolverMethod.NEURO_ALNS) else 2,
            compare_baselines=False,
        )
        res = await asyncio.to_thread(execute_optimization_sync, ds, opt_req, policy)
        results.append(
            {
                "method": method.value,
                "total_cost": res.kpis.total_cost,
                "tardiness_cost": res.kpis.tardiness_cost,
                "setup_cost": res.kpis.setup_cost,
                "makespan_min": res.kpis.makespan_min,
                "late_jobs_count": res.kpis.late_jobs_count,
                "on_time_pct": res.kpis.on_time_pct,
                "runtime_sec": res.runtime_sec,
                "is_valid": res.validation.is_valid,
            }
        )
    repo.record_script_log(
        script_code="BENCHMARK_7",
        script_name="Бенчмарк 7 алгоритмов планирования",
        category="calc",
        status="OK",
        duration_sec=round(sum(r["runtime_sec"] for r in results), 3),
        rows_processed=len(ds.jobs),
        dataset_id=dataset_id,
        summary=f"Лучший: {min(results, key=lambda x: x['total_cost'])['method'].upper()}",
    )
    return {"dataset_id": dataset_id, "dataset_name": ds.name, "results": results}


# --- D01.01 Script Audit Logs, OLAP MultiCube & External DB/HTTP Connectors ---


@router.get("/scripts/logs")
async def get_script_logs(request: Request, limit: int = 50) -> list[dict[str, Any]]:
    """Return execution audit log entries for D01.01 script monitoring."""
    _, repo, _, _ = _deps(request)
    return repo.list_script_logs(limit=limit)


@router.get("/scripts/logs/{log_id}/errors")
async def get_script_log_errors(log_id: str, request: Request) -> list[dict[str, Any]]:
    """Drill down into detailed row-level errors for a script log record."""
    _, repo, _, _ = _deps(request)
    return repo.get_log_errors(log_id)


class SqlConnectorRequest(BaseModel):
    """Read-only SQL connector request for PostgreSQL or SQLite."""

    engine: str = Field(default="sqlite")
    dsn: str = Field(..., min_length=1)
    query: str = Field(..., min_length=6)
    dataset_name: str = Field(default="SQL Импорт")
    mapping: dict[str, str] | None = None


@router.post("/integrations/sql/preview")
async def sql_preview(req: SqlConnectorRequest, request: Request) -> dict[str, Any]:
    """Preview columns and first rows from a read-only PostgreSQL/SQLite query."""
    settings, _, _, _ = _deps(request)
    sqlite_root = settings.allowed_sqlite_dir or (settings.data_dir if settings.api_token else None)
    res = await fetch_sql_table(
        engine=req.engine,
        dsn=req.dsn,
        query=req.query,
        limit=25,
        allowed_sqlite_root=sqlite_root,
    )
    return {
        "columns": res["columns"],
        "preview_rows": res["rows"][:10],
        "row_count": res["row_count"],
    }


@router.post("/integrations/sql/import")
async def sql_import(req: SqlConnectorRequest, request: Request) -> ProblemDataset:
    """Import rows from PostgreSQL/SQLite into OptiForge and record script audit log."""
    settings, repo, _, _ = _deps(request)
    sqlite_root = settings.allowed_sqlite_dir or (settings.data_dir if settings.api_token else None)
    t0 = time.monotonic()
    try:
        res = await fetch_sql_table(
            engine=req.engine,
            dsn=req.dsn,
            query=req.query,
            allowed_sqlite_root=sqlite_root,
        )
        ds, row_errors = rows_dicts_to_problem_dataset(
            raw_rows=res["rows"],
            dataset_name=req.dataset_name,
            source_label=f"SQL:{req.engine}",
            mapping=req.mapping,
        )
        compile_problem(ds)
        saved = repo.save_dataset(ds, workspace_id=_workspace_id(request))
        repo.record_script_log(
            script_code=f"IMP_{req.engine.upper()}",
            script_name=f"Импорт из {req.engine.upper()} (OLTP)",
            category="import",
            status="OK" if not row_errors else "ERROR",
            duration_sec=time.monotonic() - t0,
            rows_processed=len(saved.jobs),
            dataset_id=saved.id,
            summary=f"Импортировано {len(saved.jobs)} строк",
            errors=row_errors,
        )
        return saved
    except Exception as exc:
        repo.record_script_log(
            script_code=f"IMP_{req.engine.upper()}",
            script_name=f"Импорт из {req.engine.upper()} (OLTP)",
            category="import",
            status="ERROR",
            duration_sec=time.monotonic() - t0,
            summary=str(exc),
            errors=[{"source_name": req.engine, "message": str(exc)}],
        )
        raise


class HttpConnectorRequest(BaseModel):
    """External REST JSON connector request."""

    url: str = Field(..., min_length=8)
    dataset_name: str = Field(default="REST API Импорт")
    mapping: dict[str, str] | None = None


@router.post("/integrations/http/preview")
async def http_preview(req: HttpConnectorRequest) -> dict[str, Any]:
    """Preview JSON array columns and rows from an external REST source."""
    res = await fetch_http_json_table(url=req.url, limit=25)
    return {
        "columns": res["columns"],
        "preview_rows": res["rows"][:10],
        "row_count": res["row_count"],
    }


@router.post("/integrations/http/import")
async def http_import(req: HttpConnectorRequest, request: Request) -> ProblemDataset:
    """Import rows from external REST JSON source and record script audit log."""
    _, repo, _, _ = _deps(request)
    t0 = time.monotonic()
    try:
        res = await fetch_http_json_table(url=req.url)
        ds, row_errors = rows_dicts_to_problem_dataset(
            raw_rows=res["rows"],
            dataset_name=req.dataset_name,
            source_label="REST_API",
            mapping=req.mapping,
        )
        compile_problem(ds)
        saved = repo.save_dataset(ds, workspace_id=_workspace_id(request))
        repo.record_script_log(
            script_code="IMP_REST",
            script_name="Импорт из внешнего REST API",
            category="import",
            status="OK" if not row_errors else "ERROR",
            duration_sec=time.monotonic() - t0,
            rows_processed=len(saved.jobs),
            dataset_id=saved.id,
            summary=f"Импортировано {len(saved.jobs)} строк",
            errors=row_errors,
        )
        return saved
    except Exception as exc:
        repo.record_script_log(
            script_code="IMP_REST",
            script_name="Импорт из внешнего REST API",
            category="import",
            status="ERROR",
            duration_sec=time.monotonic() - t0,
            summary=str(exc),
            errors=[{"source_name": "REST_API", "message": str(exc)}],
        )
        raise


@router.get("/olap/{dataset_id}/multicube")
async def get_olap_multicube(
    dataset_id: str,
    request: Request,
    run_id: str | None = None,
    compare_run_id: str | None = None,
) -> dict[str, Any]:
    """Return OLAP dimensions, material balance ledger, flowchart, and version delta cube."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    ds = repo.get_dataset(dataset_id, workspace_id=ws)
    versions = repo.list_runs(dataset_id=dataset_id, limit=25, workspace_id=ws)

    active_run: OptimizationResult | None = None
    if run_id:
        active_run = repo.get_run(run_id, workspace_id=ws)
    elif versions:
        active_run = repo.get_run(versions[0]["run_id"], workspace_id=ws)

    compare_run: OptimizationResult | None = None
    if compare_run_id:
        compare_run = repo.get_run(compare_run_id, workspace_id=ws)
    elif len(versions) >= 2:
        compare_run = repo.get_run(versions[1]["run_id"], workspace_id=ws)

    custom_formulas = repo.get_kv(f"olap_formulas:{ws}:{dataset_id}")
    if custom_formulas is None:
        custom_formulas = repo.get_kv(f"olap_formulas:{dataset_id}")
    return await asyncio.to_thread(
        build_multicube_bundle,
        ds,
        versions=versions,
        active_run=active_run,
        compare_run=compare_run,
        custom_formulas=custom_formulas if isinstance(custom_formulas, list) else None,
    )


class OlapFormulaItem(BaseModel):
    """Custom AST-evaluated calculated KPI formula in OLAP MultiCube."""

    name: str = Field(..., min_length=1, max_length=100)
    formula: str = Field(..., min_length=1, max_length=240)


@router.get("/olap/{dataset_id}/formulas")
async def get_olap_formulas(dataset_id: str, request: Request) -> list[dict[str, str]]:
    """Return custom calculated formulas stored for a dataset's MultiCube."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    repo.get_dataset(dataset_id, workspace_id=ws)
    raw = repo.get_kv(f"olap_formulas:{ws}:{dataset_id}")
    if raw is None:
        raw = repo.get_kv(f"olap_formulas:{dataset_id}")
    return raw if isinstance(raw, list) else []


@router.put("/olap/{dataset_id}/formulas")
async def save_olap_formulas(
    dataset_id: str,
    formulas: list[OlapFormulaItem],
    request: Request,
) -> list[dict[str, str]]:
    """Persist custom AST formulas for a dataset's MultiCube."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    repo.get_dataset(dataset_id, workspace_id=ws)
    payload = [f.model_dump() for f in formulas]
    repo.save_kv(f"olap_formulas:{ws}:{dataset_id}", payload)
    return payload


@router.post("/schedule/{dataset_id}/montecarlo")
async def monte_carlo_stress_test(
    dataset_id: str,
    request: Request,
    run_id: str | None = None,
    simulations: int = 120,
    duration_cv: float = 0.15,
) -> MonteCarloReport:
    """Run P50/P95 stochastic Monte Carlo simulation over an existing schedule."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    ds = repo.get_dataset(dataset_id, workspace_id=ws)
    if run_id:
        run_res = repo.get_run(run_id, workspace_id=ws)
    else:
        runs = repo.list_runs(dataset_id, limit=1, workspace_id=ws)
        if not runs:
            raise OptiForgeError("Сначала выполните оптимизацию расписания для Монте-Карло теста")
        run_res = repo.get_run(runs[0]["run_id"], workspace_id=ws)
    return await asyncio.to_thread(
        run_monte_carlo_stress_test,
        ds,
        run_res,
        simulations=max(20, min(simulations, 500)),
        duration_cv=max(0.02, min(duration_cv, 0.5)),
    )


@router.post("/schedule/{dataset_id}/pareto")
async def compute_aps_pareto_frontier(dataset_id: str, request: Request) -> ParetoFrontierResponse:
    """Compute multi-objective Cost vs OTIF SLA Pareto trade-off frontier."""
    _, repo, policy, _ = _deps(request)
    ds = repo.get_dataset(dataset_id, workspace_id=_workspace_id(request))
    return await asyncio.to_thread(compute_pareto_frontier, ds, policy)


@router.get("/schedule/{dataset_id}/explain")
async def explain_aps_schedule_endpoint(
    dataset_id: str,
    request: Request,
    run_id: str | None = None,
) -> ExplainReport:
    """Return deterministic quantitative breakdown of cost drivers, bottlenecks & setups."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    ds = repo.get_dataset(dataset_id, workspace_id=ws)
    if run_id:
        run_res = repo.get_run(run_id, workspace_id=ws)
    else:
        runs = repo.list_runs(dataset_id, limit=1, workspace_id=ws)
        if not runs:
            raise OptiForgeError("Сначала выполните оптимизацию расписания для объяснения решения")
        run_res = repo.get_run(runs[0]["run_id"], workspace_id=ws)
    return await asyncio.to_thread(explain_schedule, ds, run_res)


@router.post("/schedule/{dataset_id}/what-if")
async def run_aps_what_if_endpoint(
    dataset_id: str,
    req: WhatIfRequest,
    request: Request,
) -> WhatIfResponse:
    """Run fast Base vs Stress What-If simulation over an existing APS schedule."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    ds = repo.get_dataset(dataset_id, workspace_id=ws)
    if req.run_id:
        run_res = repo.get_run(req.run_id, workspace_id=ws)
    else:
        runs = repo.list_runs(dataset_id, limit=1, workspace_id=ws)
        if not runs:
            raise OptiForgeError("Сначала выполните оптимизацию расписания для What-If анализа")
        run_res = repo.get_run(runs[0]["run_id"], workspace_id=ws)
    return await asyncio.to_thread(run_what_if_stress_test, ds, run_res, req)


# --- Universal Business & Financial Mix Optimizer (HiGHS LP/MILP + Nonlinear) ---


@router.get("/universal/templates")
async def get_universal_templates() -> list[UniversalModel]:
    """Return optional reference business mix models (Banking Portfolio, Logistics Mix)."""
    return list_universal_templates()


@router.post("/universal/solve")
async def solve_universal(model: UniversalModel, request: Request) -> UniversalSolveResult:
    """Solve any arbitrary business/banking/resource allocation model using HiGHS LP/MILP."""
    _, repo, _, _ = _deps(request)
    res = await asyncio.to_thread(solve_universal_model, model)
    repo.record_script_log(
        script_code="SOLVE_UNIVERSAL",
        script_name=f"Универсальный солвер ({model.name})",
        category="calc",
        status="OK" if res.status in ("OPTIMAL", "FEASIBLE") else "ERROR",
        duration_sec=res.runtime_sec,
        rows_processed=len(model.variables),
        summary=f"{res.solver_engine}: {res.status}, цель={res.objective_value}",
        errors=(
            [{"source_name": "UniversalSolver", "message": res.bottleneck_insights[0]}]
            if res.status == "INFEASIBLE"
            else []
        ),
    )
    return res


@router.get("/universal/models")
async def list_saved_universal_models(request: Request) -> list[UniversalModelSummary]:
    """List persisted custom & industry business optimization models in active workspace."""
    _, repo, _, _ = _deps(request)
    return repo.list_universal_models(workspace_id=_workspace_id(request))


@router.post("/universal/models")
async def save_universal_model_endpoint(
    model: UniversalModel,
    request: Request,
    solve_now: bool = True,
) -> dict[str, Any]:
    """Save (create or update) a universal business model and optionally solve immediately."""
    _, repo, _, _ = _deps(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ws = _workspace_id(request)
    res: UniversalSolveResult | None = (
        await asyncio.to_thread(solve_universal_model, model) if solve_now else None
    )
    saved = repo.save_universal_model(model, last_result=res, actor=actor, workspace_id=ws)
    if res is not None and saved.id:
        res = res.model_copy(update={"model_id": saved.id})
        repo.save_universal_scenario(saved.id, res)
    repo.record_script_log(
        script_code="SAVE_MODEL",
        script_name=f"Сохранение модели ({saved.name})",
        category="calc",
        status="OK" if (res is None or res.status in {"OPTIMAL", "FEASIBLE"}) else "ERROR",
        duration_sec=res.runtime_sec if res else 0.01,
        rows_processed=len(saved.variables),
        username=actor,
        summary=f"[{saved.domain_category}/{saved.version_tag}] переменных={len(saved.variables)}, правил={len(saved.constraints)}",
    )
    await _event_bus(request).broadcast(
        ws,
        "model_saved",
        {
            "model_id": saved.id,
            "name": saved.name,
            "version_num": saved.version_num,
            "actor": actor,
        },
    )
    return {"model": saved, "result": res}


@router.get("/universal/models/{model_id}")
async def get_saved_universal_model(model_id: str, request: Request) -> dict[str, Any]:
    """Retrieve a saved universal model, latest result, and scenario history."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    model, last_res = repo.get_universal_model(model_id, workspace_id=ws)
    scenarios = repo.list_universal_scenarios(model_id, workspace_id=ws)
    return {"model": model, "last_result": last_res, "scenarios": scenarios}


@router.delete("/universal/models/{model_id}")
async def delete_saved_universal_model(model_id: str, request: Request) -> dict[str, str]:
    """Delete a saved universal model from SQLite."""
    _, repo, _, _ = _deps(request)
    repo.delete_universal_model(model_id, workspace_id=_workspace_id(request))
    return {"status": "deleted", "model_id": model_id}


@router.post("/universal/models/{model_id}/solve")
async def solve_saved_universal_model(
    model_id: str,
    request: Request,
    version_tag: str | None = None,
) -> UniversalSolveResult:
    """Re-solve a persisted universal model under a named scenario version and snapshot it."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    model, _ = repo.get_universal_model(model_id, workspace_id=ws)
    if version_tag:
        model = model.model_copy(update={"version_tag": version_tag})
        repo.save_universal_model(model, workspace_id=ws)
    res = await asyncio.to_thread(solve_universal_model, model)
    repo.save_universal_scenario(model_id, res)
    repo.record_script_log(
        script_code="SCENARIO_SOLVE",
        script_name=f"Сценарий «{model.version_tag}»: {model.name}",
        category="calc",
        status="OK" if res.status in {"OPTIMAL", "FEASIBLE"} else "ERROR",
        duration_sec=res.runtime_sec,
        rows_processed=len(model.variables),
        summary=f"{res.solver_engine}: {res.status}, цель={res.objective_value}",
    )
    return res


@router.get("/universal/models/{model_id}/scenarios")
async def get_universal_scenarios(model_id: str, request: Request) -> list[UniversalScenarioRecord]:
    """List scenario snapshots (Fact / Plan / Stress) for a saved universal model."""
    _, repo, _, _ = _deps(request)
    return repo.list_universal_scenarios(model_id, workspace_id=_workspace_id(request))


@router.post("/universal/export-xlsx")
async def export_universal_xlsx(model: UniversalModel) -> Response:
    """Solve and export any UniversalModel to a multi-sheet .xlsx workbook."""
    res = await asyncio.to_thread(solve_universal_model, model)
    raw = await asyncio.to_thread(export_universal_model_xlsx, model, result=res)
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="optiforge_model.xlsx"'},
    )


@router.post("/universal/import-xlsx")
async def import_universal_xlsx(
    request: Request,
    file: Annotated[UploadFile, File(...)],
) -> UniversalModel:
    """Parse an uploaded .xlsx workbook into a validated UniversalModel."""
    settings, repo, _, _ = _deps(request)
    t0 = time.monotonic()
    raw = await file.read()
    if len(raw) > settings.max_upload_bytes:
        raise OptiForgeError(
            "Файл превышает лимит 10 МБ",
            details={"size": len(raw), "limit": settings.max_upload_bytes},
        )
    model = import_universal_model_xlsx(raw)
    repo.record_script_log(
        script_code="IMP_UNIV_XLSX",
        script_name=f"Импорт модели из Excel ({file.filename or 'model.xlsx'})",
        category="import",
        status="OK",
        duration_sec=time.monotonic() - t0,
        rows_processed=len(model.variables) + len(model.constraints),
        summary=f"Импортировано: {len(model.variables)} перем., {len(model.constraints)} правил",
    )
    return model


@router.get("/universal/models/{model_id}/compare")
async def compare_saved_universal_scenarios(
    model_id: str,
    scenario_a: str,
    scenario_b: str,
    request: Request,
) -> ScenarioCompareResponse:
    """Compare two scenario snapshots (Fact vs Plan vs Stress) variable by variable."""
    _, repo, _, _ = _deps(request)
    repo.get_universal_model(model_id, workspace_id=_workspace_id(request))
    return compare_universal_scenarios(repo, model_id, scenario_a, scenario_b)


@router.post("/universal/models/{model_id}/workflow")
async def transition_model_workflow(
    model_id: str,
    req: WorkflowTransitionRequest,
    request: Request,
) -> UniversalModel:
    """OptiFlow governance status transition: DRAFT -> IN_REVIEW -> APPROVED -> LOCKED."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    role = getattr(request.state, "actor_role", "director")
    model, _ = repo.get_universal_model(model_id, workspace_id=ws)
    old_status = model.workflow_status

    if (old_status == "LOCKED" or req.status in ("APPROVED", "LOCKED")) and role != "director":
        raise HTTPException(
            status_code=403,
            detail="Утверждать и блокировать/разблокировать модели может только роль 'director'",
        )

    updated = model.model_copy(
        update={
            "workflow_status": req.status,
            "locked_by": actor if req.status == "LOCKED" else None,
        }
    )
    saved = repo.save_universal_model(
        updated, actor=actor, bypass_lock=True, workspace_id=_workspace_id(request)
    )
    repo.record_audit(
        entity_type="universal_model",
        entity_id=model_id,
        actor=actor,
        action="WORKFLOW_STATUS",
        field=saved.name,
        old_value=old_status,
        new_value=req.status,
        workspace_id=_workspace_id(request),
    )
    return saved


@router.post("/universal/breakback")
async def universal_top_down_breakback(req: BreakbackRequest) -> BreakbackResponse:
    """Anaplan/Optimacros Top-Down Breakback disaggregation respecting [lb, ub]."""
    return await asyncio.to_thread(apply_top_down_breakback, req)


# --- Cross-Domain Enterprise IBP Cascade ---


@router.get("/ibp/links")
async def get_default_ibp_links(request: Request) -> list[IBPLinkRule]:
    """Return persisted (or default) causal links across Sales, Fleet, Logistics, HR & FP&A."""
    _, repo, _, _ = _deps(request)
    return get_persisted_ibp_links(repo, workspace_id=_workspace_id(request))


@router.put("/ibp/links")
async def update_ibp_links(links: list[IBPLinkRule], request: Request) -> list[IBPLinkRule]:
    """Save customized cross-domain causal links for the Enterprise IBP Cascade."""
    _, repo, _, _ = _deps(request)
    return save_persisted_ibp_links(repo, links, workspace_id=_workspace_id(request))


@router.post("/ibp/cascade/compare-matrix")
async def ibp_cascade_compare_matrix(request: Request) -> CascadeMatrixResponse:
    """Kinaxis-style parallel 3-scenario evaluation (0.75x Stress vs 1.0x Base vs 1.25x Upside)."""
    _, repo, _, _ = _deps(request)
    return run_cascade_compare_matrix(repo, workspace_id=_workspace_id(request))


@router.get("/executive/driver-tree")
async def get_executive_driver_tree(request: Request) -> DriverTreeResponse:
    """Return consolidated Value Driver Tree linking operational drivers to holding EBITDA."""
    _, repo, _, _ = _deps(request)
    return build_holding_driver_tree(repo, workspace_id=_workspace_id(request))


@router.get("/audit-trail")
async def get_governance_audit_trail(request: Request, limit: int = 50) -> list[AuditTrailEntry]:
    """Return immutable cell & workflow governance audit history."""
    _, repo, _, _ = _deps(request)
    return repo.list_audit_trail(limit=max(1, min(limit, 200)), workspace_id=_workspace_id(request))


# --- RBAC Authentication & Users ---


class AuthLoginRequest(BaseModel):
    """Username + password login request."""

    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=4, max_length=128)
    display_name: str = Field(default="", max_length=100)
    role: str = Field(default="analyst")


@router.post("/auth/register-initial")
async def auth_register_initial(req: AuthLoginRequest, request: Request) -> dict[str, Any]:
    """Bootstrap the very first 'director' user if no users exist yet."""
    settings, repo, _, _ = _deps(request)
    if repo.list_users():
        raise HTTPException(status_code=403, detail="Первый администратор уже зарегистрирован")
    user = repo.upsert_user(
        req.username, req.password, role="director", display_name=req.display_name
    )
    token = _sign_session_token(
        user["username"], user["role"], settings.session_secret, ttl_sec=settings.session_ttl_sec
    )
    return {"token": token, "user": user}


@router.post("/auth/login")
async def auth_login(req: AuthLoginRequest, request: Request) -> dict[str, Any]:
    """Authenticate an RBAC user and return a signed HMAC session token."""
    settings, repo, _, _ = _deps(request)
    user = repo.verify_user(req.username, req.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")
    token = _sign_session_token(
        user["username"], user["role"], settings.session_secret, ttl_sec=settings.session_ttl_sec
    )
    return {"token": token, "user": user}


@router.post("/auth/logout")
async def auth_logout(request: Request) -> dict[str, str]:
    """Revoke active session token immediately (blacklist jti until expiry)."""
    settings, repo, _, _ = _deps(request)
    auth_hdr = request.headers.get("Authorization", "")
    supplied = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    if supplied.startswith("sess."):
        parsed = _parse_session_token(supplied, settings.session_secret)
        if parsed and parsed[3]:
            repo.revoke_session_token(parsed[3], username=parsed[0], expires_at=parsed[2])
            return {"status": "logged_out", "jti": parsed[3]}
    return {"status": "logged_out"}


@router.post("/auth/refresh")
async def auth_refresh(request: Request) -> dict[str, Any]:
    """Rotate active session token: revoke old jti and return a fresh session token."""
    settings, repo, _, _ = _deps(request)
    auth_hdr = request.headers.get("Authorization", "")
    supplied = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    if not supplied.startswith("sess."):
        raise HTTPException(
            status_code=401, detail="Требуется активный sess.* токен для обновления"
        )
    parsed = _parse_session_token(supplied, settings.session_secret)
    if parsed is None or (parsed[3] and repo.is_session_token_revoked(parsed[3])):
        raise HTTPException(status_code=401, detail="Сессия недействительна или уже отозвана")
    username, role, exp, old_jti = parsed
    if old_jti:
        repo.revoke_session_token(old_jti, username=username, expires_at=exp)
    new_token = _sign_session_token(
        username, role, settings.session_secret, ttl_sec=settings.session_ttl_sec
    )
    return {"token": new_token, "username": username, "role": role}


@router.get("/auth/me")
async def auth_me(request: Request) -> dict[str, Any]:
    """Inspect current auth configuration, user count, and active caller role."""
    settings, repo, _, _ = _deps(request)
    auth_hdr = request.headers.get("Authorization", "")
    supplied = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    if supplied and supplied.startswith("sess."):
        parsed = _verify_session_token(supplied, settings.session_secret, repo=repo)
        if parsed:
            return {
                "authenticated": True,
                "username": parsed[0],
                "role": parsed[1],
                "auth_required": settings.require_auth or bool(settings.api_token),
                "has_users": bool(repo.list_users()),
            }
    if supplied and settings.api_token and hmac.compare_digest(supplied, settings.api_token):
        return {
            "authenticated": True,
            "username": "api-admin",
            "role": "director",
            "auth_required": True,
            "has_users": bool(repo.list_users()),
        }
    return {
        "authenticated": False,
        "username": "anonymous",
        "role": "director" if not (settings.require_auth or settings.api_token) else "guest",
        "auth_required": settings.require_auth or bool(settings.api_token),
        "has_users": bool(repo.list_users()),
    }


@router.get("/auth/users")
async def auth_list_users(request: Request) -> list[dict[str, str]]:
    """List registered users (requires director role)."""
    if getattr(request.state, "actor_role", "director") != "director":
        raise HTTPException(status_code=403, detail="Требуется роль 'director'")
    _, repo, _, _ = _deps(request)
    return repo.list_users()


@router.post("/auth/users")
async def auth_create_user(req: AuthLoginRequest, request: Request) -> dict[str, str]:
    """Create or update an RBAC user (requires director role)."""
    if getattr(request.state, "actor_role", "director") != "director":
        raise HTTPException(
            status_code=403, detail="Создавать пользователей может только 'director'"
        )
    _, repo, _, _ = _deps(request)
    return repo.upsert_user(
        req.username, req.password, role=req.role, display_name=req.display_name
    )


@router.post("/ibp/cascade/run")
async def execute_ibp_cascade(
    req: IBPCascadeRequest,
    request: Request,
) -> IBPCascadeResponse:
    """Run an end-to-end holding cascade: Sales -> Fleet, Logistics, HR -> FP&A."""
    _, repo, _, _ = _deps(request)
    res = await asyncio.to_thread(run_ibp_cascade, req, repo, _workspace_id(request))
    repo.record_script_log(
        script_code="IBP_CASCADE",
        script_name=f"Сквозной IBP-каскад ({req.scenario_label}, x{req.sales_demand_multiplier:.2f})",
        category="calc",
        status="OK" if res.is_all_feasible else "ERROR",
        duration_sec=res.total_runtime_sec,
        rows_processed=len(res.steps),
        summary=f"EBITDA контура: {res.consolidated_ebitda_est:,.2f} млн ₽ | Согласован={'Да' if res.is_all_feasible else 'Нет'}",
        errors=(
            [{"source_name": "IBPCascade", "message": res.executive_verdict}]
            if not res.is_all_feasible
            else []
        ),
    )
    return res


# --- Executive Cockpit & Hybrid AI Copilot ---


@router.get("/executive/cockpit")
async def get_executive_cockpit(request: Request) -> ExecutiveCockpitResponse:
    """Return unified C-level health lights, top bottlenecks, and active saved models."""
    _, repo, _, _ = _deps(request)
    return build_executive_cockpit(repo, workspace_id=_workspace_id(request))


@router.post("/copilot/analyze")
async def copilot_analyze(req: CopilotAnalyzeRequest, request: Request) -> CopilotMemoResponse:
    """Generate C-level analytical memo from math outputs (Autonomous or External LLM)."""
    settings, repo, _, _ = _deps(request)
    return analyze_with_copilot(req, repo, allow_private_urls=settings.allow_private_urls)


@router.post("/copilot/build-model")
async def copilot_build_model(req: CopilotBuildRequest, request: Request) -> dict[str, Any]:
    """Construct a runnable UniversalModel from natural text description."""
    settings, repo, _, _ = _deps(request)
    t0 = time.monotonic()
    model, mode = build_model_from_prompt(req, allow_private_urls=settings.allow_private_urls)
    res = solve_universal_model(model)
    repo.record_script_log(
        script_code="AI_BUILD_MODEL",
        script_name=f"ИИ-сборка модели ({model.domain_category})",
        category="calc",
        status="OK" if res.status in {"OPTIMAL", "FEASIBLE"} else "ERROR",
        duration_sec=time.monotonic() - t0,
        rows_processed=len(model.variables),
        summary=f"Режим: {mode}, {res.solver_engine}, цель={res.objective_value}",
    )
    return {"mode": mode, "model": model, "preview_result": res}


# --- Sparse N-D Hypercube Constructor & Async Worker Queue ---


class UniversalAsyncJobRequest(BaseModel):
    """Queue either a HypercubeModel or a UniversalModel for background worker solve."""

    kind: str = Field(..., pattern="^(hypercube|universal)$")
    hypercube: HypercubeModel | None = None
    universal: UniversalModel | None = None


class WorkspaceCreateRequest(BaseModel):
    """Create or rename an isolated tenant/business-unit workspace."""

    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)


class ErpPreviewRequest(BaseModel):
    """Preview 1C OData / REST JSON / PostgreSQL / SQLite source and auto-suggest mapping."""

    source_type: str = Field(..., pattern="^(1c_odata|rest_json|sqlite|postgresql)$")
    url_or_dsn: str = Field(..., min_length=3, max_length=500)
    query: str = Field(default="SELECT * FROM jobs LIMIT 50", max_length=4000)
    auth_header: str = Field(default="", max_length=500)
    limit: int = Field(default=50, ge=1, le=500)


class ErpImportDatasetRequest(BaseModel):
    """Import rows from 1C / ERP / SQL using explicit column field_mapping."""

    source_type: str = Field(..., pattern="^(1c_odata|rest_json|sqlite|postgresql)$")
    url_or_dsn: str = Field(..., min_length=3, max_length=500)
    query: str = Field(default="SELECT * FROM jobs", max_length=4000)
    auth_header: str = Field(default="", max_length=500)
    dataset_name: str = Field(default="Импорт 1С/ERP", min_length=1, max_length=120)
    field_mapping: dict[str, str] = Field(default_factory=dict)


@router.get("/hypercubes/presets")
async def get_hypercube_presets() -> list[HypercubeModel]:
    """Return built-in multi-dimensional multi-period EPM hypercube blueprints."""
    return list_hypercube_presets()


@router.get("/hypercubes")
async def list_saved_hypercubes(request: Request) -> list[dict[str, Any]]:
    """List saved multi-dimensional hypercubes in active workspace."""
    _, repo, _, _ = _deps(request)
    return repo.list_hypercubes(workspace_id=_workspace_id(request))


@router.get("/hypercubes/{cube_id}")
async def get_saved_hypercube(cube_id: str, request: Request) -> dict[str, Any]:
    """Load saved hypercube definition and latest solve result."""
    _, repo, _, _ = _deps(request)
    cube, res = repo.get_hypercube(cube_id, workspace_id=_workspace_id(request))
    return {"hypercube": cube, "last_result": res}


@router.post("/hypercubes/solve")
async def solve_hypercube_endpoint(
    cube: HypercubeModel, request: Request
) -> HypercubeSolveResponse:
    """Compile N-D multi-period rolling hypercube (resolving cross-cube links) and solve."""
    settings, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    scoped = cube.model_copy(update={"workspace_id": ws})
    res = await asyncio.to_thread(
        compile_and_solve_hypercube_with_links,
        scoped,
        repo,
        max_cells=settings.max_hypercube_cells,
    )
    repo.record_script_log(
        script_code="SOLVE_HYPERCUBE",
        script_name=f"Гиперкуб N-D ({scoped.name})",
        category="calc",
        status="OK" if res.status in {"OPTIMAL", "FEASIBLE"} else "ERROR",
        duration_sec=res.runtime_sec,
        rows_processed=res.total_variables,
        summary=f"{res.solver_engine}, {len(res.slices)} срезов × {len(res.periods)} пер., цель={res.objective_value}",
    )
    return res


@router.post("/hypercubes/viewport")
async def hypercube_viewport_endpoint(
    req: HypercubeViewportRequest, request: Request
) -> HypercubeViewportResponse:
    """Slice a 2D window from a sparse N-D hypercube (supports millions+ logical cells)."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    cube = req.cube
    cells = req.cells
    if req.cube_id and cube is None:
        saved_cube, last_res = repo.get_hypercube(req.cube_id, workspace_id=ws)
        cube = saved_cube
        if not cells and last_res is not None:
            cells = last_res.cells
    if cube is None:
        raise OptiForgeError("Необходимо передать cube_id или описание куба")
    return await asyncio.to_thread(slice_hypercube_viewport, cube, cells, req)


@router.post("/hypercubes/export-xlsx")
async def export_hypercube_xlsx_endpoint(cube: HypercubeModel, request: Request) -> Response:
    """Solve (with cube links) and export N-D Hypercube + Hierarchy Rollups to .xlsx."""
    settings, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    scoped = cube.model_copy(update={"workspace_id": ws})
    res = await asyncio.to_thread(
        compile_and_solve_hypercube_with_links,
        scoped,
        repo,
        max_cells=settings.max_hypercube_cells,
    )
    xlsx_bytes = await asyncio.to_thread(export_hypercube_xlsx, scoped, res)
    fname = f"hypercube_{scoped.id or 'export'}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/hypercubes")
async def save_and_solve_hypercube(
    cube: HypercubeModel,
    request: Request,
    solve_now: bool = True,
) -> dict[str, Any]:
    """Save Hypercube to active workspace and optionally compute HiGHS solution."""
    settings, repo, _, _ = _deps(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ws = _workspace_id(request)
    scoped = cube.model_copy(update={"workspace_id": ws})
    res = (
        await asyncio.to_thread(
            compile_and_solve_hypercube_with_links,
            scoped,
            repo,
            max_cells=settings.max_hypercube_cells,
        )
        if solve_now
        else None
    )
    saved = repo.save_hypercube(scoped, last_result=res, actor=actor)
    if res is not None and saved.id:
        res = res.model_copy(update={"cube_id": saved.id})
    await _event_bus(request).broadcast(
        ws,
        "hypercube_saved",
        {
            "cube_id": saved.id,
            "name": saved.name,
            "version_num": saved.version_num,
            "actor": actor,
        },
    )
    return {"hypercube": saved, "result": res}


@router.get("/universal/jobs")
async def list_universal_jobs_endpoint(request: Request) -> list[dict[str, Any]]:
    """List persisted background worker jobs in current workspace."""
    _, repo, _, _ = _deps(request)
    return repo.list_universal_jobs(workspace_id=_workspace_id(request))


@router.post("/universal/jobs")
async def enqueue_universal_job(req: UniversalAsyncJobRequest, request: Request) -> dict[str, Any]:
    """Queue heavy Universal MILP or N-D Hypercube calculation in background worker pool."""
    _, repo, _, job_manager = _deps(request)
    ws = _workspace_id(request)
    if req.kind == "hypercube":
        if req.hypercube is None:
            raise HTTPException(status_code=422, detail="Укажите hypercube payload")
        cube = req.hypercube.model_copy(update={"workspace_id": ws})
        return job_manager.submit_universal_job(
            kind="hypercube",
            workspace_id=ws,
            fn=lambda: compile_and_solve_hypercube_with_links(cube, repo),
        )
    if req.universal is None:
        raise HTTPException(status_code=422, detail="Укажите universal payload")
    model = req.universal
    return job_manager.submit_universal_job(
        kind="universal",
        workspace_id=ws,
        fn=lambda: solve_universal_model(model),
    )


@router.get("/universal/jobs/{job_id}")
async def poll_universal_job(job_id: str, request: Request) -> dict[str, Any]:
    """Poll background worker job status and solved payload."""
    _, _, _, job_manager = _deps(request)
    job = job_manager.get_universal_job(job_id, workspace_id=_workspace_id(request))
    if job is None:
        raise HTTPException(status_code=404, detail=f"Задача '{job_id}' не найдена")
    return job


# --- Multi-Tenant Workspaces, Canvas Graph Layout & Enterprise SaaS Telemetry ---


@router.get("/workspaces")
async def list_workspaces_endpoint(request: Request) -> list[dict[str, str]]:
    """List available multi-tenant business workspaces."""
    _, repo, _, _ = _deps(request)
    return repo.list_workspaces()


@router.post("/workspaces")
async def create_workspace_endpoint(
    req: WorkspaceCreateRequest, request: Request
) -> dict[str, str]:
    """Create a new isolated tenant workspace."""
    _, repo, _, _ = _deps(request)
    return repo.create_workspace(req.id, req.name)


class WorkspaceRoleAssignRequest(BaseModel):
    """Assign tenant-scoped role override to a user."""

    username: str = Field(..., min_length=2, max_length=64)
    workspace_id: str = Field(default="default", min_length=1, max_length=64)
    role: str = Field(..., pattern="^(director|analyst|viewer)$")


@router.get("/auth/workspace-roles")
async def list_ws_roles_endpoint(request: Request) -> list[dict[str, str]]:
    """List per-workspace RBAC assignments."""
    _, repo, _, _ = _deps(request)
    return repo.list_workspace_roles(workspace_id=_workspace_id(request))


@router.post("/auth/workspace-roles")
async def set_ws_role_endpoint(req: WorkspaceRoleAssignRequest, request: Request) -> dict[str, str]:
    """Set per-workspace RBAC role override (requires director role)."""
    if getattr(request.state, "actor_role", "director") != "director":
        raise HTTPException(
            status_code=403, detail="Назначение прав по воркспейсам доступно только роли 'director'"
        )
    _, repo, _, _ = _deps(request)
    return repo.set_workspace_role(req.username, req.workspace_id, req.role)


@router.post("/onboarding/demo-holding")
async def onboarding_demo_holding(request: Request) -> dict[str, Any]:
    """1-Click Onboarding: spin up APS plant + S&OP/FP&A models + Linked N-D Hypercubes."""
    _, repo, policy, _ = _deps(request)
    ws = _workspace_id(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    return bootstrap_demo_holding(repo, policy, workspace_id=ws, actor=actor)


@router.get("/system/architecture")
async def get_system_architecture(request: Request) -> dict[str, Any]:
    """Expose enterprise SaaS architecture telemetry, Postgres migration DDL & SSO mode."""
    settings, repo, _, job_manager = _deps(request)
    ws = _workspace_id(request)
    return {
        "storage_active": "postgresql"
        if settings.database_url.startswith("postgres")
        else "sqlite_wal",
        "database_url_configured": bool(settings.database_url),
        "postgres_ddl": repo.get_postgres_migration_ddl(),
        "sso_enabled": bool(settings.sso_trusted_header),
        "sso_header": settings.sso_trusted_header or None,
        "workspaces_count": len(repo.list_workspaces()),
        "queued_universal_jobs": len(job_manager.universal_jobs),
        "persistent_jobs_count": len(repo.list_universal_jobs(workspace_id=ws, limit=100)),
        "max_workers": settings.max_workers,
    }


@router.get("/ibp/canvas")
async def get_ibp_canvas_layout(request: Request) -> dict[str, Any]:
    """Retrieve persisted visual drag-and-drop node positions for current workspace."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    saved = repo.get_kv(f"ibp_canvas_{ws}")
    if isinstance(saved, dict) and isinstance(saved.get("nodes"), list):
        return saved
    return {
        "nodes": [
            {"id": "sales_sop", "title": "Продажи и S&OP", "x": 30, "y": 40, "color": "#2563eb"},
            {
                "id": "production",
                "title": "Производство APS",
                "x": 310,
                "y": 40,
                "color": "#0891b2",
            },
            {"id": "rail_fleet", "title": "ЖД Парк и Тариф", "x": 30, "y": 195, "color": "#7c3aed"},
            {"id": "logistics", "title": "Склад и Закупки", "x": 310, "y": 195, "color": "#059669"},
            {"id": "hr_wfm", "title": "Персонал HR / WFM", "x": 590, "y": 195, "color": "#d97706"},
            {"id": "fpa", "title": "Казначейство FP&A", "x": 590, "y": 40, "color": "#0f172a"},
        ]
    }


@router.put("/ibp/canvas")
async def save_ibp_canvas_layout(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    """Persist visual node coordinates for Drag-and-Drop IBP architecture graph."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    nodes = payload.get("nodes", [])
    clean_nodes = [
        {
            "id": str(n.get("id", ""))[:40],
            "title": str(n.get("title", ""))[:80],
            "x": float(n.get("x", 20)),
            "y": float(n.get("y", 20)),
            "color": str(n.get("color", "#2563eb"))[:24],
        }
        for n in nodes
        if isinstance(n, dict) and n.get("id")
    ]
    out = {"nodes": clean_nodes}
    repo.save_kv(f"ibp_canvas_{ws}", out)
    return out


# --- 1C:OData / ERP / SQL Connector with Column Field-Mapping ---


async def _fetch_erp_rows(
    settings: Settings,
    source_type: str,
    url_or_dsn: str,
    query: str,
    auth_header: str,
    limit: int,
) -> dict[str, Any]:
    if source_type in ("1c_odata", "rest_json"):
        target_url = url_or_dsn.strip()
        if source_type == "1c_odata" and "$format=" not in target_url:
            sep = "&" if "?" in target_url else "?"
            target_url = f"{target_url}{sep}$format=json"
        hdrs = {"Authorization": auth_header.strip()} if auth_header.strip() else None
        return await fetch_http_json_table(
            url=target_url,
            limit=limit,
            headers=hdrs,
            allow_private=settings.allow_private_urls,
        )
    return await fetch_sql_table(
        engine=source_type,
        dsn=url_or_dsn,
        query=query,
        limit=limit,
        allowed_sqlite_root=settings.allowed_sqlite_dir,
    )


@router.post("/integrations/erp/preview")
async def preview_erp_source(req: ErpPreviewRequest, request: Request) -> dict[str, Any]:
    """Connect to 1C:OData / REST / PostgreSQL / SQLite, preview rows & suggest field mapping."""
    settings, _, _, _ = _deps(request)
    table = await _fetch_erp_rows(
        settings, req.source_type, req.url_or_dsn, req.query, req.auth_header, req.limit
    )
    return {
        "source_type": req.source_type,
        "columns": table["columns"],
        "row_count": table["row_count"],
        "sample_rows": table["rows"][:15],
        "suggested_mapping": suggest_erp_column_mapping(table["columns"]),
    }


@router.post("/integrations/erp/import-dataset")
async def import_erp_dataset(req: ErpImportDatasetRequest, request: Request) -> dict[str, Any]:
    """Ingest external 1C / ERP / PostgreSQL rows into workspace via explicit field_mapping."""
    settings, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    t0 = time.monotonic()
    table = await _fetch_erp_rows(
        settings, req.source_type, req.url_or_dsn, req.query, req.auth_header, 2000
    )
    ds, row_errors = rows_dicts_to_problem_dataset(
        raw_rows=table["rows"],
        dataset_name=req.dataset_name,
        source_label=f"{req.source_type.upper()}",
        mapping=req.field_mapping or None,
    )
    saved = repo.save_dataset(ds, workspace_id=ws)
    repo.record_script_log(
        script_code=f"ERP_{req.source_type.upper()}",
        script_name=f"Коннектор {req.source_type.upper()} ({saved.name})",
        category="import",
        status="OK",
        duration_sec=time.monotonic() - t0,
        rows_processed=len(saved.jobs),
        dataset_id=saved.id,
        summary=f"Загружено {len(saved.jobs)} заказов, отклонено строк: {len(row_errors)}",
        errors=row_errors,
    )
    return {"dataset": saved, "rejected_rows": len(row_errors)}


# --- Bi-Directional Scheduled ERP Sync Pipelines, Collaboration Comments & PG Sync ---


@router.get("/integrations/pipelines")
async def list_pipelines_endpoint(request: Request) -> list[dict[str, Any]]:
    """List saved scheduled ERP sync + write-back pipelines in active workspace."""
    _, repo, _, _ = _deps(request)
    return repo.list_sync_pipelines(workspace_id=_workspace_id(request))


@router.post("/integrations/pipelines")
async def save_pipeline_endpoint(req: SyncPipelineCreate, request: Request) -> dict[str, Any]:
    """Create or update a scheduled bi-directional ERP sync pipeline."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    payload = req.model_dump()
    payload["workspace_id"] = ws
    return repo.save_sync_pipeline(payload)


@router.post("/integrations/pipelines/{pipeline_id}/run")
async def run_pipeline_now_endpoint(pipeline_id: str, request: Request) -> dict[str, Any]:
    """Execute ERP sync -> ALNS re-optimization -> Write-Back Webhook immediately."""
    settings, repo, policy, _ = _deps(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ws = _workspace_id(request)
    p = repo.get_sync_pipeline(pipeline_id, workspace_id=ws)
    out = await execute_sync_pipeline(p, settings, repo, policy, actor=actor)
    await _event_bus(request).broadcast(
        ws,
        "erp_pipeline_run",
        {
            "pipeline_id": pipeline_id,
            "pipeline_name": p.get("name", pipeline_id),
            "summary": out.get("summary", ""),
            "actor": actor,
        },
    )
    return out


class PipelineToggleRequest(BaseModel):
    """Enable or pause a scheduled ERP sync pipeline."""

    enabled: bool


@router.post("/integrations/pipelines/{pipeline_id}/toggle")
async def toggle_pipeline_endpoint(
    pipeline_id: str,
    req: PipelineToggleRequest,
    request: Request,
) -> dict[str, Any]:
    """Enable or pause scheduled automatic execution of an ERP pipeline."""
    _, repo, _, _ = _deps(request)
    return repo.toggle_sync_pipeline(pipeline_id, req.enabled, workspace_id=_workspace_id(request))


@router.get("/integrations/scheduler/status")
async def get_scheduler_status(request: Request) -> dict[str, Any]:
    """Inspect background ERP cron scheduler telemetry and active scheduled pipelines."""
    settings, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    pipes = repo.list_sync_pipelines(workspace_id=ws)
    scheduled = [p for p in pipes if p.get("enabled", True) and int(p.get("interval_min") or 0) > 0]
    return {
        "enabled": settings.scheduler_enabled,
        "poll_interval_sec": settings.scheduler_poll_sec,
        "total_runs": getattr(request.app.state, "scheduler_runs_total", 0),
        "last_run_at": getattr(request.app.state, "scheduler_last_run_at", None),
        "active_scheduled_pipelines": len(scheduled),
        "workspace_pipelines": len(pipes),
    }


@router.get("/comments")
async def list_comments_endpoint(
    request: Request,
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> list[CommentEntry]:
    """List collaboration comments / @mentions in active workspace."""
    _, repo, _, _ = _deps(request)
    return repo.list_comments(
        workspace_id=_workspace_id(request),
        entity_type=entity_type,
        entity_id=entity_id,
    )


@router.post("/comments")
async def add_comment_endpoint(req: CommentCreateRequest, request: Request) -> CommentEntry:
    """Append a collaboration comment / @mention onto a model, hypercube, or cell."""
    _, repo, _, _ = _deps(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ws = _workspace_id(request)
    entry = repo.add_comment(
        workspace_id=ws,
        entity_type=req.entity_type,
        entity_id=req.entity_id,
        cell_key=req.cell_key,
        author=actor,
        body=req.body,
    )
    await _event_bus(request).broadcast(
        ws,
        "comment_added",
        {
            "entity_type": req.entity_type,
            "entity_id": req.entity_id,
            "cell_key": req.cell_key,
            "author": actor,
            "body": req.body[:120],
        },
    )
    return entry


@router.post("/system/postgres-sync")
async def sync_workspace_to_postgres_endpoint(request: Request) -> dict[str, Any]:
    """Mirror active workspace datasets, universal models, auth & hypercubes into PostgreSQL cluster."""
    settings, repo, _, _ = _deps(request)
    if not settings.database_url.startswith("postgres"):
        raise HTTPException(
            status_code=400,
            detail="Задайте OPTIFORGE_DATABASE_URL=postgresql://... для кластерной репликации в PostgreSQL",
        )
    ws = _workspace_id(request)
    pg_adapter = getattr(request.app.state, "pg_adapter", None)
    if pg_adapter is not None:
        return await pg_adapter.mirror_workspace(repo, workspace_id=ws)

    from app.storage.pg_adapter import mirror_workspace_to_postgres

    return await mirror_workspace_to_postgres(settings.database_url, repo, workspace_id=ws)


# --- Pillar 5: Data Quality Firewall, Tornado Sensitivity, Executive Board Pack & WebSocket Hub ---


@router.get("/datasets/{dataset_id}/dq-audit")
async def dq_audit_endpoint(dataset_id: str, request: Request) -> DataQualityReport:
    """Run pre-solve Data Quality & Anomaly Firewall diagnostics on an APS dataset."""
    _, repo, _, _ = _deps(request)
    ds = repo.get_dataset(dataset_id, workspace_id=_workspace_id(request))
    return await asyncio.to_thread(audit_dataset_quality, ds)


@router.post("/datasets/{dataset_id}/dq-autofix")
async def dq_autofix_endpoint(dataset_id: str, request: Request) -> dict[str, Any]:
    """Apply safe deterministic repairs to dataset anomalies and return new audit score."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ds = repo.get_dataset(dataset_id, workspace_id=ws)
    fixed_ds, fixes = await asyncio.to_thread(autofix_dataset_quality, ds)
    saved = repo.save_dataset(fixed_ds, workspace_id=ws) if fixes else ds
    report = await asyncio.to_thread(audit_dataset_quality, saved)
    repo.record_script_log(
        script_code="DQ_AUTOFIX",
        script_name=f"Data Quality Auto-Fix ({saved.name})",
        category="audit",
        status="OK",
        duration_sec=0.02,
        rows_processed=len(fixes),
        dataset_id=saved.id,
        username=actor,
        summary=f"Исправлено аномалий: {len(fixes)}, DQ Score: {report.score_pct}%",
    )
    return {"dataset": saved, "fixes_applied": fixes, "report": report}


@router.post("/universal/sensitivity")
async def universal_sensitivity_endpoint(
    req: SensitivityRequest,
    request: Request,
) -> SensitivityResponse:
    """Compute ranked Tornado ±pct parameter sensitivity across constraints & objective weights."""
    _, repo, _, _ = _deps(request)
    res = await asyncio.to_thread(analyze_universal_sensitivity, req)
    repo.record_script_log(
        script_code="TORNADO_SWEEP",
        script_name=f"Торнадо-анализ ({req.model.name}, ±{req.pct_swing:.0f}%)",
        category="calc",
        status="OK" if res.base_status in {"OPTIMAL", "FEASIBLE"} else "ERROR",
        duration_sec=0.05,
        rows_processed=len(res.drivers),
        summary=f"База={res.base_objective:,.2f} | Топ-драйверов={len(res.drivers)}",
    )
    return res


@router.get("/executive/board-pack")
async def export_executive_board_pack(
    request: Request,
    format: str = "html",
    download: bool = False,
) -> Response:
    """Export unified C-level Board Pack report as printable HTML (PDF-ready) or Markdown."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    store = getattr(request.app.state, "object_store", None)
    if format.lower() in {"md", "markdown"}:
        md = await asyncio.to_thread(build_board_pack_markdown, repo, ws)
        if download and store is not None:
            key = f"board-packs/{ws}/board_pack_{ws}.md"
            raw_b = md.encode("utf-8")
            backend = store.put_bytes(key, raw_b, content_type="text/markdown; charset=utf-8")
            repo.record_artifact(
                object_key=key,
                workspace_id=ws,
                category="board_pack",
                content_type="text/markdown; charset=utf-8",
                size_bytes=len(raw_b),
                storage_backend=backend,
            )
        headers = (
            {"Content-Disposition": f'attachment; filename="board_pack_{ws}.md"'}
            if download
            else {}
        )
        return PlainTextResponse(md, media_type="text/markdown; charset=utf-8", headers=headers)

    html_doc = await asyncio.to_thread(build_board_pack_html, repo, ws)
    if download and store is not None:
        key = f"board-packs/{ws}/board_pack_{ws}.html"
        raw_b = html_doc.encode("utf-8")
        backend = store.put_bytes(key, raw_b, content_type="text/html; charset=utf-8")
        repo.record_artifact(
            object_key=key,
            workspace_id=ws,
            category="board_pack",
            content_type="text/html; charset=utf-8",
            size_bytes=len(raw_b),
            storage_backend=backend,
        )
    headers = (
        {"Content-Disposition": f'attachment; filename="board_pack_{ws}.html"'} if download else {}
    )
    return HTMLResponse(html_doc, headers=headers)


# --- Pillar 6: Plan-vs-Fact Variance Bridge & Stochastic Business Monte Carlo VaR ---


@router.post("/universal/variance")
async def universal_variance_endpoint(
    req: VarianceRequest,
    request: Request,
) -> VarianceResponse:
    """Compute Plan-vs-Actual Variance Bridge (Volume / Rate / Mix attribution)."""
    _, repo, _, _ = _deps(request)
    res = await asyncio.to_thread(compute_universal_variance, req)
    repo.record_script_log(
        script_code="PLAN_FACT_VARIANCE",
        script_name=f"План-Факт мост ({req.plan_model.name})",
        category="calc",
        status="OK",
        duration_sec=0.04,
        rows_processed=len(res.items),
        summary=res.executive_summary[:180],
    )
    return res


@router.post("/hypercubes/variance")
async def hypercube_variance_endpoint(
    req: HypercubeVarianceRequest,
    request: Request,
) -> HypercubeVarianceResponse:
    """Compare two Hypercube models across slice x period cells."""
    _, _, _, _ = _deps(request)
    return await asyncio.to_thread(compute_hypercube_variance, req)


@router.post("/universal/montecarlo")
async def universal_montecarlo_endpoint(
    req: BusinessMonteCarloRequest,
    request: Request,
) -> BusinessMonteCarloResponse:
    """Run stochastic Monte Carlo VaR / Earnings-at-Risk stress test on a UniversalModel."""
    _, repo, _, _ = _deps(request)
    res = await asyncio.to_thread(run_business_monte_carlo, req)
    repo.record_script_log(
        script_code="BIZ_MONTECARLO",
        script_name=f"Монте-Карло VaR ({req.model.name}, N={req.simulations})",
        category="calc",
        status="OK" if res.feasible_count > 0 else "ERROR",
        duration_sec=0.08,
        rows_processed=req.simulations,
        summary=res.risk_verdict[:180],
    )
    return res


# --- Pillar 7: Interactive Gantt Rescheduler, Snapshot Rollback, Control Tower Alerts & Diagnostics ---


@router.post("/schedule/{dataset_id}/manual-adjust")
async def manual_gantt_adjust_endpoint(
    dataset_id: str,
    req: ManualAdjustRequest,
    request: Request,
) -> ManualAdjustResponse:
    """Apply planner Drag-and-Drop / Move adjustments and recompute schedule KPIs."""
    _, repo, policy, _ = _deps(request)
    ws = _workspace_id(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ds = repo.get_dataset(dataset_id, workspace_id=ws)
    base_res = None
    if req.run_id:
        base_res = repo.get_run(req.run_id, workspace_id=ws)
    else:
        runs = repo.list_runs(dataset_id, limit=1, workspace_id=ws)
        if runs:
            base_res = repo.get_run(runs[0]["run_id"], workspace_id=ws)

    out = await asyncio.to_thread(
        apply_manual_gantt_moves, ds, req, base_result=base_res, policy=policy
    )
    repo.save_run(out.result, workspace_id=ws)
    repo.record_script_log(
        script_code="MANUAL_GANTT_ADJUST",
        script_name=f"Ручная перестановка в Ганте ({ds.name})",
        category="calc",
        status="OK",
        duration_sec=out.result.runtime_sec,
        rows_processed=len(out.moved_jobs),
        dataset_id=dataset_id,
        username=actor,
        summary=f"Заказы: {', '.join(out.moved_jobs)} | Δ Издержек: {out.cost_delta:+,.2f} ₽ | Δ Цикла: {out.makespan_delta_min:+.1f}м",
    )
    return out


@router.post("/universal/models/{model_id}/scenarios/{scenario_id}/restore")
async def restore_universal_scenario_endpoint(
    model_id: str,
    scenario_id: str,
    request: Request,
) -> dict[str, Any]:
    """Time-travel restore a UniversalModel back to a saved historical scenario snapshot."""
    _, repo, _, _ = _deps(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ws = _workspace_id(request)
    restored, snap_res = repo.restore_universal_scenario(
        model_id, scenario_id, actor=actor, workspace_id=ws
    )
    repo.record_script_log(
        script_code="RESTORE_SNAPSHOT",
        script_name=f"Откат модели ({restored.name} -> {scenario_id})",
        category="calc",
        status="OK",
        duration_sec=0.02,
        rows_processed=len(restored.variables),
        username=actor,
        summary=f"Восстановлен снимок v{restored.version_num} [{restored.version_tag}]",
    )
    await _event_bus(request).broadcast(
        ws,
        "model_saved",
        {
            "model_id": restored.id,
            "name": restored.name,
            "version_num": restored.version_num,
            "actor": actor,
        },
    )
    return {"model": restored, "result": snap_res}


@router.get("/executive/alerts")
async def get_control_tower_alerts(request: Request) -> ControlTowerAlertsResponse:
    """Return prioritized Control Tower business & operational exceptions across workspace."""
    _, repo, _, _ = _deps(request)
    return build_control_tower_alerts(repo, workspace_id=_workspace_id(request))


@router.post("/alerts/dispatch")
async def dispatch_control_tower_alerts_endpoint(
    request: Request,
    req: AlertDispatchRequest | None = None,
) -> AlertDispatchResponse:
    """Send Control Tower alerts digest to Telegram and/or configured Webhook."""
    settings, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    alerts_resp = await asyncio.to_thread(build_control_tower_alerts, repo, workspace_id=ws)
    cfg = req or AlertDispatchRequest()
    return await asyncio.to_thread(
        dispatch_alerts_notification,
        alerts_resp,
        workspace_id=ws,
        telegram_bot_token=cfg.telegram_bot_token or settings.telegram_bot_token,
        telegram_chat_id=cfg.telegram_chat_id or settings.telegram_chat_id,
        webhook_url=cfg.webhook_url or settings.alert_webhook_url,
        only_critical=cfg.only_critical,
    )


@router.get("/system/diagnostics")
async def system_runtime_diagnostics(request: Request) -> dict[str, Any]:
    """Run live HiGHS micro-benchmark and report runtime, DB, Redis, S3, migrations, and WS metrics."""
    import shutil
    import sys

    import scipy
    from scipy.optimize import linprog

    settings, repo, _, job_mgr = _deps(request)
    t0 = time.monotonic()
    res = await asyncio.to_thread(
        lambda: linprog(
            c=[-3.0, -2.0], A_ub=[[1.0, 1.0]], b_ub=[10.0], bounds=(0, None), method="highs"
        )
    )
    bench_ms = round((time.monotonic() - t0) * 1000.0, 3)

    db_bytes = (
        await asyncio.to_thread(lambda: settings.db_path.stat().st_size)
        if settings.db_path.exists()
        else 0
    )
    disk = shutil.disk_usage(settings.db_path.parent)
    bus = _event_bus(request)
    ws = _workspace_id(request)
    store = getattr(request.app.state, "object_store", None)
    from app.engine.native_core import get_native_core_status

    return {
        "status": "healthy" if res.success else "degraded",
        "env_mode": settings.env_mode,
        "python_version": sys.version.split()[0],
        "scipy_version": scipy.__version__,
        "native_rust_core": get_native_core_status(),
        "highs_lp_benchmark_ms": bench_ms,
        "sqlite_db_kb": round(db_bytes / 1024.0, 2),
        "pg_status": getattr(request.app.state, "pg_status", {"connected": False}),
        "redis_status": {
            "configured": bool(settings.redis_url),
            "ws_pubsub_connected": bus.redis_connected,
            "jobs_connected": job_mgr.redis_connected,
        },
        "object_store": store.status() if store is not None else {"backend": "disabled"},
        "schema_migrations": repo.get_schema_migrations(),
        "ws_workspace_peers": bus.presence_count(ws),
        "ws_total_peers": bus.total_presence_count(),
        "active_aps_jobs": len(job_mgr.jobs),
        "disk_free_gb": round(disk.free / (1024**3), 2),
    }


@router.get("/storage/status")
async def get_object_storage_status(request: Request) -> dict[str, Any]:
    """Return configured S3/MinIO or Local Object Storage status."""
    store = getattr(request.app.state, "object_store", None)
    if store is None:
        return {"backend": "disabled", "s3_enabled": False}
    return store.status()


@router.get("/storage/artifacts")
async def list_workspace_artifacts(request: Request, limit: int = 50) -> list[dict[str, Any]]:
    """List exported XLSX/BoardPack/Model artifacts indexed for active workspace."""
    _, repo, _, _ = _deps(request)
    return repo.list_artifacts(workspace_id=_workspace_id(request), limit=max(1, min(limit, 200)))


# --- Optimacros-Style UX Dashboard Builder & Process/Action Chains ---


@router.get("/ux/dashboards")
async def list_ux_dashboards_endpoint(request: Request) -> list[dict[str, Any]]:
    """List saved custom UX dashboards in active workspace (with starter default)."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    items = repo.list_ux_dashboards(workspace_id=ws)
    if not items:
        starter = default_ux_items(ws)["dashboard"].model_dump()
        items = [repo.save_ux_dashboard(starter)]
    return items


@router.post("/ux/dashboards")
async def save_ux_dashboard_endpoint(req: UxDashboardSpec, request: Request) -> dict[str, Any]:
    """Create or update a custom UX dashboard layout."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    payload = req.model_dump()
    payload["workspace_id"] = ws
    return repo.save_ux_dashboard(payload)


@router.delete("/ux/dashboards/{dash_id}")
async def delete_ux_dashboard_endpoint(dash_id: str, request: Request) -> dict[str, str]:
    """Delete a custom UX dashboard."""
    _, repo, _, _ = _deps(request)
    repo.delete_ux_dashboard(dash_id, workspace_id=_workspace_id(request))
    return {"deleted": dash_id}


@router.get("/ux/processes")
async def list_ux_processes_endpoint(request: Request) -> list[dict[str, Any]]:
    """List saved multi-step Process/Action chains (with starter default)."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    items = repo.list_process_chains(workspace_id=ws)
    if not items:
        starter = default_ux_items(ws)["process"].model_dump()
        items = [repo.save_process_chain(starter)]
    return items


@router.post("/ux/processes")
async def save_ux_process_endpoint(req: ProcessChainSpec, request: Request) -> dict[str, Any]:
    """Create or update a multi-step Process/Action chain."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    payload = req.model_dump()
    payload["workspace_id"] = ws
    return repo.save_process_chain(payload)


@router.post("/ux/processes/{process_id}/run")
async def run_ux_process_endpoint(process_id: str, request: Request) -> ProcessExecutionReport:
    """Execute a saved Process/Action chain end-to-end."""
    settings, repo, policy, _ = _deps(request)
    ws = _workspace_id(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    raw = repo.get_process_chain(process_id, workspace_id=ws)
    chain = ProcessChainSpec.model_validate(raw)
    rep = await execute_process_chain(chain, settings, repo, policy, workspace_id=ws, actor=actor)
    await _event_bus(request).broadcast(
        ws,
        "erp_pipeline_run",
        {
            "pipeline_id": process_id,
            "pipeline_name": chain.name,
            "summary": f"{rep.status} ({len(rep.steps)} шагов)",
            "actor": actor,
        },
    )
    return rep


# --- Pillar 9: Service API Keys, Closed-Loop APS->FP&A Bridge & Prometheus /metrics ---


class ApiKeyCreateRequest(BaseModel):
    """Issue a workspace-scoped revocable Service API key."""

    name: str = Field(..., min_length=1, max_length=80)
    role: str = Field(default="analyst", pattern="^(director|analyst|viewer)$")


@router.get("/auth/api-keys")
async def list_service_api_keys(request: Request) -> list[dict[str, Any]]:
    """List Service API key metadata for active workspace."""
    _, repo, _, _ = _deps(request)
    return repo.list_api_keys(workspace_id=_workspace_id(request))


@router.post("/auth/api-keys")
async def issue_service_api_key(req: ApiKeyCreateRequest, request: Request) -> dict[str, Any]:
    """Issue a new revocable Service API key scoped to active workspace (director only)."""
    if getattr(request.state, "actor_role", "director") != "director":
        raise HTTPException(status_code=403, detail="Выпускать API-ключи может только 'director'")
    _, repo, _, _ = _deps(request)
    actor = getattr(request.state, "actor_username", "director")
    return repo.create_api_key(
        req.name,
        workspace_id=_workspace_id(request),
        role=req.role,
        actor=actor,
    )


@router.delete("/auth/api-keys/{key_id}")
async def revoke_service_api_key(key_id: str, request: Request) -> dict[str, str]:
    """Revoke a Service API key immediately (director only)."""
    if getattr(request.state, "actor_role", "director") != "director":
        raise HTTPException(status_code=403, detail="Отзывать API-ключи может только 'director'")
    _, repo, _, _ = _deps(request)
    actor = getattr(request.state, "actor_username", "director")
    repo.revoke_api_key(key_id, actor=actor, workspace_id=_workspace_id(request))
    return {"revoked": key_id}


@router.post("/schedule/{dataset_id}/sync-to-fpa")
async def sync_aps_to_fpa_endpoint(
    dataset_id: str,
    request: Request,
    req: ApsToFpaSyncRequest | None = None,
) -> ApsToFpaSyncResponse:
    """Push APS shop-floor economics (opex, setup, overtime, spoilage, procurement) into FP&A Hypercube."""
    _, repo, _, _ = _deps(request)
    ws = _workspace_id(request)
    actor = getattr(request.state, "actor_username", "planner@optiforge.local")
    ds = repo.get_dataset(dataset_id, workspace_id=ws)
    run_res = None
    if req and req.run_id:
        run_res = repo.get_run(req.run_id, workspace_id=ws)
    else:
        runs = repo.list_runs(dataset_id, limit=1, workspace_id=ws)
        if runs:
            run_res = repo.get_run(runs[0]["run_id"], workspace_id=ws)

    out = await asyncio.to_thread(
        sync_aps_schedule_to_fpa, ds, run_res, repo, req=req, workspace_id=ws, actor=actor
    )
    repo.record_script_log(
        script_code="APS_TO_FPA",
        script_name=f"Передача экономики цеха -> FP&A ({out.cube_name})",
        category="calc",
        status="OK",
        duration_sec=out.cube_result.runtime_sec,
        rows_processed=len(out.cube_result.cells),
        dataset_id=dataset_id,
        username=actor,
        summary=f"Выручка {out.total_aps_revenue_rub:,.0f} ₽ | Затраты {out.total_aps_cost_rub:,.0f} ₽ | EBITDA {out.net_aps_ebitda_rub:,.0f} ₽",
    )
    await _event_bus(request).broadcast(
        ws,
        "hypercube_saved",
        {
            "cube_id": out.cube_id,
            "name": out.cube_name,
            "version_num": 1,
            "actor": actor,
        },
    )
    return out


@ws_router.get("/metrics", include_in_schema=False)
async def prometheus_metrics_endpoint(request: Request) -> PlainTextResponse:
    """Expose Prometheus / OpenMetrics telemetry for Grafana and Kubernetes scraping."""
    settings = request.app.state.settings
    repo = request.app.state.repo
    job_mgr = request.app.state.job_manager
    bus = _event_bus(request)
    store = getattr(request.app.state, "object_store", None)
    pg_st = getattr(request.app.state, "pg_status", {})

    http_total = getattr(request.app.state, "http_requests_total", 0)
    status_counts = getattr(request.app.state, "http_status_counts", {})
    rate_limited = getattr(request.app.state, "rate_limited_total", 0)
    sched_runs = getattr(request.app.state, "scheduler_runs_total", 0)
    ds_count = len(repo.list_datasets())
    univ_count = len(repo.list_universal_models())
    hc_count = len(repo.list_hypercubes())
    db_bytes = (
        await asyncio.to_thread(lambda: settings.db_path.stat().st_size)
        if settings.db_path.exists()
        else 0
    )
    lines = [
        "# HELP optiforge_http_requests_total Total HTTP requests handled.",
        "# TYPE optiforge_http_requests_total counter",
        f"optiforge_http_requests_total {http_total}",
        "# HELP optiforge_http_requests_by_status HTTP responses grouped by status class.",
        "# TYPE optiforge_http_requests_by_status counter",
        f'optiforge_http_requests_by_status{{class="2xx"}} {status_counts.get("2xx", 0)}',
        f'optiforge_http_requests_by_status{{class="3xx"}} {status_counts.get("3xx", 0)}',
        f'optiforge_http_requests_by_status{{class="4xx"}} {status_counts.get("4xx", 0)}',
        f'optiforge_http_requests_by_status{{class="5xx"}} {status_counts.get("5xx", 0)}',
        "# HELP optiforge_rate_limited_total Requests rejected with HTTP 429 rate limit.",
        "# TYPE optiforge_rate_limited_total counter",
        f"optiforge_rate_limited_total {rate_limited}",
        "# HELP optiforge_scheduler_runs_total Automated ERP sync scheduler executions.",
        "# TYPE optiforge_scheduler_runs_total counter",
        f"optiforge_scheduler_runs_total {sched_runs}",
        "# HELP optiforge_datasets_total Stored APS datasets across workspaces.",
        "# TYPE optiforge_datasets_total gauge",
        f"optiforge_datasets_total {ds_count}",
        "# HELP optiforge_universal_models_total Stored Universal MILP/LP models.",
        "# TYPE optiforge_universal_models_total gauge",
        f"optiforge_universal_models_total {univ_count}",
        "# HELP optiforge_hypercubes_total Stored N-D Hypercubes.",
        "# TYPE optiforge_hypercubes_total gauge",
        f"optiforge_hypercubes_total {hc_count}",
        "# HELP optiforge_sqlite_db_bytes SQLite database size in bytes.",
        "# TYPE optiforge_sqlite_db_bytes gauge",
        f"optiforge_sqlite_db_bytes {db_bytes}",
        "# HELP optiforge_active_aps_jobs Active/cached APS optimization jobs.",
        "# TYPE optiforge_active_aps_jobs gauge",
        f"optiforge_active_aps_jobs {len(job_mgr.jobs)}",
        "# HELP optiforge_ws_peers_default Connected WebSocket peers in default workspace.",
        "# TYPE optiforge_ws_peers_default gauge",
        f"optiforge_ws_peers_default {bus.presence_count('default')}",
        "# HELP optiforge_ws_peers_total Total connected WebSocket peers across all workspaces.",
        "# TYPE optiforge_ws_peers_total gauge",
        f"optiforge_ws_peers_total {bus.total_presence_count()}",
        "# HELP optiforge_postgres_connected Whether PostgreSQL cluster pool is connected (1/0).",
        "# TYPE optiforge_postgres_connected gauge",
        f"optiforge_postgres_connected {1 if pg_st.get('connected') else 0}",
        "# HELP optiforge_redis_connected Whether Redis Pub/Sub cluster bus is connected (1/0).",
        "# TYPE optiforge_redis_connected gauge",
        f"optiforge_redis_connected {1 if bus.redis_connected else 0}",
        "# HELP optiforge_s3_enabled Whether S3/MinIO object store is active (1/0).",
        "# TYPE optiforge_s3_enabled gauge",
        f"optiforge_s3_enabled {1 if (store is not None and store.backend_name == 's3') else 0}",
    ]
    return PlainTextResponse(
        "\n".join(lines) + "\n", media_type="text/plain; version=0.0.4; charset=utf-8"
    )


@ws_router.websocket("/ws/workspace")
async def workspace_realtime_ws(
    websocket: WebSocket,
    workspace_id: str = "default",
    token: str = "",
) -> None:
    """Live per-workspace collaboration & event notification WebSocket channel."""
    settings = websocket.app.state.settings
    clean_ws = "".join(c for c in workspace_id if c.isalnum() or c in ("_", "-"))[:64] or "default"

    if settings.api_token or settings.require_auth:
        repo_inst = getattr(websocket.app.state, "repo", None)
        is_session = bool(
            token.startswith("sess.")
            and _verify_session_token(token, settings.session_secret, repo=repo_inst)
        )
        is_api_tok = bool(
            settings.api_token and token and hmac.compare_digest(token, settings.api_token)
        )
        is_svc_key = bool(
            token.startswith("ofk_")
            and repo_inst is not None
            and (v := repo_inst.verify_api_key(token)) is not None
            and v[2] in ("*", clean_ws)
        )
        if not (is_session or is_api_tok or is_svc_key):
            await websocket.close(code=4401)
            return

    bus = _event_bus(websocket)
    count = await bus.connect(websocket, clean_ws)
    await bus.broadcast(clean_ws, "presence", {"presence_count": count})
    try:
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json(
                    {"type": "pong", "presence_count": bus.presence_count(clean_ws)}
                )
    except WebSocketDisconnect:
        rem = await bus.disconnect(websocket, clean_ws)
        await bus.broadcast(clean_ws, "presence", {"presence_count": rem})
