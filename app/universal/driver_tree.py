"""Value Driver Tree (o9/Pigment), Top-Down Breakback (Optimacros/Anaplan) & 3-Scenario Matrix (Kinaxis)."""

from __future__ import annotations

from app.storage.repository import OptiForgeRepository
from app.universal.cascade import run_ibp_cascade
from app.universal.copilot import DOMAIN_LABELS
from app.universal.models import (
    BreakbackAllocation,
    BreakbackRequest,
    BreakbackResponse,
    CascadeMatrixResponse,
    DriverNode,
    DriverTreeResponse,
    IBPCascadeRequest,
    UniversalSolveResult,
)
from app.universal.solver import solve_universal_model
from app.universal.templates import list_universal_templates


def build_holding_driver_tree(
    repo: OptiForgeRepository, workspace_id: str | None = None
) -> DriverTreeResponse:
    """Build real-time consolidated operational-financial Value Driver Tree."""
    templates = {t.domain_category: t for t in list_universal_templates()}
    saved = repo.list_universal_models(workspace_id=workspace_id)
    domain_results: dict[str, UniversalSolveResult] = {}

    # Prefer user's latest saved result for each domain
    for sm in saved:
        if sm.domain_category not in domain_results and sm.id:
            m, res = repo.get_universal_model(sm.id)
            domain_results[sm.domain_category] = (
                res if res is not None else solve_universal_model(m)
            )

    for dom in ("sales_sop", "rail_fleet", "logistics", "hr_wfm", "fpa"):
        if dom not in domain_results and dom in templates:
            domain_results[dom] = solve_universal_model(templates[dom])

    # Unit normalization -> all converted into mln RUB for apples-to-apples consolidation
    sales_val = domain_results["sales_sop"].objective_value
    fpa_val = domain_results["fpa"].objective_value
    rail_val = domain_results["rail_fleet"].objective_value / 1000.0
    hr_cost = domain_results["hr_wfm"].objective_value / 1000.0
    log_cost = domain_results["logistics"].objective_value / 1_000_000.0

    # Check latest APS production cost impact if dataset exists
    aps_cost = 0.0
    aps_tard = 0.0
    aps_spoil = 0.0
    for ds in repo.list_datasets(workspace_id=workspace_id):
        runs = repo.list_runs(ds.id, limit=1)
        if runs:
            aps = repo.get_run(runs[0]["run_id"])
            aps_cost = round(aps.kpis.total_cost / 1_000_000.0, 3)
            aps_tard = round(aps.kpis.tardiness_cost / 1_000_000.0, 3)
            aps_spoil = round((aps.kpis.spoilage_cost + aps.kpis.holding_cost) / 1_000_000.0, 3)
            break

    ebitda = round((sales_val + fpa_val + rail_val) - (hr_cost + log_cost + aps_cost), 2)

    nodes: list[DriverNode] = [
        DriverNode(
            id="ROOT_EBITDA",
            label="Консолидированный результат (EBITDA контура)",
            parent_id=None,
            unit="млн ₽",
            base_value=ebitda,
            sign=1,
            is_leaf=False,
            formula_hint="Продажи + FP&A + ЖД Маржа − ФОТ − Логистика − Издержки Цеха",
        ),
        DriverNode(
            id="GRP_SALES",
            label="Коммерческая маржа (Продажи S&OP)",
            parent_id="ROOT_EBITDA",
            unit="млн ₽",
            base_value=round(sales_val, 2),
            sign=1,
            formula_hint="Сумма маржи 4 каналов сбыта",
        ),
        DriverNode(
            id="GRP_FPA",
            label="Финансовый результат БДДС (FP&A)",
            parent_id="ROOT_EBITDA",
            unit="млн ₽",
            base_value=round(fpa_val, 2),
            sign=1,
            formula_hint="Чистый итог Бюджета минус цена фондирования",
        ),
        DriverNode(
            id="GRP_RAIL",
            label="Маржинальность парка вагонов (ЖД)",
            parent_id="ROOT_EBITDA",
            unit="млн ₽",
            base_value=round(rail_val, 2),
            sign=1,
            formula_hint="Доход гружёных рейсов − порожняк − аренда",
        ),
        DriverNode(
            id="GRP_HR",
            label="Фонд оплаты труда смен (HR/WFM)",
            parent_id="ROOT_EBITDA",
            unit="млн ₽",
            base_value=round(hr_cost, 2),
            sign=-1,
            is_leaf=True,
            formula_hint="Дневные + ночные смены + сверхурочные",
        ),
        DriverNode(
            id="GRP_LOG",
            label="Закупка сырья и рейсы фур (Логистика)",
            parent_id="ROOT_EBITDA",
            unit="млн ₽",
            base_value=round(log_cost, 2),
            sign=-1,
            is_leaf=True,
            formula_hint="HiGHS MILP график закупок + доставка",
        ),
    ]

    # Add leaf drivers from S&OP channels and Rail fleet
    for vr in domain_results["sales_sop"].variables:
        nodes.append(
            DriverNode(
                id=f"LEAF_S_{vr.id}",
                label=vr.name,
                parent_id="GRP_SALES",
                unit="млн ₽",
                base_value=round(vr.contribution, 2),
                sign=1,
                is_leaf=True,
                formula_hint=f"Объём {vr.value:g} {vr.unit}",
            )
        )

    for vr in domain_results["rail_fleet"].variables[:4]:
        c_mln = round(abs(vr.contribution) / 1000.0, 2)
        nodes.append(
            DriverNode(
                id=f"LEAF_R_{vr.id}",
                label=vr.name,
                parent_id="GRP_RAIL",
                unit="млн ₽",
                base_value=c_mln,
                sign=1 if vr.contribution >= 0 else -1,
                is_leaf=True,
                formula_hint=f"{vr.value:g} {vr.unit}",
            )
        )

    if aps_cost > 0:
        nodes.append(
            DriverNode(
                id="GRP_APS",
                label="Операционные потери цеха и склада (APS)",
                parent_id="ROOT_EBITDA",
                unit="млн ₽",
                base_value=aps_cost,
                sign=-1,
                formula_hint="Штрафы срыва + переналадки + хранение + порча",
            )
        )
        nodes.append(
            DriverNode(
                id="LEAF_APS_TARD",
                label="Штрафы за срыв сроков заказов",
                parent_id="GRP_APS",
                unit="млн ₽",
                base_value=aps_tard,
                sign=1,
                is_leaf=True,
            )
        )
        nodes.append(
            DriverNode(
                id="LEAF_APS_WARE",
                label="Хранение и порча скоропорта (FIFO)",
                parent_id="GRP_APS",
                unit="млн ₽",
                base_value=aps_spoil,
                sign=1,
                is_leaf=True,
            )
        )

    return DriverTreeResponse(root_ebitda=ebitda, nodes=nodes)


