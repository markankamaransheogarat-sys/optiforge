"""Hybrid Autonomous + Optional External LLM Executive Copilot & Cockpit Aggregator."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime

import httpx
from pydantic import ValidationError

from app.domain.models import OptimizationResult
from app.integrations.connectors import validate_http_url
from app.storage.repository import OptiForgeRepository
from app.universal.models import (
    CopilotAnalyzeRequest,
    CopilotBuildRequest,
    CopilotMemoResponse,
    ExecutiveBottleneck,
    ExecutiveCockpitResponse,
    ExecutiveSignal,
    LLMConfig,
    UniversalModel,
    UniversalSolveResult,
)
from app.universal.templates import list_universal_templates

logger = logging.getLogger(__name__)

DOMAIN_LABELS: dict[str, str] = {
    "production": "Производство и Цепи (APS)",
    "fpa": "FP&A и Кэш (БДР / БДДС)",
    "rail_fleet": "Парк вагонов и ЖД-логистика",
    "hr_wfm": "Персонал и Смены (HR / WFM)",
    "sales_sop": "Продажи и S&OP",
    "banking": "Финансы и Казначейство",
    "logistics": "Закупки и Холодный склад",
    "general": "Бизнес-модель",
}


def _call_openai_compat(
    cfg: LLMConfig,
    system_prompt: str,
    user_prompt: str,
    *,
    allow_private: bool = False,
) -> str | None:
    """Call OpenAI-compatible or local Ollama /chat/completions endpoint cleanly."""
    if not cfg.enabled or not cfg.base_url.strip():
        return None
    url = cfg.base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url = f"{url}/chat/completions"
    safe_url = validate_http_url(url, allow_private=allow_private)

    payload = {
        "model": cfg.model_name or "gpt-4o-mini",
        "temperature": 0.15,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if cfg.api_key.strip():
        headers["Authorization"] = f"Bearer {cfg.api_key.strip()}"

    try:
        with httpx.Client(timeout=20.0, follow_redirects=False) as client:
            resp = client.post(safe_url, json=payload, headers=headers)
            if resp.status_code != 200:
                return None
            body = resp.json()
            choices = body.get("choices") or []
            if choices:
                return str(choices[0]["message"]["content"]).strip()
    except (httpx.HTTPError, TimeoutError, KeyError, ValueError):
        return None
    return None


def build_executive_cockpit(
    repo: OptiForgeRepository, workspace_id: str | None = None
) -> ExecutiveCockpitResponse:
    """Aggregate live status across APS factory runs and saved multi-domain models."""
    now_iso = datetime.now(UTC).isoformat()
    datasets = repo.list_datasets(workspace_id=workspace_id)
    saved_models = repo.list_universal_models(workspace_id=workspace_id)

    # Collect latest APS run across user datasets
    latest_aps: OptimizationResult | None = None
    aps_runs_count = 0
    for ds in datasets:
        runs = repo.list_runs(ds.id, limit=5)
        aps_runs_count += len(runs)
        if runs and latest_aps is None:
            latest_aps = repo.get_run(runs[0]["run_id"])

    signals: list[ExecutiveSignal] = []
    bottlenecks: list[ExecutiveBottleneck] = []
    brief: list[str] = []

    # 1. Production & Perishable Warehouse signal from live APS runs
    if latest_aps is not None:
        k = latest_aps.kpis
        prod_status = (
            "CRIT"
            if (
                k.material_shortage_units > 0
                or k.storage_overflow_units > 0
                or k.late_jobs_count > 3
            )
            else ("WARN" if (k.material_spoilage_units > 0 or k.late_jobs_count > 0) else "OK")
        )
        signals.append(
            ExecutiveSignal(
                domain="production",
                title=DOMAIN_LABELS["production"],
                status=prod_status,  # type: ignore[arg-type]
                primary_metric=f"{k.on_time_pct:.1f}% SLA • {k.total_cost:,.0f} ₽",
                subtext=(
                    f"Просрочек: {k.late_jobs_count}, просрочка сырья: "
                    f"{k.material_spoilage_units:.1f} ед., перегруз склада: {k.storage_overflow_units:.1f}"
                ),
                recommended_action=(
                    f"Экономия ALNS vs EDD: +{latest_aps.improvement_vs_edd_pct:.1f}% "
                    + (
                        "| Запустите HiGHS-закупки для закрытия дефицита."
                        if k.material_shortage_units > 0
                        else "| График устойчив."
                    )
                ),
            )
        )
        if k.material_spoilage_units > 0:
            bottlenecks.append(
                ExecutiveBottleneck(
                    source="APS / Склад FIFO",
                    constraint_name="Порча сырья (срок годности)",
                    utilization_pct=100.0,
                    shadow_price=round(k.spoilage_cost / max(k.material_spoilage_units, 1.0), 2),
                    action_hint=f"Снизить стартовый запас или сдвинуть вправо {k.material_spoilage_units:.0f} ед. сырья",
                )
            )
        if latest_aps.improvement_vs_edd_pct > 0:
            brief.append(
                f"Производство («{latest_aps.dataset_name}»): алгоритм снизил общие издержки на {latest_aps.improvement_vs_edd_pct:.1f}% относительно базового правила EDD."
            )
    else:
        signals.append(
            ExecutiveSignal(
                domain="production",
                title=DOMAIN_LABELS["production"],
                status="IDLE",
                primary_metric="Нет расчёта",
                subtext="Загрузите цех во вкладку «Модели и Данные» и нажмите «Упаковать план».",
                recommended_action="Запустить расчёт цеха (ALNS + HiGHS Закупки)",
            )
        )

    # 2. Domain signals from saved Universal Models
    by_domain: dict[str, list] = {}
    for sm in saved_models:
        by_domain.setdefault(sm.domain_category, []).append(sm)

    for dom in ("fpa", "rail_fleet", "hr_wfm", "sales_sop", "banking", "logistics"):
        items = by_domain.get(dom, [])
        title = DOMAIN_LABELS[dom]
        if not items:
            signals.append(
                ExecutiveSignal(
                    domain=dom,
                    title=title,
                    status="IDLE",
                    primary_metric="Не подключено",
                    subtext="Доступен готовый математический шаблон в Конструкторе бизнеса.",
                    recommended_action="Открыть шаблон и рассчитать оптимум (HiGHS)",
                )
            )
            continue

        top_m = items[0]
        if top_m.last_status == "INFEASIBLE":
            sig_stat = "CRIT"
            metric = "КОНФЛИКТ ПРАВИЛ"
        elif top_m.last_status in {"OPTIMAL", "FEASIBLE"}:
            sig_stat = "OK"
            metric = f"{top_m.last_objective:,.2f} ({top_m.last_engine})"
        else:
            sig_stat = "WARN"
            metric = "Черновик (не рассчитан)"

        signals.append(
            ExecutiveSignal(
                domain=dom,
                title=title,
                status=sig_stat,  # type: ignore[arg-type]
                primary_metric=metric,
                subtext=f"Модель: {top_m.name} [{top_m.version_tag}]",
                recommended_action=(
                    "Откройте модель для корректировки лимитов или сценарного стресс-теста"
                    if sig_stat != "OK"
                    else "Оптимум найден; проверьте узкие горлышки по Shadow Prices"
                ),
                model_id=top_m.id,
            )
        )

        # Extract binding shadow-price bottlenecks from the solved model
        _, last_res = repo.get_universal_model(top_m.id)
        if last_res and last_res.constraints:
            for c in last_res.constraints:
                if c.is_binding:
                    bottlenecks.append(
                        ExecutiveBottleneck(
                            source=f"{title} ({top_m.version_tag})",
                            constraint_name=c.name,
                            utilization_pct=c.utilization_pct,
                            shadow_price=c.shadow_price,
                            action_hint=(
                                f"Расширение лимита на +1 ед. даст эффект {c.shadow_price:+.2f}"
                                if c.shadow_price is not None and abs(c.shadow_price) > 1e-4
                                else "Активный предел при целочисленной оптимизации"
                            ),
                        )
                    )

    bottlenecks.sort(key=lambda b: abs(b.shadow_price or 0.0), reverse=True)

    has_crit = any(s.status == "CRIT" for s in signals)
    has_warn = any(s.status == "WARN" for s in signals)
    overall = "CRIT" if has_crit else ("WARN" if has_warn else "OK")

    if bottlenecks:
        top_b = bottlenecks[0]
        brief.append(
            f"Главное узкое горлышко бизнеса: «{top_b.constraint_name}» ({top_b.source}) — {top_b.action_hint}."
        )
    if not brief:
        brief.append(
            "Подключите отраслевые кейсы (FP&A, Вагоны, HR, Продажи, Банк) в «Конструкторе бизнеса» и сохраните их — здесь появятся сводные светофоры и рекомендации."
        )

    active_count = len([m for m in saved_models if m.last_status in {"OPTIMAL", "FEASIBLE"}])
    gain_label = (
        f"+{latest_aps.improvement_vs_edd_pct:.1f}% vs EDD | {active_count} решённых моделей"
        if latest_aps
        else f"{active_count} сохранённых и решённых бизнес-моделей"
    )

    return ExecutiveCockpitResponse(
        generated_at=now_iso,
        overall_health=overall,  # type: ignore[arg-type]
        active_models_count=len(saved_models),
        aps_runs_count=aps_runs_count,
        total_estimated_gain_label=gain_label,
        signals=signals,
        top_bottlenecks=bottlenecks[:8],
        saved_models=saved_models,
        ai_executive_brief=brief,
    )


def analyze_with_copilot(
    req: CopilotAnalyzeRequest,
    repo: OptiForgeRepository,
    *,
    allow_private_urls: bool = False,
) -> CopilotMemoResponse:
    """Produce a C-level diagnostic memo from math results via Hybrid AI + optional LLM."""
    res: UniversalSolveResult | None = req.solve_result
    if res is None and req.model_id:
        _, res = repo.get_universal_model(req.model_id)

    findings: list[str] = []
    actions: list[str] = []
    risks: list[str] = []

    if res is not None:
        if res.status == "INFEASIBLE":
            headline = f"КРИТИЧЕСКИЙ КОНФЛИКТ ОГРАНИЧЕНИЙ: «{res.model_name}»"
            risks.append(
                "Система уравнений несовместна: одновременное выполнение всех лимитов невозможно."
            )
            actions.append(
                "Снизьте минимальные требования (>=) либо увеличьте верхние границы капитала/ресурсов и пересчитайте."
            )
        else:
            sense_word = (
                "Чистый целевой эффект" if res.sense == "maximize" else "Минимальные затраты"
            )
            headline = (
                f"{res.model_name}: {sense_word} = {res.objective_value:,.2f} ({res.solver_engine})"
            )
            sorted_vars = sorted(res.variables, key=lambda v: abs(v.contribution), reverse=True)
            for v in sorted_vars[:3]:
                findings.append(
                    f"Рычаг «{v.name}» = {v.value:,.2f} {v.unit} (вклад {v.contribution:+,.2f}, граница: {v.bound_status})."
                )
            binding = [c for c in res.constraints if c.is_binding]
            if binding:
                binding_sorted = sorted(
                    binding, key=lambda c: abs(c.shadow_price or 0.0), reverse=True
                )
                for b in binding_sorted[:3]:
                    if b.shadow_price is not None and abs(b.shadow_price) > 1e-4:
                        actions.append(
                            f"Расширьте узкое горлышко «{b.name}»: каждая +1 ед. лимита принесёт {b.shadow_price:+,.4f} к цели."
                        )
                    else:
                        actions.append(
                            f"Ограничение «{b.name}» выбрано на 100% ({b.lhs:,.2f} / {b.rhs:,.2f}) — резерва нет."
                        )
            slack_cons = [
                c for c in res.constraints if not c.is_binding and c.utilization_pct < 55.0
            ]
            for sc in slack_cons[:2]:
                findings.append(
                    f"Избыточный резерв: «{sc.name}» загружено лишь на {sc.utilization_pct:.1f}% (можно перераспределить ресурс)."
                )
            at_upper = [
                v for v in res.variables if v.bound_status == "AT_UPPER" and v.obj_coeff > 0
            ]
            if at_upper:
                actions.append(
                    f"Потолок квоты сдерживает рост по «{at_upper[0].name}» ({at_upper[0].value:,.2f}) — проверьте возможность увеличения квоты."
                )

    if req.dataset_id:
        runs = repo.list_runs(req.dataset_id, limit=1)
        if runs:
            aps = repo.get_run(runs[0]["run_id"])
            k = aps.kpis
            findings.append(
                f"Цех ({aps.dataset_name}): SLA {k.on_time_pct:.1f}%, общие издержки {k.total_cost:,.0f} ₽ (+{aps.improvement_vs_edd_pct:.1f}% vs EDD)."
            )
            if k.material_spoilage_units > 0:
                risks.append(
                    f"Потери от порчи скоропортящегося сырья: {k.material_spoilage_units:.1f} ед. ({k.spoilage_cost:,.0f} ₽)."
                )
            if k.storage_overflow_units > 0:
                risks.append(
                    f"Переполнение складской ёмкости на {k.storage_overflow_units:.1f} ед. — требуется доп. склад или сдвиг поставок."
                )

    if not findings and not actions:
        headline = "Сводный аналитический разбор не выбран"
        findings.append(
            "Передайте решённую модель или производственный расчёт для формирования мемо."
        )

    # Optional external LLM enrichment if user enabled their key/Ollama
    if req.llm_config and req.llm_config.enabled:
        sys_p = (
            "Ты — главный финансовый и операционный директор (CFO/COO). "
            "Напиши чёткое, краткое резюме на русском языке на основе результатов математического солвера HiGHS. Без воды."
        )
        usr_p = (
            f"Заголовок: {headline}\n"
            f"Факты: {'; '.join(findings)}\n"
            f"Действия: {'; '.join(actions)}\n"
            f"Риски: {'; '.join(risks)}"
        )
        llm_txt = _call_openai_compat(
            req.llm_config, sys_p, usr_p, allow_private=allow_private_urls
        )
        if llm_txt:
            return CopilotMemoResponse(
                mode="external_llm",
                headline=headline,
                key_findings=findings,
                action_plan=actions or ["Утвердить оптимальный план к исполнению."],
                risk_alerts=risks or ["Критических рисков невыполнения не выявлено."],
                narrative=llm_txt,
            )

    narrative_parts = [f"Заключение: {headline}."]
    if actions:
        narrative_parts.append(f"Приоритетный шаг: {actions[0]}")
    if risks:
        narrative_parts.append(f"Внимание к рискам: {risks[0]}")
    return CopilotMemoResponse(
        mode="autonomous_hybrid",
        headline=headline,
        key_findings=findings,
        action_plan=actions or ["Утвердить найденный оптимум и зафиксировать сценарий в БД."],
        risk_alerts=risks or ["Критических нарушений и несовместности нет."],
        narrative=" ".join(narrative_parts),
    )


def build_model_from_prompt(
    req: CopilotBuildRequest,
    *,
    allow_private_urls: bool = False,
) -> tuple[UniversalModel, str]:
    """Build a runnable UniversalModel from Russian natural text (External LLM or Autonomous Parser)."""
    if req.llm_config and req.llm_config.enabled:
        sys_p = (
            "Ты математический моделировщик операций (HiGHS LP/MILP). Верни ТОЛЬКО валидный JSON объекта UniversalModel "
            "с полями: name, description, domain_category (fpa|rail_fleet|hr_wfm|sales_sop|banking|logistics|general), "
            "sense (maximize|minimize), variables ([{id, name, var_type: continuous|integer|binary, unit, lower_bound, upper_bound, obj_coeff, quad_coeff}]), "
            "constraints ([{id, name, operator: <=|>=|==, rhs, unit, coefficients: {var_id: float}}]). Без markdown-обёрток."
        )
        raw = _call_openai_compat(
            req.llm_config, sys_p, req.prompt, allow_private=allow_private_urls
        )
        if raw:
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            try:
                model = UniversalModel.model_validate_json(cleaned)
                return model, "external_llm"
            except (ValidationError, ValueError) as exc:
                # Safely fall back to autonomous semantic model builder
                logger.warning("External LLM JSON invalid; using autonomous compiler: %s", exc)

    # 1.5 Autonomous NLP-to-MILP Mathematical Formula Compiler (Zero API keys!)
    from app.universal.nl_compiler import compile_natural_language_model

    nl_model = compile_natural_language_model(req.prompt, req.domain_category)
    if nl_model is not None:
        return nl_model, "autonomous_nl_compiler"

    # 2. Autonomous Semantic + Numeric Template Extractor (fallback)
    text = req.prompt.lower()
    templates = {t.domain_category: t for t in list_universal_templates()}

    if any(w in text for w in ("вагон", "жд", "поезд", "рейс", "станц", "депо", "полувагон")):
        base = templates["rail_fleet"].model_copy(deep=True)
    elif any(
        w in text for w in ("бддс", "бдр", "кассов", "бюджет", "кэш", "овердрафт", "факторинг")
    ):
        base = templates["fpa"].model_copy(deep=True)
    elif any(w in text for w in ("смен", "персонал", "фот", "сотруд", "работник", "кадр", "штат")):
        base = templates["hr_wfm"].model_copy(deep=True)
    elif any(
        w in text
        for w in ("продаж", "маркетинг", "канал", "маркетплейс", "озон", "вайлдберриз", "s&op")
    ):
        base = templates["sales_sop"].model_copy(deep=True)
    elif any(w in text for w in ("банк", "кредит", "ипотек", "офз", "портфел", "rwa")):
        base = templates["banking"].model_copy(deep=True)
    elif any(w in text for w in ("склад", "холодиль", "постав", "фура", "закуп", "тонн")):
        base = templates["logistics"].model_copy(deep=True)
    elif req.domain_category in templates:
        base = templates[req.domain_category].model_copy(deep=True)
    else:
        base = templates["fpa"].model_copy(deep=True)

    # Extract explicit upper cap number and apply only to a positive '<=' constraint
    # after verifying the adjusted model remains mathematically feasible.
    m_cap = re.search(r"(?:бюджет|капитал|лимит|склад|мощност|парк)\D{0,15}(\d+(?:[.,]\d+)?)", text)
    if m_cap and base.constraints:
        from app.universal.solver import solve_universal_model

        val = float(m_cap.group(1).replace(",", "."))
        if val > 0:
            for idx, c in enumerate(base.constraints):
                if c.operator == "<=" and c.rhs > 0:
                    cand = base.model_copy(deep=True)
                    cand.constraints[idx].rhs = val
                    cand.constraints[
                        idx
                    ].name = f"{cand.constraints[idx].name.split('(')[0].strip()} (лимит {val:g})"
                    if solve_universal_model(cand).status in {"OPTIMAL", "FEASIBLE"}:
                        base = cand
                    break

    base.id = None
    base.version_tag = "ИИ-Черновик"
    base.description = f"Сгенерировано по запросу: «{req.prompt[:180]}»"
    return base, "autonomous_hybrid"
