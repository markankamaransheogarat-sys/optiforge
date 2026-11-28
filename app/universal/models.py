"""Typed Pydantic v2 models for the Universal Multi-Domain Constructor & Executive Cockpit."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class DecisionVariable(BaseModel):
    """Any quantitative or binary business decision variable."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=160)
    var_type: Literal["continuous", "integer", "binary"] = "continuous"
    unit: str = Field(default="ед.", max_length=32)
    lower_bound: float = Field(default=0.0)
    upper_bound: float = Field(default=1e9)
    obj_coeff: float = Field(default=0.0)
    quad_coeff: float = Field(default=0.0)

    @model_validator(mode="after")
    def _check_bounds(self) -> DecisionVariable:
        if self.var_type == "binary":
            self.lower_bound = 0.0
            self.upper_bound = 1.0
        if self.upper_bound < self.lower_bound:
            raise ValueError(f"Variable '{self.id}': upper_bound < lower_bound")
        return self


class BusinessConstraint(BaseModel):
    """Linear business rule / resource limit / regulatory ratio / flow conservation."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=160)
    operator: Literal["<=", ">=", "=="] = "<="
    rhs: float
    unit: str = Field(default="", max_length=32)
    coefficients: dict[str, float] = Field(default_factory=dict)


DomainCategory = Literal[
    "fpa",
    "rail_fleet",
    "hr_wfm",
    "sales_sop",
    "banking",
    "logistics",
    "production",
    "general",
]


WorkflowStatus = Literal["DRAFT", "IN_REVIEW", "APPROVED", "LOCKED"]


class UniversalModel(BaseModel):
    """Complete arbitrary multi-domain business / FP&A / fleet / HR optimization problem."""

    id: str | None = None
    domain_category: DomainCategory = "general"
    version_tag: str = Field(default="План", max_length=40)
    workflow_status: WorkflowStatus = "DRAFT"
    locked_by: str | None = None
    version_num: int = Field(default=1, ge=1)
    expected_version: int | None = None
    name: str = Field(default="Универсальная бизнес-модель", min_length=1, max_length=160)
    description: str = Field(default="", max_length=600)
    sense: Literal["maximize", "minimize"] = "maximize"
    variables: list[DecisionVariable] = Field(..., min_length=1)
    constraints: list[BusinessConstraint] = Field(default_factory=list)


class UniversalVariableResult(BaseModel):
    """Optimal decision variable value and contribution."""

    id: str
    name: str
    var_type: str
    unit: str = ""
    value: float
    lower_bound: float
    upper_bound: float
    obj_coeff: float
    contribution: float
    bound_status: Literal["AT_LOWER", "AT_UPPER", "INTERIOR"]


class UniversalConstraintResult(BaseModel):
    """Constraint utilization, slack, and dual shadow price (marginal value)."""

    id: str
    name: str
    lhs: float
    operator: str
    rhs: float
    slack: float
    utilization_pct: float
    is_binding: bool
    shadow_price: float | None = None


class InfeasibilityDiagnostic(BaseModel):
    """Exact Elastic-LP shortfall explaining why an INFEASIBLE model has no solution."""

    constraint_id: str
    constraint_name: str
    operator: str
    rhs: float
    shortage_amount: float
    recommendation: str


class UniversalSolveResult(BaseModel):
    """Full mathematical & business insight output from the Universal Solver."""

    model_id: str | None = None
    model_name: str
    domain_category: str = "general"
    version_tag: str = "План"
    status: Literal["OPTIMAL", "FEASIBLE", "INFEASIBLE", "ERROR"]
    solver_engine: str
    sense: str
    objective_value: float
    runtime_sec: float
    variables: list[UniversalVariableResult]
    constraints: list[UniversalConstraintResult]
    bottleneck_insights: list[str]
    infeasibility_diagnostics: list[InfeasibilityDiagnostic] = Field(default_factory=list)
    solved_at: str | None = None


class UniversalModelSummary(BaseModel):
    """Compact saved model metadata for the Executive Cockpit and Model Selector."""

    id: str
    domain_category: str
    version_tag: str
    workflow_status: str = "DRAFT"
    locked_by: str | None = None
    version_num: int = 1
    name: str
    description: str
    sense: str
    variables_count: int
    constraints_count: int
    last_status: str | None = None
    last_objective: float | None = None
    last_engine: str | None = None
    updated_at: str


class UniversalScenarioRecord(BaseModel):
    """Versioned scenario run snapshot for Fact vs Plan vs Stress comparisons."""

    scenario_id: str
    model_id: str
    version_tag: str
    status: str
    solver_engine: str
    objective_value: float
    runtime_sec: float
    has_snapshot: bool = False
    created_at: str


class LLMConfig(BaseModel):
    """Optional OpenAI-compatible or local Ollama endpoint settings."""

    enabled: bool = False
    base_url: str = Field(default="http://127.0.0.1:11434/v1", max_length=300)
    api_key: str = Field(default="", max_length=300)
    model_name: str = Field(default="qwen2.5:14b", max_length=120)


class ExecutiveSignal(BaseModel):
    """Traffic-light KPI health tile for the Director Cockpit."""

    domain: str
    title: str
    status: Literal["OK", "WARN", "CRIT", "IDLE"]
    primary_metric: str
    subtext: str
    recommended_action: str
    model_id: str | None = None


class ExecutiveBottleneck(BaseModel):
    """Ranked high-ROI bottleneck across operations and saved universal models."""

    source: str
    constraint_name: str
    utilization_pct: float
    shadow_price: float | None = None
    action_hint: str


class ExecutiveCockpitResponse(BaseModel):
    """Unified C-level dashboard payload aggregating APS, Inventory, and Universal Models."""

    generated_at: str
    overall_health: Literal["OK", "WARN", "CRIT"]
    active_models_count: int
    aps_runs_count: int
    total_estimated_gain_label: str
    signals: list[ExecutiveSignal]
    top_bottlenecks: list[ExecutiveBottleneck]
    saved_models: list[UniversalModelSummary]
    ai_executive_brief: list[str]


class CopilotBuildRequest(BaseModel):
    """Request to build a UniversalModel from natural language problem description."""

    prompt: str = Field(..., min_length=5, max_length=4000)
    domain_category: DomainCategory = "general"
    llm_config: LLMConfig | None = None


class CopilotAnalyzeRequest(BaseModel):
    """Request for hybrid C-level analysis of a solved universal model or APS run."""

    model_id: str | None = None
    dataset_id: str | None = None
    solve_result: UniversalSolveResult | None = None
    llm_config: LLMConfig | None = None


class CopilotMemoResponse(BaseModel):
    """Structured executive memo generated by Autonomous ML/Dual Engine or External LLM."""

    mode: Literal["autonomous_hybrid", "external_llm"]
    headline: str
    key_findings: list[str]
    action_plan: list[str]
    risk_alerts: list[str]
    narrative: str


class IBPLinkRule(BaseModel):
    """Cross-domain causal driver link between two business models."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=160)
    source_domain: str = Field(..., min_length=1, max_length=64)
    source_metric: str = Field(default="sum_vars", max_length=80)
    target_domain: str = Field(..., min_length=1, max_length=64)
    target_constraint_id: str = Field(..., min_length=1, max_length=80)
    multiplier: float = 1.0
    offset: float = 0.0


