"""Cross-Domain Integrated Business Planning (IBP) Cascade & Scenario Comparator."""

from __future__ import annotations

import logging
import time

from pydantic import ValidationError

from app.domain.errors import DatasetValidationError
from app.storage.repository import OptiForgeRepository
from app.universal.copilot import DOMAIN_LABELS
from app.universal.models import (
    IBPCascadeRequest,
    IBPCascadeResponse,
    IBPCascadeStepResult,
    IBPLinkRule,
    ScenarioCompareResponse,
    ScenarioDeltaVar,
    UniversalModel,
    UniversalSolveResult,
)
from app.universal.solver import solve_universal_model
from app.universal.templates import list_universal_templates

logger = logging.getLogger(__name__)


def default_ibp_links() -> list[IBPLinkRule]:
    """Standard holding-wide causal chain: Sales & S&OP -> Logistics, Rail, HR -> FP&A."""
    return [
        IBPLinkRule(
            id="L_SALES_RAIL",
            name="Продажи S&OP -> Потребность в ж/д вывозе (вагоны)",
            source_domain="sales_sop",
            source_metric="sum_vars",
            target_domain="rail_fleet",
            target_constraint_id="PORT_SLA",
            multiplier=0.72,
            offset=0.0,
        ),
        IBPLinkRule(
            id="L_SALES_LOG",
            name="Продажи S&OP -> Закупка сырья на склад (тонны)",
            source_domain="sales_sop",
            source_metric="sum_vars",
            target_domain="logistics",
            target_constraint_id="DEMAND",
            multiplier=0.75,
            offset=0.0,
        ),
        IBPLinkRule(
            id="L_SALES_HR",
            name="Продажи S&OP -> Дневные смены персонала (смен)",
            source_domain="sales_sop",
            source_metric="sum_vars",
            target_domain="hr_wfm",
            target_constraint_id="DAY_PEAK",
            multiplier=0.28,
            offset=0.0,
        ),
        IBPLinkRule(
            id="L_SALES_FPA",
            name="Продажи S&OP -> Потолок выручки БДР/БДДС (млн ₽)",
            source_domain="sales_sop",
            source_metric="sum_vars",
            target_domain="fpa",
            target_constraint_id="CAP_SUPPLY",
            multiplier=0.95,
            offset=0.0,
        ),
    ]


def _links_kv_key(workspace_id: str | None) -> str:
    return (
        "ibp_links"
        if (not workspace_id or workspace_id == "default")
        else f"ibp_links_{workspace_id}"
    )


def get_persisted_ibp_links(
    repo: OptiForgeRepository, workspace_id: str | None = None
) -> list[IBPLinkRule]:
    """Return user-customized IBP causal links if saved, else defaults."""
    raw = repo.get_kv(_links_kv_key(workspace_id))
    if isinstance(raw, list) and raw:
        try:
            return [IBPLinkRule.model_validate(item) for item in raw]
        except (ValidationError, TypeError, ValueError) as exc:
            logger.warning("Failed to parse persisted IBP links; reverting to defaults: %s", exc)
    return default_ibp_links()


def save_persisted_ibp_links(
    repo: OptiForgeRepository, links: list[IBPLinkRule], workspace_id: str | None = None
) -> list[IBPLinkRule]:
    """Persist customized causal links across holding domains in SQLite."""
    repo.save_kv(_links_kv_key(workspace_id), [lnk.model_dump() for lnk in links])
    return links


def _resolve_domain_models(
    repo: OptiForgeRepository, workspace_id: str | None = None
) -> dict[str, UniversalModel]:
    """Prefer user's persisted model for each domain, falling back to base industry templates."""
    models: dict[str, UniversalModel] = {
        t.domain_category: t.model_copy(deep=True) for t in list_universal_templates()
    }
    for summary in repo.list_universal_models(workspace_id=workspace_id):
        # list_universal_models is sorted newest-first; keep first custom model per domain
        if summary.domain_category in models and summary.id:
            saved_m, _ = repo.get_universal_model(summary.id)
            models[summary.domain_category] = saved_m.model_copy(deep=True)
    return models


def _extract_source_metric(res: UniversalSolveResult, metric: str) -> float:
    if metric == "objective_value":
        return float(res.objective_value)
    if metric.startswith("var:"):
        vid = metric.split(":", 1)[1]
        for v in res.variables:
            if v.id == vid:
                return float(v.value)
        return 0.0
    return float(sum(v.value for v in res.variables))


