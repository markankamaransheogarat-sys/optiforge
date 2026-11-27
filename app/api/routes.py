"""FastAPI router exposing OptiForge REST & SSE endpoints."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.jobs import OptimizationJobManager, execute_optimization_sync
from app.config import Settings
from app.domain.errors import OptiForgeError
from app.domain.models import (
    JobSpec,
    MachineSpec,
    ObjectiveWeights,
    OptimizationRequest,
    OptimizationResult,
    ProblemDataset,
    SolverMethod,
)
from app.engine.compiled import compile_problem
from app.engine.neural import NeuroSchedulePolicy, train_neural_policy
from app.io.presets import get_preset_dataset, list_presets
from app.io.spreadsheets import (
    build_dataset_from_mapping,
    export_dataset_template_xlsx,
    export_schedule_report_xlsx,
    inspect_spreadsheet_payload,
    parse_pasted_table,
    parse_spreadsheet_upload,
)
from app.storage.repository import OptiForgeRepository

router = APIRouter(prefix="/api", tags=["optiforge"])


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
    """List all stored datasets."""
    _, repo, _, _ = _deps(request)
    return [d.model_dump() for d in repo.list_datasets()]


@router.get("/datasets/{dataset_id}")
async def get_dataset(dataset_id: str, request: Request) -> ProblemDataset:
    """Get full dataset JSON including machines, jobs, setups, and materials."""
    _, repo, _, _ = _deps(request)
    return repo.get_dataset(dataset_id)


@router.post("/datasets")
async def create_or_update_dataset(dataset: ProblemDataset, request: Request) -> ProblemDataset:
    """Validate and save a ProblemDataset (e.g., edited in browser grid)."""
    _, repo, _, _ = _deps(request)
    compile_problem(dataset)
    return repo.save_dataset(dataset)


@router.delete("/datasets/{dataset_id}")
async def delete_dataset(dataset_id: str, request: Request) -> dict[str, str]:
    """Delete a dataset by ID."""
    _, repo, _, _ = _deps(request)
    repo.delete_dataset(dataset_id)
    return {"deleted": dataset_id}


class PasteTableRequest(BaseModel):
    """Raw CSV/TSV text pasted directly from Excel or Google Sheets."""

    raw_text: str = Field(..., min_length=5)
    name: str | None = Field(default=None, max_length=160)


@router.post("/datasets/paste")
async def paste_dataset(req: PasteTableRequest, request: Request) -> ProblemDataset:
    """Import copied Excel/CSV rows directly from clipboard text."""
    _, repo, _, _ = _deps(request)
    ds = parse_pasted_table(req.raw_text, dataset_name=req.name)
    compile_problem(ds)
    return repo.save_dataset(ds)


@router.post("/datasets/upload")
async def upload_dataset(
    request: Request,
    file: Annotated[UploadFile, File()],
    name: Annotated[str | None, Form()] = None,
) -> ProblemDataset:
    """Import an .xlsx, .csv, or .json table into OptiForge."""
    settings, repo, _, _ = _deps(request)
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise OptiForgeError("Uploaded file exceeds 10 MB limit", details={"size": len(content)})
    ds = parse_spreadsheet_upload(file.filename or "upload.csv", content, dataset_name=name)
    compile_problem(ds)
    return repo.save_dataset(ds)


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
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise OptiForgeError("Файл превышает лимит 10 МБ", details={"size": len(content)})
    spec = json.loads(spec_json)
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
    return repo.save_dataset(ds)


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
async def download_hard_cable_plant() -> Response:
    """Download the 4-stage (180 ops, 14 lines, 100 setups, 3 BOM materials) Cable Plant stress-test XLSX."""
    sample_path = (
        Path(__file__).resolve().parent.parent.parent / "samples" / "hard_cable_plant.xlsx"
    )
    return Response(
        content=sample_path.read_bytes(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="hard_cable_plant.xlsx"'},
    )


@router.post("/templates/{template_id}/load")
async def load_reference_template(template_id: str, request: Request) -> ProblemDataset:
    """Explicitly copy an optional reference template into the user workspace."""
    _, repo, _, _ = _deps(request)
    ds = get_preset_dataset(template_id)
    compile_problem(ds)
    return repo.save_dataset(ds)


@router.get("/datasets/{dataset_id}/template.xlsx")
async def download_dataset_template(dataset_id: str, request: Request) -> Response:
    """Export dataset as an editable multi-sheet Excel workbook."""
    _, repo, _, _ = _deps(request)
    ds = repo.get_dataset(dataset_id)
    xlsx_bytes = export_dataset_template_xlsx(ds)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{dataset_id}_template.xlsx"'},
    )


@router.post("/optimize")
async def optimize_sync(req: OptimizationRequest, request: Request) -> OptimizationResult:
    """Run synchronous optimization and return full schedule, KPIs, and audit report."""
    _, repo, policy, _ = _deps(request)
    ds = repo.get_dataset(req.dataset_id)
    result = execute_optimization_sync(ds, req, policy)
    return repo.save_run(result)


@router.post("/optimize/async")
async def optimize_async(req: OptimizationRequest, request: Request) -> dict[str, str]:
    """Start background optimization job and return run_id for SSE streaming."""
    _, _, _, job_manager = _deps(request)
    run_id = await job_manager.start_async_run(req)
    return {"run_id": run_id, "stream_url": f"/api/runs/{run_id}/stream"}


@router.get("/runs/{run_id}/stream")
async def stream_run(run_id: str, request: Request) -> StreamingResponse:
    """Stream live convergence telemetry and final schedule over Server-Sent Events."""
    _, _, _, job_manager = _deps(request)

    async def _event_gen():
        async for ev in job_manager.subscribe(run_id):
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
    return repo.list_runs(dataset_id=dataset_id, limit=limit)


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> OptimizationResult:
    """Retrieve full optimization result by run_id."""
    _, repo, _, _ = _deps(request)
    return repo.get_run(run_id)


@router.get("/runs/{run_id}/export.xlsx")
async def export_run_xlsx(run_id: str, request: Request) -> Response:
    """Export optimized schedule, machine utilization, and KPIs as Excel workbook."""
    _, repo, _, _ = _deps(request)
    run = repo.get_run(run_id)
    xlsx_bytes = export_schedule_report_xlsx(run)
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
    extra = (
        [repo.get_dataset(d.id) for d in repo.list_datasets()[:4]]
        if req.include_stored_datasets
        else None
    )
    summary = train_neural_policy(
        policy,
        num_instances=req.num_instances,
        epochs=req.epochs,
        extra_datasets=extra,
        save_path=settings.neural_weights_path,
        seed=req.seed,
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
    ds = repo.get_dataset(dataset_id)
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
        res = execute_optimization_sync(ds, opt_req, policy)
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
    return {"dataset_id": dataset_id, "dataset_name": ds.name, "results": results}
