"""Strongly typed Pydantic v2 domain models for production scheduling & IBP."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SolverMethod(StrEnum):
    """Supported optimization engines and dispatching baselines."""

    EDD = "edd"
    SPT = "spt"
    WSPT = "wspt"
    ATCS = "atcs"
    MIN_SETUP = "min_setup"
    ALNS = "alns"
    NEURO_ALNS = "neuro_alns"


class BlackoutWindow(BaseModel):
    """Non-working shift break, holiday, or scheduled PM window on a machine."""

    start_min: float = Field(..., ge=0.0)
    end_min: float = Field(..., gt=0.0)
    reason: str = Field(default="Сменный перерыв / ППР", max_length=100)

    @model_validator(mode="after")
    def _validate_range(self) -> BlackoutWindow:
        if self.end_min <= self.start_min:
            raise ValueError("BlackoutWindow end_min must be greater than start_min")
        return self


class MaterialRequirement(BaseModel):
    """Single BOM component requirement for a production order."""

    material_id: str = Field(..., min_length=1, max_length=64)
    qty: float = Field(..., gt=0.0)


class MachineSpec(BaseModel):
    """Production line / machine specification."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    speed_factor: float = Field(default=1.0, gt=0.05, le=20.0)
    hourly_cost: float = Field(default=0.0, ge=0.0)
    overtime_threshold_min: float = Field(default=480.0, ge=0.0)
    overtime_cost_per_hour: float = Field(default=0.0, ge=0.0)
    available_from_min: float = Field(default=0.0, ge=0.0)
    initial_family: str = Field(default="IDLE", max_length=64)
    maintenance_start_min: float | None = Field(default=None, ge=0.0)
    maintenance_end_min: float | None = Field(default=None, ge=0.0)
    blackout_windows: list[BlackoutWindow] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_maintenance(self) -> MachineSpec:
        if (self.maintenance_start_min is None) != (self.maintenance_end_min is None):
            raise ValueError(
                "Both maintenance_start_min and maintenance_end_min must be set together"
            )
        if (
            self.maintenance_start_min is not None
            and self.maintenance_end_min is not None
            and self.maintenance_end_min <= self.maintenance_start_min
        ):
            raise ValueError("maintenance_end_min must be greater than maintenance_start_min")
        return self


class JobSpec(BaseModel):
    """Production order / batch job specification."""

    id: str = Field(..., min_length=1, max_length=64)
    sku: str = Field(..., min_length=1, max_length=120)
    family: str = Field(default="GENERAL", min_length=1, max_length=64)
    quantity: float = Field(default=1.0, gt=0.0)
    base_duration_min: float = Field(..., gt=0.0, le=100_000.0)
    release_min: float = Field(default=0.0, ge=0.0)
    due_min: float = Field(..., gt=0.0)
    priority_weight: float = Field(default=100.0, ge=0.0)
    allowed_machines: list[str] = Field(default_factory=list)
    predecessor_ids: list[str] = Field(default_factory=list)
    material_id: str | None = Field(default=None, max_length=64)
    material_qty: float = Field(default=0.0, ge=0.0)
    bom_items: list[MaterialRequirement] = Field(default_factory=list)


class SetupRule(BaseModel):
    """Sequence-dependent changeover rule between product families."""

    from_family: str = Field(..., min_length=1, max_length=64)
    to_family: str = Field(..., min_length=1, max_length=64)
    setup_min: float = Field(..., ge=0.0, le=10_000.0)
    setup_cost: float = Field(default=0.0, ge=0.0)