def run_ibp_cascade(
    req: IBPCascadeRequest,
    repo: OptiForgeRepository,
    workspace_id: str | None = None,
) -> IBPCascadeResponse:
    """Execute end-to-end holding cascade: Sales -> Rail Fleet & Logistics & HR -> FP&A."""
    t0 = time.monotonic()
    models = _resolve_domain_models(repo, workspace_id=workspace_id)
    links = (
        req.links
        if req.links is not None
        else get_persisted_ibp_links(repo, workspace_id=workspace_id)
    )
    order = ["sales_sop", "rail_fleet", "logistics", "hr_wfm", "fpa"]

    # Scale Sales S&OP capacity & upper demand bounds by sales_demand_multiplier
    sales_m = models["sales_sop"]
    for v in sales_m.variables:
        v.upper_bound = round(v.upper_bound * req.sales_demand_multiplier, 2)
        if v.upper_bound < v.lower_bound:
            v.lower_bound = round(v.upper_bound * 0.5, 2)
    for con in sales_m.constraints:
        if con.id == "PLANT_CAP":
            con.rhs = round(con.rhs * req.sales_demand_multiplier, 2)
        elif con.id == "SLA_CORE":
            con.rhs = round(con.rhs * min(req.sales_demand_multiplier, 1.0), 2)

    results_by_domain: dict[str, UniversalSolveResult] = {}
    steps: list[IBPCascadeStepResult] = []

    for step_idx, dom in enumerate(order, start=1):
        m = models[dom]
        applied_msgs: list[str] = []

        if dom == "sales_sop" and abs(req.sales_demand_multiplier - 1.0) > 1e-6:
            applied_msgs.append(
                f"Рычаг спроса: x{req.sales_demand_multiplier:.2f} к квотам каналов и мощности отгрузки"
            )

        for lnk in links:
            if lnk.target_domain != dom:
                continue
            src_res = results_by_domain.get(lnk.source_domain)
            if src_res is None or src_res.status == "INFEASIBLE":
                continue
            src_val = _extract_source_metric(src_res, lnk.source_metric)
            new_rhs = round(src_val * lnk.multiplier + lnk.offset, 2)
            for con in m.constraints:
                if con.id == lnk.target_constraint_id:
                    old_rhs = con.rhs
                    con.rhs = new_rhs
                    applied_msgs.append(
                        f"{lnk.name}: {old_rhs:g} -> {new_rhs:g} (источник={src_val:.1f})"
                    )
                    break

        res = solve_universal_model(m)
        results_by_domain[dom] = res
        total_vol = round(sum(v.value for v in res.variables), 2)

        if res.status == "INFEASIBLE":
            driver = "НЕ СХОДИТСЯ БАЛАНС — перегрузка ограничений!"
        else:
            top_v = sorted(res.variables, key=lambda v: abs(v.contribution), reverse=True)[:2]
            driver = ", ".join(f"{v.id}={v.value:g}" for v in top_v)

        steps.append(
            IBPCascadeStepResult(
                step_order=step_idx,
                domain_category=dom,
                title=DOMAIN_LABELS.get(dom, dom),
                status=res.status,
                solver_engine=res.solver_engine,
                objective_value=res.objective_value,
                total_volume=total_vol,
                key_driver_summary=driver,
                applied_links=applied_msgs or ["Базовая конфигурация без внешних сдвигов"],
                bottleneck_note=res.bottleneck_insights[0] if res.bottleneck_insights else "—",
            )
        )

    is_ok = all(s.status in {"OPTIMAL", "FEASIBLE"} for s in steps)
    sales_obj = results_by_domain["sales_sop"].objective_value
    fpa_obj = results_by_domain["fpa"].objective_value
    rail_obj_m = results_by_domain["rail_fleet"].objective_value / 1000.0  # тыс.₽ -> млн ₽
    hr_cost_m = results_by_domain["hr_wfm"].objective_value / 1000.0
    log_cost_m = results_by_domain["logistics"].objective_value / 1_000_000.0

    # Consolidated EBITDA estimate (in mln RUB) across S&OP margin + FP&A + Fleet - HR - Logistics
    ebitda_est = round(
        (sales_obj + fpa_obj + rail_obj_m) - (hr_cost_m + log_cost_m),
        2,
    )

    broken = [s.title for s in steps if s.status == "INFEASIBLE"]
    if broken:
        verdict = (
            f"Каскад выявил разрыв цепочки на звеньях: {', '.join(broken)}. "
            f"При сценарии спроса x{req.sales_demand_multiplier:.2f} текущие лимиты складов/депо/капитала не выдерживают объём."
        )
    else:
        verdict = (
            f"Весь контур холдинга согласован (x{req.sales_demand_multiplier:.2f}): "
            f"оптимум по продажам ({sales_obj:.2f} млн ₽), ж/д парку, закупкам, сменам HR и БДДС ({fpa_obj:.2f} млн ₽)."
        )

    return IBPCascadeResponse(
        scenario_label=req.scenario_label,
        sales_demand_multiplier=req.sales_demand_multiplier,
        total_runtime_sec=round(time.monotonic() - t0, 4),
        is_all_feasible=is_ok,
        consolidated_ebitda_est=ebitda_est,
        steps=steps,
        links_used=links,
        executive_verdict=verdict,
    )


def compare_universal_scenarios(
    repo: OptiForgeRepository,
    model_id: str,
    scenario_a_id: str,
    scenario_b_id: str,
) -> ScenarioCompareResponse:
    """Compute exact variable-by-variable delta between two saved scenario runs."""
    model, _ = repo.get_universal_model(model_id)
    res_a = repo.get_universal_scenario_result(scenario_a_id)
    res_b = repo.get_universal_scenario_result(scenario_b_id)
    if (res_a.model_id and res_a.model_id != model_id) or (
        res_b.model_id and res_b.model_id != model_id
    ):
        raise DatasetValidationError("Сценарии относятся к разным моделям")

    map_a = {v.id: v for v in res_a.variables}
    map_b = {v.id: v for v in res_b.variables}
    deltas: list[ScenarioDeltaVar] = []
    for var in model.variables:
        va = map_a.get(var.id)
        vb = map_b.get(var.id)
        val_a = va.value if va else 0.0
        val_b = vb.value if vb else 0.0
        diff = round(val_b - val_a, 4)
        pct = round((diff / val_a) * 100.0, 2) if abs(val_a) > 1e-9 else None
        deltas.append(
            ScenarioDeltaVar(
                var_id=var.id,
                name=var.name,
                unit=var.unit,
                val_a=val_a,
                val_b=val_b,
                delta=diff,
                delta_pct=pct,
            )
        )

    return ScenarioCompareResponse(
        model_id=model_id,
        model_name=model.name,
        version_a=res_a.version_tag,
        version_b=res_b.version_tag,
        objective_a=res_a.objective_value,
        objective_b=res_b.objective_value,
        objective_delta=round(res_b.objective_value - res_a.objective_value, 2),
        variables_delta=deltas,
    )
