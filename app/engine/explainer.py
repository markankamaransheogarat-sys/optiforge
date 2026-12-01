"""Deterministic Quantitative Schedule Explainer & What-If Stress Simulator."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.errors import DatasetValidationError
from app.domain.models import (
    BlackoutWindow,
    OptimizationResult,
    ProblemDataset,
    SolverMethod,
)
from app.engine.alns import run_optimization
from app.engine.compiled import compile_problem
from app.engine.evaluator import evaluate_solution


class CostDriverItem(BaseModel):
    """Single cost component breakdown in rubles and share of total cost."""

    code: str
    label_ru: str
    amount_rub: float
    share_pct: float


class BottleneckInsight(BaseModel):
    """Utilization, setup burden, and marginal value estimate for one production line."""

    machine_id: str
    machine_name: str
    utilization_pct: float
    setup_share_pct: float
    busy_hours: float
    setup_hours: float
    tardiness_hours: float
    late_jobs: int
    total_machine_cost_rub: float
    status: str  # CRITICAL | ELEVATED | BALANCED
    marginal_setup_saving_rub_per_hr: float


class SetupTransitionInsight(BaseModel):
    """Expensive changeover transition detected in the active schedule."""

    machine_id: str
    job_id: str
    from_family: str
    to_family: str
    setup_min: float
    setup_cost_rub: float


class LateOrderCause(BaseModel):
    """Root-cause attribution for a tardy order."""

    job_id: str
    family: str
    machine_id: str
    tardiness_min: float
    tardiness_cost_rub: float
    primary_cause_ru: str


class ExplainReport(BaseModel):
    """Quantitative, human-readable audit of why the solver chose the schedule."""

    dataset_id: str
    dataset_name: str
    run_id: str
    total_cost_rub: float
    on_time_pct: float
    makespan_hours: float
    cost_drivers: list[CostDriverItem]
    bottlenecks: list[BottleneckInsight]
    top_setups: list[SetupTransitionInsight]
    late_orders: list[LateOrderCause]
    executive_summary_ru: str
    actionable_recommendations: list[str]


class WhatIfRequest(BaseModel):
    """Perturbation parameters for fast APS + EBITDA stress simulation."""

    run_id: str | None = None
    scenario_name: str = Field(default="Стресс-сценарий", max_length=120)
    material_cost_pct: float = Field(default=0.0, ge=-80.0, le=300.0)
    machine_down_id: str | None = None  # Use "__BOTTLENECK__" to target the busiest line
    down_start_min: float = Field(default=60.0, ge=0.0)
    down_duration_hours: float = Field(default=0.0, ge=0.0, le=72.0)
    rush_orders_pct: float = Field(default=0.0, ge=-50.0, le=200.0)
    setup_change_pct: float = Field(default=0.0, ge=-80.0, le=200.0)
    revenue_per_order: float = Field(default=125_000.0, gt=0.0)
    time_limit_sec: float = Field(default=1.0, ge=0.2, le=5.0)


class WhatIfMetricDelta(BaseModel):
    """Side-by-side comparison of one KPI between baseline and stressed schedule."""

    metric: str
    label_ru: str
    baseline: float
    stressed: float
    delta: float
    delta_pct: float
    unit: str


class WhatIfResponse(BaseModel):
    """Complete Base vs Stress comparison across shop-floor KPIs and EBITDA."""

    dataset_id: str
    dataset_name: str
    scenario_name: str
    applied_shocks: list[str]
    target_machine_id: str | None = None
    metrics: list[WhatIfMetricDelta]
    baseline_ebitda_rub: float
    stressed_ebitda_rub: float
    delta_ebitda_rub: float
    impact_summary_ru: str


def _safe_pct(part: float, whole: float) -> float:
    return round((part / whole) * 100.0, 2) if whole > 1e-9 else 0.0


def explain_schedule(
    dataset: ProblemDataset,
    run_result: OptimizationResult | None,
) -> ExplainReport:
    """Decompose schedule costs, bottlenecks, setups, and tardiness causes deterministically."""
    if run_result is None or not run_result.operations:
        raise DatasetValidationError(
            "Нет рассчитанного расписания для анализа. Сначала запустите оптимизацию цеха."
        )

    k = run_result.kpis
    driver_specs = [
        ("run_cost", "Производственное время станков", float(k.run_cost)),
        ("setup_cost", "Переналадки и мойки линий", float(k.setup_cost)),
        ("tardiness_cost", "Штрафы за срыв сроков (SLA)", float(k.tardiness_cost)),
        ("overtime_cost", "Сверхурочная работа", float(k.overtime_cost)),
        ("holding_cost", "Хранение сырья на складе", float(k.holding_cost)),
        ("spoilage_cost", "Порча скоропортящегося сырья", float(k.spoilage_cost)),
        ("procurement_cost", "Закупки сырья у поставщиков", float(k.procurement_cost)),
        ("stockout_penalty", "Штраф за дефицит сырья", float(k.stockout_penalty)),
        ("makespan_cost", "Длина производственного цикла", float(k.makespan_cost)),
    ]
    total_all = sum(val for _, _, val in driver_specs)
    cost_drivers = [
        CostDriverItem(
            code=code,
            label_ru=label,
            amount_rub=round(val, 2),
            share_pct=_safe_pct(val, total_all),
        )
        for code, label, val in sorted(driver_specs, key=lambda x: x[2], reverse=True)
        if val > 0.0
    ]

    mach_map = {m.id: m for m in dataset.machines}
    ops_by_mach: dict[str, list] = {m.id: [] for m in dataset.machines}
    for op in run_result.operations:
        ops_by_mach.setdefault(op.machine_id, []).append(op)

    bottlenecks: list[BottleneckInsight] = []
    for ms in run_result.machine_summaries:
        m_spec = mach_map.get(ms.machine_id)
        hourly_rate = float(m_spec.hourly_cost) if m_spec else 0.0
        m_ops = ops_by_mach.get(ms.machine_id, [])
        late_jobs_cnt = sum(1 for o in m_ops if o.tardiness_min > 0.5)
        tardiness_min_sum = sum(o.tardiness_min for o in m_ops)
        setup_share = _safe_pct(ms.setup_min, ms.busy_min)
        if ms.utilization_pct >= 88.0 or late_jobs_cnt >= 2:
            status = "CRITICAL"
        elif ms.utilization_pct >= 72.0 or setup_share >= 20.0 or late_jobs_cnt == 1:
            status = "ELEVATED"
        else:
            status = "BALANCED"

        # Marginal value of 1 hour saved on changeover/downtime on this line:
        # includes line hourly cost + average tardiness pressure if line has late jobs
        avg_late_penalty_hr = 0.0
        if late_jobs_cnt > 0 and m_ops:
            late_cost = sum(o.tardiness_cost for o in m_ops)
            late_hrs = max(tardiness_min_sum / 60.0, 0.5)
            avg_late_penalty_hr = min(late_cost / late_hrs, 25_000.0)
        marginal_val = round(hourly_rate + avg_late_penalty_hr, 2)
        mach_total_cost = round(
            ms.run_cost + ms.setup_cost + ms.overtime_cost + ms.tardiness_cost, 2
        )

        bottlenecks.append(
            BottleneckInsight(
                machine_id=ms.machine_id,
                machine_name=ms.machine_name,
                utilization_pct=round(ms.utilization_pct, 2),
                setup_share_pct=setup_share,
                busy_hours=round(ms.busy_min / 60.0, 2),
                setup_hours=round(ms.setup_min / 60.0, 2),
                tardiness_hours=round(tardiness_min_sum / 60.0, 2),
                late_jobs=late_jobs_cnt,
                total_machine_cost_rub=mach_total_cost,
                status=status,
                marginal_setup_saving_rub_per_hr=marginal_val,
            )
        )
    bottlenecks.sort(key=lambda b: (b.utilization_pct, b.late_jobs), reverse=True)

    # Top expensive setup transitions
    top_setups: list[SetupTransitionInsight] = []
    for m_id, m_ops in ops_by_mach.items():
        ordered = sorted(m_ops, key=lambda o: o.start_min)
        m_spec = mach_map.get(m_id)
        prev_fam = m_spec.initial_family if m_spec else "INIT"
        for op in ordered:
            if op.setup_min > 0.0 or op.setup_cost > 0.0:
                top_setups.append(
                    SetupTransitionInsight(
                        machine_id=m_id,
                        job_id=op.job_id,
                        from_family=prev_fam,
                        to_family=op.family,
                        setup_min=round(op.setup_min, 1),
                        setup_cost_rub=round(op.setup_cost, 2),
                    )
                )
            prev_fam = op.family
    top_setups.sort(key=lambda s: (s.setup_cost_rub, s.setup_min), reverse=True)
    top_setups = top_setups[:5]

    # Tardy jobs root cause attribution
    late_ops = [o for o in run_result.operations if o.tardiness_min > 0.5]
    late_ops.sort(key=lambda o: o.tardiness_cost, reverse=True)
    bn_map = {b.machine_id: b for b in bottlenecks}
    late_orders: list[LateOrderCause] = []
    for op in late_ops[:5]:
        bn = bn_map.get(op.machine_id)
        if k.material_shortage_units > 0.0:
            cause = "Дефицит сырья / ожидание поставки по BOM"
        elif op.setup_min >= 45.0:
            cause = f"Длительная переналадка ({op.setup_min:.0f} мин) перед запуском партии"
        elif bn and bn.utilization_pct >= 85.0:
            cause = f"Очередь на перегруженной линии {op.machine_id} (загрузка {bn.utilization_pct:.0f}%)"
        else:
            cause = "Жёсткий дедлайн относительно длительности операции и окна ППР"
        late_orders.append(
            LateOrderCause(
                job_id=op.job_id,
                family=op.family,
                machine_id=op.machine_id,
                tardiness_min=round(op.tardiness_min, 1),
                tardiness_cost_rub=round(op.tardiness_cost, 2),
                primary_cause_ru=cause,
            )
        )

    # Executive summary & actionable recommendations
    top_driver = cost_drivers[0] if cost_drivers else None
    top_bn = bottlenecks[0] if bottlenecks else None
    summary_parts = [
        f"Общие издержки плана: {k.total_cost:,.0f} ₽, выполнение в срок (OTIF): {k.on_time_pct:.1f}%, цикл: {k.makespan_min / 60.0:.1f} ч."
    ]
    if top_driver:
        summary_parts.append(
            f"Главный драйвер затрат — {top_driver.label_ru.lower()} ({top_driver.amount_rub:,.0f} ₽, {top_driver.share_pct:.1f}%)."
        )
    if top_bn:
        summary_parts.append(
            f"Наиболее напряжённая линия — {top_bn.machine_name} ({top_bn.machine_id}): загрузка {top_bn.utilization_pct:.1f}%, переналадки {top_bn.setup_hours:.1f} ч."
        )

    recs: list[str] = []
    if top_bn and top_bn.utilization_pct >= 85.0:
        recs.append(
            f"Разгрузить узкое место {top_bn.machine_id} (загрузка {top_bn.utilization_pct:.0f}%): каждый сэкономленный час на этой линии снижает издержки примерно на {top_bn.marginal_setup_saving_rub_per_hr:,.0f} ₽/ч."
        )
    if top_setups:
        s0 = top_setups[0]
        recs.append(
            f"Укрупнить партии на {s0.machine_id}: переход {s0.from_family} → {s0.to_family} (заказ {s0.job_id}) отнимает {s0.setup_min:.0f} мин и {s0.setup_cost_rub:,.0f} ₽."
        )
    if k.spoilage_cost > 0.0:
        recs.append(
            f"Зафиксирована порча скоропорта на {k.spoilage_cost:,.0f} ₽ — пересмотреть график поставок или снизить страховой запас."
        )
    if k.overtime_cost > 0.0:
        recs.append(
            f"Сверхурочные составляют {k.overtime_cost:,.0f} ₽ — проверьте перенос части заказов на менее загруженные смены."
        )
    if not recs:
        recs.append(
            "План сбалансирован: критических узких мест, просрочек и списаний сырья не выявлено."
        )

    return ExplainReport(
        dataset_id=dataset.id,
        dataset_name=dataset.name,
        run_id=run_result.run_id,
        total_cost_rub=round(float(k.total_cost), 2),
        on_time_pct=round(float(k.on_time_pct), 2),
        makespan_hours=round(float(k.makespan_min) / 60.0, 2),
        cost_drivers=cost_drivers,
        bottlenecks=bottlenecks,
        top_setups=top_setups,
        late_orders=late_orders,
        executive_summary_ru=" ".join(summary_parts),
        actionable_recommendations=recs,
    )


def _compute_ebitda_from_kpis(
    num_orders: int,
    revenue_per_order: float,
    total_cost: float,
    procurement_cost: float,
) -> float:
    rev = num_orders * revenue_per_order
    return round(rev - (total_cost + procurement_cost), 2)


def run_what_if_stress_test(
    dataset: ProblemDataset,
    base_run: OptimizationResult | None,
    req: WhatIfRequest,
) -> WhatIfResponse:
    """Apply operational/financial shocks to a dataset copy and re-solve to measure exact deltas."""
    if base_run is None or not base_run.operations:
        raise DatasetValidationError(
            "Нет базового расписания для стресс-теста. Сначала запустите оптимизацию цеха."
        )

    stressed_ds = dataset.model_copy(deep=True)
    shocks: list[str] = []

    # 1. Material cost shock
    if abs(req.material_cost_pct) > 1e-6:
        factor = 1.0 + req.material_cost_pct / 100.0
        for mat in stressed_ds.materials:
            mat.holding_cost_per_unit_hr = round(max(0.0, mat.holding_cost_per_unit_hr * factor), 4)
            mat.spoilage_cost_per_unit = round(max(0.0, mat.spoilage_cost_per_unit * factor), 4)
        for sup in stressed_ds.suppliers:
            sup.unit_price = round(max(0.0, sup.unit_price * factor), 4)
        shocks.append(f"Цены сырья: {req.material_cost_pct:+.0f}%")

    # 2. Machine outage / breakdown shock
    target_mach_id: str | None = None
    if req.down_duration_hours > 0.0 and stressed_ds.machines:
        if req.machine_down_id == "__BOTTLENECK__" or not req.machine_down_id:
            if base_run.machine_summaries:
                busiest = max(base_run.machine_summaries, key=lambda m: m.utilization_pct)
                target_mach_id = busiest.machine_id
            else:
                target_mach_id = stressed_ds.machines[0].id
        else:
            target_mach_id = req.machine_down_id

        for mach in stressed_ds.machines:
            if mach.id == target_mach_id:
                mach.blackout_windows.append(
                    BlackoutWindow(
                        start_min=req.down_start_min,
                        end_min=req.down_start_min + req.down_duration_hours * 60.0,
                        reason=f"What-If простой ({req.down_duration_hours:.1f}ч)",
                    )
                )
                shocks.append(f"Простой линии {target_mach_id}: {req.down_duration_hours:.1f} ч")
                break

    # 3. Rush demand / tighter deadlines shock
    if abs(req.rush_orders_pct) > 1e-6:
        qty_factor = 1.0 + req.rush_orders_pct / 100.0
        for job in stressed_ds.jobs:
            job.quantity = max(1.0, round(job.quantity * qty_factor, 2))
            if req.rush_orders_pct > 0:
                slack = max(0.0, job.due_min - job.release_min)
                job.due_min = round(
                    job.release_min + slack * max(0.65, 1.0 - req.rush_orders_pct / 300.0), 1
                )
        shocks.append(f"Срочность/объём заказов: {req.rush_orders_pct:+.0f}%")

    # 4. Setup time/cost change shock
    if abs(req.setup_change_pct) > 1e-6:
        s_factor = max(0.2, 1.0 + req.setup_change_pct / 100.0)
        for rule in stressed_ds.setup_rules:
            rule.setup_min = round(rule.setup_min * s_factor, 2)
            rule.setup_cost = round(rule.setup_cost * s_factor, 2)
        shocks.append(f"Переналадки: {req.setup_change_pct:+.0f}%")

    if not shocks:
        shocks.append("Контрольный прогон без возмущений")

    compiled = compile_problem(stressed_ds)
    alns_out = run_optimization(
        compiled,
        method=SolverMethod.NEURO_ALNS,
        time_limit_sec=req.time_limit_sec,
        workers=1,
        seed=42,
    )
    ev = evaluate_solution(compiled, alns_out.best_sequences)

    bk = base_run.kpis
    base_cost = float(bk.total_cost)
    stress_cost = float(ev.total_cost)

    num_jobs = max(len(stressed_ds.jobs), 1)
    stress_on_time = round(((num_jobs - ev.late_jobs_count) / num_jobs) * 100.0, 2)
    base_on_time = float(bk.on_time_pct)

    base_mk_hr = round(float(bk.makespan_min) / 60.0, 2)
    stress_mk_hr = round(float(ev.makespan_min) / 60.0, 2)

    base_ebitda = _compute_ebitda_from_kpis(
        len(base_run.operations), req.revenue_per_order, base_cost, float(bk.procurement_cost)
    )
    stress_ebitda = _compute_ebitda_from_kpis(
        len(stressed_ds.jobs), req.revenue_per_order, stress_cost, float(bk.procurement_cost)
    )
    delta_ebitda = round(stress_ebitda - base_ebitda, 2)

    metrics = [
        WhatIfMetricDelta(
            metric="total_cost",
            label_ru="Операционные издержки",
            baseline=round(base_cost, 2),
            stressed=round(stress_cost, 2),
            delta=round(stress_cost - base_cost, 2),
            delta_pct=_safe_pct(stress_cost - base_cost, base_cost),
            unit="₽",
        ),
        WhatIfMetricDelta(
            metric="on_time_pct",
            label_ru="Выполнение в срок (OTIF)",
            baseline=round(base_on_time, 2),
            stressed=stress_on_time,
            delta=round(stress_on_time - base_on_time, 2),
            delta_pct=_safe_pct(stress_on_time - base_on_time, base_on_time),
            unit="%",
        ),
        WhatIfMetricDelta(
            metric="makespan_hours",
            label_ru="Длительность цикла",
            baseline=base_mk_hr,
            stressed=stress_mk_hr,
            delta=round(stress_mk_hr - base_mk_hr, 2),
            delta_pct=_safe_pct(stress_mk_hr - base_mk_hr, base_mk_hr),
            unit="ч",
        ),
        WhatIfMetricDelta(
            metric="setup_cost",
            label_ru="Затраты на переналадки",
            baseline=round(float(bk.setup_cost), 2),
            stressed=round(float(ev.setup_cost), 2),
            delta=round(float(ev.setup_cost) - float(bk.setup_cost), 2),
            delta_pct=_safe_pct(float(ev.setup_cost) - float(bk.setup_cost), float(bk.setup_cost)),
            unit="₽",
        ),
        WhatIfMetricDelta(
            metric="ebitda",
            label_ru="Оценка EBITDA цеха",
            baseline=base_ebitda,
            stressed=stress_ebitda,
            delta=delta_ebitda,
            delta_pct=_safe_pct(delta_ebitda, abs(base_ebitda)),
            unit="₽",
        ),
    ]

    direction = "снизится на" if delta_ebitda < 0 else "вырастет на"
    impact_summary = (
        f"Сценарий «{req.scenario_name}» ({', '.join(shocks)}): "
        f"издержки изменились на {stress_cost - base_cost:+,.0f} ₽, "
        f"OTIF {base_on_time:.1f}% → {stress_on_time:.1f}%, "
        f"EBITDA {direction} {abs(delta_ebitda):,.0f} ₽."
    )

    return WhatIfResponse(
        dataset_id=dataset.id,
        dataset_name=dataset.name,
        scenario_name=req.scenario_name,
        applied_shocks=shocks,
        target_machine_id=target_mach_id,
        metrics=metrics,
        baseline_ebitda_rub=base_ebitda,
        stressed_ebitda_rub=stress_ebitda,
        delta_ebitda_rub=delta_ebitda,
        impact_summary_ru=impact_summary,
    )