class MaterialSpec(BaseModel):
    """Raw material / BOM stock profile with optional replenishment, shelf life & warehouse cap."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    initial_stock: float = Field(..., ge=0.0)
    replenishment_min: float | None = Field(default=None, ge=0.0)
    replenishment_qty: float = Field(default=0.0, ge=0.0)
    shelf_life_min: float | None = Field(default=None, gt=0.0)
    spoilage_cost_per_unit: float = Field(default=0.0, ge=0.0)
    max_storage_capacity: float | None = Field(default=None, gt=0.0)
    holding_cost_per_unit_hr: float = Field(default=0.0, ge=0.0)


class SupplierOffer(BaseModel):
    """Supplier procurement contract for a raw material (MOQ, lead time, price, shelf life)."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    material_id: str = Field(..., min_length=1, max_length=64)
    unit_price: float = Field(default=0.0, ge=0.0)
    min_order_qty: float = Field(default=0.0, ge=0.0)
    max_order_qty: float = Field(default=100_000.0, gt=0.0)
    lead_time_min: float = Field(default=0.0, ge=0.0)
    fixed_delivery_cost: float = Field(default=0.0, ge=0.0)
    shelf_life_min: float | None = Field(default=None, gt=0.0)


class ProcurementOrder(BaseModel):
    """Optimal supplier purchase order generated by the MILP procurement solver."""

    supplier_id: str
    supplier_name: str
    material_id: str
    delivery_min: float
    quantity: float
    unit_price: float
    fixed_cost: float
    total_cost: float


class ObjectiveWeights(BaseModel):
    """Configurable economic weights for multi-criteria optimization."""

    makespan_per_hour: float = Field(default=35.0, ge=0.0)
    tardiness_multiplier: float = Field(default=1.0, ge=0.0)
    setup_multiplier: float = Field(default=1.0, ge=0.0)
    run_cost_multiplier: float = Field(default=1.0, ge=0.0)
    overtime_multiplier: float = Field(default=1.0, ge=0.0)
    stockout_penalty_per_unit: float = Field(default=5000.0, ge=0.0)


class ProblemDataset(BaseModel):
    """Complete scheduling problem payload."""

    id: str | None = None
    name: str = Field(default="Новый производственный план", min_length=1, max_length=160)
    description: str = Field(default="", max_length=500)
    schedule_start_iso: str | None = Field(default=None, max_length=40)
    machines: list[MachineSpec] = Field(..., min_length=1)
    jobs: list[JobSpec] = Field(..., min_length=1)
    setup_rules: list[SetupRule] = Field(default_factory=list)
    materials: list[MaterialSpec] = Field(default_factory=list)
    suppliers: list[SupplierOffer] = Field(default_factory=list)
    weights: ObjectiveWeights = Field(default_factory=ObjectiveWeights)
    default_setup_min: float = Field(default=0.0, ge=0.0)
    default_setup_cost: float = Field(default=0.0, ge=0.0)


class DatasetSummary(BaseModel):
    """Lightweight dataset metadata for list views."""

    id: str
    name: str
    description: str
    machine_count: int
    job_count: int
    setup_rule_count: int
    material_count: int
    total_base_hours: float
    created_at: str


class ScheduledOperation(BaseModel):
    """Single scheduled job with exact changeover and timing telemetry."""

    job_id: str
    sku: str
    family: str
    quantity: float
    machine_id: str
    machine_name: str
    position: int
    prev_family: str
    setup_start_min: float
    setup_min: float
    setup_cost: float
    start_min: float
    end_min: float
    duration_min: float
    release_min: float
    due_min: float
    tardiness_min: float
    tardiness_cost: float
    run_cost: float
    overtime_cost: float
    priority_weight: float
    predecessor_ids: list[str] = Field(default_factory=list)
    material_id: str | None = None
    material_qty: float = 0.0
    bom_items: list[MaterialRequirement] = Field(default_factory=list)
    neural_risk: float = 0.0
    wait_predecessor_min: float = 0.0
    wait_release_min: float = 0.0
    wait_line_queue_min: float = 0.0
    wait_maintenance_min: float = 0.0
    bottleneck_reason: str = "В графике"