def apply_top_down_breakback(req: BreakbackRequest) -> BreakbackResponse:
    """Disaggregate top-level target total down to leaf variables respecting [lb, ub]."""
    vars_list = req.model.variables
    n = len(vars_list)
    if n == 0:
        return BreakbackResponse(
            requested_total=req.target_total,
            achieved_total=0.0,
            residual=req.target_total,
            allocations=[],
        )

    old_vals: list[float] = []
    lbs: list[float] = []
    ubs: list[float] = []
    for v in vars_list:
        cur = req.current_values.get(v.id)
        if cur is None:
            cur = max(
                v.lower_bound,
                min(
                    v.upper_bound, (v.lower_bound + min(v.upper_bound, v.lower_bound + 100.0)) * 0.5
                ),
            )
        old_vals.append(float(cur))
        lbs.append(float(v.lower_bound))
        ubs.append(float(v.upper_bound))

    # Iterative water-filling disaggregation respecting bounds
    weights = [1.0] * n if req.mode == "equal" else [max(abs(val), 1e-6) for val in old_vals]
    if sum(weights) <= 1e-9:
        weights = [1.0] * n

    vals = list(old_vals)
    remaining = req.target_total
    free = set(range(n))

    for _ in range(n + 2):
        if not free:
            break
        w_sum = sum(weights[i] for i in free)
        if w_sum <= 1e-12:
            share_each = remaining / len(free)
            for i in free:
                vals[i] = share_each
        else:
            for i in free:
                vals[i] = remaining * (weights[i] / w_sum)

        newly_clamped: set[int] = set()
        for i in free:
            if vals[i] <= lbs[i] + 1e-9:
                vals[i] = lbs[i]
                newly_clamped.add(i)
            elif vals[i] >= ubs[i] - 1e-9:
                vals[i] = ubs[i]
                newly_clamped.add(i)

        if not newly_clamped:
            break
        remaining -= sum(vals[i] for i in newly_clamped)
        free -= newly_clamped

    allocs: list[BreakbackAllocation] = []
    achieved = 0.0
    for i, v in enumerate(vars_list):
        nv = float(round(vals[i])) if v.var_type != "continuous" else round(vals[i], 4)
        nv = max(lbs[i], min(ubs[i], nv))
        achieved += nv
        clamped = abs(nv - lbs[i]) <= 1e-5 or abs(nv - ubs[i]) <= 1e-5
        allocs.append(
            BreakbackAllocation(
                id=v.id,
                name=v.name,
                unit=v.unit,
                old_value=round(old_vals[i], 4),
                new_value=nv,
                delta=round(nv - old_vals[i], 4),
                clamped_by_bound=clamped,
            )
        )

    return BreakbackResponse(
        requested_total=round(req.target_total, 4),
        achieved_total=round(achieved, 4),
        residual=round(req.target_total - achieved, 4),
        allocations=allocs,
    )


def run_cascade_compare_matrix(
    repo: OptiForgeRepository, workspace_id: str | None = None
) -> CascadeMatrixResponse:
    """Simultaneously evaluate Stress (0.75x), Baseline (1.0x) and Upside (1.25x) cascades."""
    specs = [
        ("Кризис (-25%)", 0.75),
        ("Базовый план (1.0x)", 1.00),
        ("Рост спроса (+25%)", 1.25),
    ]
    scenarios = [
        run_ibp_cascade(
            IBPCascadeRequest(scenario_label=lbl, sales_demand_multiplier=mult),
            repo,
            workspace_id=workspace_id,
        )
        for lbl, mult in specs
    ]
    return CascadeMatrixResponse(
        scenarios=scenarios,
        domain_titles=DOMAIN_LABELS,
    )
