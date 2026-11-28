"""Closed-Loop APS Shop-Floor to FP&A Financial Hypercube Bridge."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.domain.errors import DatasetValidationError
from app.domain.models import OptimizationResult, ProblemDataset
from app.storage.repository import OptiForgeRepository
from app.universal.hypercube import (
    CubeMeasureSpec,
    CubeRuleConstraint,
    HypercubeModel,
    HypercubeSolveResponse,
    compile_and_solve_hypercube_with_links,
)


class ApsToFpaSyncRequest(BaseModel):
    """Configuration for pushing APS production & procurement costs into an FP&A Hypercube."""

    run_id: str | None = None
    target_cube_id: str | None = None
    revenue_per_order: float = Field(default=125_000.0, gt=0.0)


class ApsToFpaSyncResponse(BaseModel):
    """Telemetry returned after synchronizing APS economics into FP&A cash/EBITDA cube."""

    dataset_id: str
    dataset_name: str
    run_id: str
    cube_id: str
    cube_name: str
    total_aps_cost_rub: float
    total_aps_revenue_rub: float
    net_aps_ebitda_rub: float
    cube_result: HypercubeSolveResponse
    synced_at: str


def sync_aps_schedule_to_fpa(
    dataset: ProblemDataset,
    run_result: OptimizationResult | None,
    repo: OptiForgeRepository,
    *,
    req: ApsToFpaSyncRequest | None = None,
    workspace_id: str = "default",
    actor: str = "planner@optiforge.local",
) -> ApsToFpaSyncResponse:
    """Aggregate APS run OPEX/CAPEX/Procurement & revenue into a live FP&A Hypercube."""
    cfg = req or ApsToFpaSyncRequest()
    if run_result is None or not run_result.operations:
        raise DatasetValidationError(
            "Нет рассчитанного графика APS для передачи в финансовый гиперкуб. Сначала запустите оптимизацию цеха."
        )

    k = run_result.kpis
    tot_cost = float(
        k.run_cost
        + k.overtime_cost
        + k.setup_cost
        + k.tardiness_cost
        + k.holding_cost
        + k.spoilage_cost
        + k.procurement_cost
    )
    tot_rev = round(len(run_result.operations) * cfg.revenue_per_order, 2)
    net_ebitda = round(tot_rev - tot_cost, 2)

    # Split schedule horizon evenly into M1, M2, M3 buckets based on operation midpoint
    horizon = max(float(k.makespan_min), 3.0)
    bucket_rev = [0.0, 0.0, 0.0]
    bucket_opex = [0.0, 0.0, 0.0]
    for op in run_result.operations:
        mid = (op.start_min + op.end_min) * 0.5
        b_idx = min(2, int((mid / horizon) * 3.0))
        bucket_rev[b_idx] += cfg.revenue_per_order
        bucket_opex[b_idx] += float(
            op.run_cost + op.overtime_cost + op.setup_cost + op.tardiness_cost
        )

    proc_and_stock = float(k.procurement_cost + k.holding_cost + k.spoilage_cost)
    bucket_opex[0] += proc_and_stock * 0.6
    bucket_opex[1] += proc_and_stock * 0.4

    periods = ["M1", "M2", "M3"]
    cube_id = cfg.target_cube_id or f"cube-aps-fpa-{workspace_id}"
    existing: HypercubeModel | None = None
    try:
        existing, _ = repo.get_hypercube(cube_id)
    except Exception:
        existing = None

    overrides: dict[str, float] = dict(existing.cell_overrides) if existing else {}
    target_slice = (
        existing.dimensions[0].members[0]
        if existing and existing.dimensions and existing.dimensions[0].members
        else "Цех"
    )
    for idx, per in enumerate(periods):
        overrides[f"VAL|APS_REV|{target_slice}|{per}"] = round(bucket_rev[idx], 2)
        overrides[f"VAL|APS_OPEX|{target_slice}|{per}"] = round(bucket_opex[idx], 2)

    from app.universal.hypercube import DimensionSpec

    cube = (
        existing.model_copy(
            update={
                "expected_version": existing.version_num,
                "cell_overrides": overrides,
            }
        )
        if existing is not None
        else HypercubeModel(
            id=cube_id,
            workspace_id=workspace_id,
            name=f"FP&A Поток из Цеха ({dataset.name})",
            description="Автоматическая трансляция графика Ганта, закупок и переработок APS в БДДС/EBITDA.",
            sense="maximize",
            periods=periods,
            dimensions=[DimensionSpec(id="CONTOUR", name="Контур", members=["Цех"])],
            measures=[
                CubeMeasureSpec(
                    id="APS_REV",
                    name="Выручка отгрузки цеха",
                    kind="parameter",
                    default_value=0.0,
                    unit="₽",
                ),
                CubeMeasureSpec(
                    id="APS_OPEX",
                    name="Себестоимость Ганта (OPEX+Закупки)",
                    kind="parameter",
                    default_value=0.0,
                    unit="₽",
                ),
                CubeMeasureSpec(
                    id="CREDIT_LINE",
                    name="Кредитная линия (покрытие кассы)",
                    kind="decision",
                    lower_bound=0.0,
                    upper_bound=5_000_000.0,
                    obj_coeff=-0.04,
                    unit="₽",
                ),
                CubeMeasureSpec(
                    id="CASH_BAL",
                    name="Денежный остаток БДДС",
                    kind="rolling_stock",
                    inflow_measure="APS_REV",
                    outflow_measure="APS_OPEX",
                    extra_terms={"CREDIT_LINE": 1.0},
                    initial_stock={"default": 150_000.0},
                    lower_bound=50_000.0,
                    upper_bound=50_000_000.0,
                    obj_coeff=0.01,
                    unit="₽",
                ),
                CubeMeasureSpec(
                    id="EBITDA",
                    name="Чистая EBITDA цеха",
                    kind="formula",
                    formula_expr="APS_REV - APS_OPEX",
                    unit="₽",
                ),
            ],
            constraints=[
                CubeRuleConstraint(
                    id="c_op_cash",
                    name="Минимальный страховой остаток кассы",
                    scope="per_slice_period",
                    operator=">=",
                    rhs=50_000.0,
                    coefficients={"CASH_BAL": 1.0},
                )
            ],
            cell_overrides=overrides,
        )
    )

    h_res = compile_and_solve_hypercube_with_links(cube, repo)
    saved = repo.save_hypercube(cube, last_result=h_res, actor=actor)
    if saved.id:
        h_res = h_res.model_copy(update={"cube_id": saved.id})

    return ApsToFpaSyncResponse(
        dataset_id=dataset.id or "",
        dataset_name=dataset.name,
        run_id=run_result.run_id,
        cube_id=saved.id or cube_id,
        cube_name=saved.name,
        total_aps_cost_rub=round(tot_cost, 2),
        total_aps_revenue_rub=tot_rev,
        net_aps_ebitda_rub=net_ebitda,
        cube_result=h_res,
        synced_at=datetime.now(UTC).isoformat(),
    )