class MachineScheduleSummary(BaseModel):
    """Aggregated utilization and cost telemetry for one production line."""

    machine_id: str
    machine_name: str
    job_count: int
    busy_min: float
    setup_min: float
    idle_min: float
    end_min: float
    utilization_pct: float
    run_cost: float
    setup_cost: float
    overtime_cost: float
    tardiness_cost: float


class KPIBreakdown(BaseModel):
    """Multi-dimensional economic and operational KPIs."""

    total_cost: float
    tardiness_cost: float
    setup_cost: float
    run_cost: float
    overtime_cost: float
    makespan_cost: float
    stockout_penalty: float
    holding_cost: float = 0.0
    spoilage_cost: float = 0.0
    procurement_cost: float = 0.0
    makespan_min: float
    total_tardiness_min: float
    total_setup_min: float
    total_proc_min: float
    late_jobs_count: int
    on_time_pct: float
    utilization_pct: float
    material_shortage_units: float
    material_spoilage_units: float = 0.0
    storage_overflow_units: float = 0.0


class ConvergencePoint(BaseModel):
    """Single telemetry snapshot during optimization search."""

    iteration: int
    elapsed_sec: float
    best_cost: float
    current_cost: float
    temperature: float


class OperatorStats(BaseModel):
    """Adaptive weight and selection frequency for an ALNS operator."""

    name: str
    kind: Literal["destroy", "repair"]
    weight: float
    uses: int
    improvements: int


class NeuralPrediction(BaseModel):
    """Neural policy inference output for an order."""

    job_id: str
    priority_score: float
    delay_risk: float


class ValidationIssue(BaseModel):
    """Single constraint violation discovered by the independent auditor."""

    severity: Literal["error", "warning"]
    constraint: str
    message: str
    job_id: str | None = None
    machine_id: str | None = None


class ValidationReport(BaseModel):
    """Zero-trust audit certificate verifying all hard constraints."""

    is_valid: bool
    checked_operations: int
    checked_machines: int
    checked_materials: int
    issues: list[ValidationIssue] = Field(default_factory=list)


class OptimizationRequest(BaseModel):
    """User request to optimize a dataset."""

    dataset_id: str
    method: SolverMethod = SolverMethod.NEURO_ALNS
    time_limit_sec: float = Field(default=3.0, ge=0.2, le=30.0)
    workers: int = Field(default=2, ge=1, le=8)
    seed: int = Field(default=42, ge=0, le=1_000_000)
    compare_baselines: bool = Field(default=True)


class BaselineComparison(BaseModel):
    """Compact summary of a baseline run for side-by-side ROI comparison."""

    method: SolverMethod
    total_cost: float
    tardiness_cost: float
    setup_cost: float
    makespan_min: float
    late_jobs_count: int
    on_time_pct: float
    runtime_sec: float


class OptimizationResult(BaseModel):
    """Full optimization run result persisted and rendered in the UI."""

    run_id: str
    dataset_id: str
    dataset_name: str
    schedule_start_iso: str | None = None
    method: SolverMethod
    status: Literal["completed", "failed", "cancelled"]
    runtime_sec: float
    iterations: int
    workers_used: int
    seed: int
    improvement_vs_edd_pct: float
    kpis: KPIBreakdown
    machine_summaries: list[MachineScheduleSummary]
    operations: list[ScheduledOperation]
    convergence: list[ConvergencePoint]
    operator_stats: list[OperatorStats]
    baselines: list[BaselineComparison]
    neural_predictions: list[NeuralPrediction]
    procurement_plan: list[ProcurementOrder] = Field(default_factory=list)
    validation: ValidationReport
    created_at: str


class MonteCarloReport(BaseModel):
    """Stochastic resilience stress-test telemetry (P50/P95 SLA & Cost) over perturbed inputs."""

    dataset_id: str
    run_id: str
    simulations: int
    duration_cv: float
    p50_total_cost: float
    p95_total_cost: float
    p50_on_time_pct: float
    p95_late_jobs: int
    spoilage_probability_pct: float
    stockout_probability_pct: float
    resilience_score: float
    risk_notes: list[str]