class IBPCascadeRequest(BaseModel):
    """Run an integrated end-to-end enterprise cascade simulation across domains."""

    scenario_label: str = Field(default="Сквозной план компании", max_length=80)
    sales_demand_multiplier: float = Field(default=1.0, ge=0.3, le=2.5)
    links: list[IBPLinkRule] | None = None


class IBPCascadeStepResult(BaseModel):
    """Single domain node output inside the cross-model IBP cascade."""

    step_order: int
    domain_category: str
    title: str
    status: str
    solver_engine: str
    objective_value: float
    total_volume: float
    key_driver_summary: str
    applied_links: list[str]
    bottleneck_note: str


class IBPCascadeResponse(BaseModel):
    """Consolidated holding-wide optimization cascade across Sales, Fleet, Logistics, HR & FP&A."""

    scenario_label: str
    sales_demand_multiplier: float
    total_runtime_sec: float
    is_all_feasible: bool
    consolidated_ebitda_est: float
    steps: list[IBPCascadeStepResult]
    links_used: list[IBPLinkRule]
    executive_verdict: str


class ScenarioDeltaVar(BaseModel):
    """Variable-level delta comparison between two saved scenario runs."""

    var_id: str
    name: str
    unit: str
    val_a: float
    val_b: float
    delta: float
    delta_pct: float | None = None


class ScenarioCompareResponse(BaseModel):
    """Side-by-side comparison of two scenario snapshots for a universal model."""

    model_id: str
    model_name: str
    version_a: str
    version_b: str
    objective_a: float
    objective_b: float
    objective_delta: float
    variables_delta: list[ScenarioDeltaVar]


class WorkflowTransitionRequest(BaseModel):
    """OptiFlow governance status change request."""

    status: WorkflowStatus


class BreakbackRequest(BaseModel):
    """Anaplan/Optimacros-style top-down proportional breakback request."""

    model: UniversalModel
    current_values: dict[str, float] = Field(default_factory=dict)
    target_total: float
    mode: Literal["proportional", "equal"] = "proportional"


class BreakbackAllocation(BaseModel):
    """Single variable result after top-down breakback disaggregation."""

    id: str
    name: str
    unit: str
    old_value: float
    new_value: float
    delta: float
    clamped_by_bound: bool


class BreakbackResponse(BaseModel):
    """Full result of top-down breakback calculation respecting variable bounds."""

    requested_total: float
    achieved_total: float
    residual: float
    allocations: list[BreakbackAllocation]


class DriverNode(BaseModel):
    """Node in the interactive Value Driver Tree (o9 Digital Brain / Pigment style)."""

    id: str
    label: str
    parent_id: str | None = None
    unit: str = "млн ₽"
    base_value: float
    sign: Literal[1, -1] = 1
    is_leaf: bool = False
    formula_hint: str = ""


class DriverTreeResponse(BaseModel):
    """Consolidated financial-operational Value Driver Tree."""

    root_ebitda: float
    currency_unit: str = "млн ₽"
    nodes: list[DriverNode]


class CascadeMatrixResponse(BaseModel):
    """Side-by-side 3-scenario concurrent comparison (Kinaxis RapidResponse style)."""

    scenarios: list[IBPCascadeResponse]
    domain_titles: dict[str, str]


class AuditTrailEntry(BaseModel):
    """Cell/model governance audit log record (Who, When, Old -> New)."""

    id: int
    entity_type: str
    entity_id: str
    actor: str
    action: str
    field: str
    old_value: str
    new_value: str
    created_at: str


class CommentCreateRequest(BaseModel):
    """Create a collaboration comment / @mention on a cell, hypercube, or universal model."""

    entity_type: str = Field(..., min_length=1, max_length=32)
    entity_id: str = Field(..., min_length=1, max_length=64)
    cell_key: str = Field(default="", max_length=120)
    body: str = Field(..., min_length=1, max_length=1200)


class CommentEntry(BaseModel):
    """Persisted collaboration comment record."""

    id: int
    workspace_id: str
    entity_type: str
    entity_id: str
    cell_key: str
    author: str
    body: str
    created_at: str
