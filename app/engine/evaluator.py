"""Fast deterministic machine timeline & incremental solution evaluator."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from app.domain.models import (
    KPIBreakdown,
    MachineScheduleSummary,
    ProcurementOrder,
    ScheduledOperation,
)
from app.engine.compiled import CompiledProblem


@dataclass(slots=True)
class MachineEval:
    """Evaluated metrics for a single machine sequence."""

    end_min: float
    busy_min: float
    setup_min: float
    proc_min: float
    tardiness_min: float
    tardiness_cost: float
    setup_cost: float
    run_cost: float
    overtime_cost: float
    late_jobs: int
    total_machine_cost: float
    # Job timing tuples for material checks / fast delta inspection:
    # (job_idx, start_min, end_min, job_cost)
    job_timings: tuple[tuple[int, float, float, float], ...]


@dataclass(slots=True)
class SolutionEval:
    """Evaluated objective & aggregated KPIs for a complete schedule."""

    total_cost: float
    tardiness_cost: float
    setup_cost: float
    run_cost: float
    overtime_cost: float
    makespan_cost: float
    stockout_penalty: float
    holding_cost: float
    spoilage_cost: float
    makespan_min: float
    total_tardiness_min: float
    total_setup_min: float
    total_proc_min: float
    late_jobs_count: int
    material_shortage_units: float
    material_spoilage_units: float
    storage_overflow_units: float
    machine_evals: tuple[MachineEval, ...]


def _resolve_blackout_windows(
    setup_start: float,
    setup_dur: float,
    proc_dur: float,
    release_min: float,
    blackouts: tuple[tuple[float, float], ...],
) -> tuple[float, float]:
    """Place setup and production so neither overlaps any sorted shift/PM blackout window."""
    proc_start = max(setup_start + setup_dur, release_min)
    actual_setup_start = proc_start - setup_dur
    if not blackouts:
        return actual_setup_start, proc_start

    for w_start, w_end in blackouts:
        if w_end <= actual_setup_start:
            continue
        proc_end = proc_start + proc_dur
        if proc_end <= w_start:
            break  # Sorted windows; no further intersections possible
        deferred_setup = max(actual_setup_start, w_end)
        proc_start = max(deferred_setup + setup_dur, release_min)
        actual_setup_start = proc_start - setup_dur
    return actual_setup_start, proc_start


def _resolve_maintenance_window(
    setup_start: float,
    setup_dur: float,
    proc_dur: float,
    release_min: float,
    maint_start: float,
    maint_end: float,
) -> tuple[float, float]:
    """Backward-compatible single-window maintenance resolver."""
    windows = ((maint_start, maint_end),) if maint_start >= 0.0 else ()
    return _resolve_blackout_windows(setup_start, setup_dur, proc_dur, release_min, windows)


def evaluate_machine_sequence(
    problem: CompiledProblem,
    machine_idx: int,
    sequence: list[int] | tuple[int, ...],
) -> MachineEval:
    """Compute exact timings, setups, maintenance skips, overtime, and costs for one machine."""
    cur_t = problem.mach_avail_from[machine_idx]
    prev_fam = problem.mach_init_family_idx[machine_idx]
    hourly_cost = problem.mach_hourly_cost[machine_idx]
    ot_thresh = problem.mach_overtime_thresh[machine_idx]
    ot_cost_hr = problem.mach_overtime_cost_hr[machine_idx]
    blackouts = problem.mach_blackouts[machine_idx]

    w = problem.weights
    setup_min_mat = problem.setup_min
    setup_cost_mat = problem.setup_cost
    job_fam = problem.job_family_idx
    job_rel = problem.job_release
    job_due = problem.job_due
    job_wt = problem.job_weight
    job_proc = problem.job_proc_time

    total_setup_min = 0.0
    total_proc_min = 0.0
    total_tard_min = 0.0
    total_tard_cost = 0.0
    total_setup_cost = 0.0
    total_run_cost = 0.0
    late_jobs = 0
    timings: list[tuple[int, float, float, float]] = []

    for j_idx in sequence:
        proc_dur = job_proc[j_idx][machine_idx]
        if proc_dur < 0.0:
            # Penalty guard if an invalid assignment reaches evaluator
            return MachineEval(
                end_min=1e9,
                busy_min=0.0,
                setup_min=0.0,
                proc_min=0.0,
                tardiness_min=1e9,
                tardiness_cost=1e12,
                setup_cost=0.0,
                run_cost=0.0,
                overtime_cost=0.0,
                late_jobs=len(sequence),
                total_machine_cost=1e12,
                job_timings=(),
            )

        fam = job_fam[j_idx]
        s_min = setup_min_mat[prev_fam][fam]
        s_cost = setup_cost_mat[prev_fam][fam] * w.setup_multiplier

        setup_start, proc_start = _resolve_blackout_windows(
            cur_t, s_min, proc_dur, job_rel[j_idx], blackouts
        )
        end_t = proc_start + proc_dur

        tard_min = end_t - job_due[j_idx]
        if tard_min > 0.0:
            late_jobs += 1
            tard_cost = (tard_min / 60.0) * job_wt[j_idx] * w.tardiness_multiplier
        else:
            tard_min = 0.0
            tard_cost = 0.0

        r_cost = (proc_dur / 60.0) * hourly_cost * w.run_cost_multiplier

        total_setup_min += s_min
        total_proc_min += proc_dur
        total_tard_min += tard_min
        total_tard_cost += tard_cost
        total_setup_cost += s_cost
        total_run_cost += r_cost

        timings.append((j_idx, proc_start, end_t, tard_cost + s_cost + r_cost))
        cur_t = end_t
        prev_fam = fam

    overtime_min = max(0.0, cur_t - ot_thresh) if sequence else 0.0
    overtime_cost = (overtime_min / 60.0) * ot_cost_hr * w.overtime_multiplier
    total_machine_cost = total_tard_cost + total_setup_cost + total_run_cost + overtime_cost

    return MachineEval(
        end_min=cur_t,
        busy_min=total_setup_min + total_proc_min,
        setup_min=total_setup_min,
        proc_min=total_proc_min,
        tardiness_min=total_tard_min,
        tardiness_cost=total_tard_cost,
        setup_cost=total_setup_cost,
        run_cost=total_run_cost,
        overtime_cost=overtime_cost,
        late_jobs=late_jobs,
        total_machine_cost=total_machine_cost,
        job_timings=tuple(timings),
    )


def _evaluate_material_logistics(
    problem: CompiledProblem,
    machine_evals: tuple[MachineEval, ...] | list[MachineEval],
    extra_replenishments: list[ProcurementOrder] | None = None,
) -> tuple[float, float, float, float, float]:
    """Evaluate FIFO perishable batches, shortage, holding cost, spoilage, and warehouse cap.

    Returns (shortage_units, spoilage_units, overflow_units, holding_cost, spoilage_cost).
    """
    if problem.num_materials == 0:
        return 0.0, 0.0, 0.0, 0.0, 0.0

    # Fast check: if no shelf life, no holding cost, and no max cap, use ultra-fast flat balance
    has_advanced = any(
        problem.mat_shelf_life[m] > 0.0
        or problem.mat_holding_cost_hr[m] > 0.0
        or problem.mat_max_cap[m] > 0.0
        for m in range(problem.num_materials)
    )

    events: list[tuple[float, int, float]] = []
    for mat_idx in range(problem.num_materials):
        rep_t = problem.mat_replenish_min[mat_idx]
        rep_q = problem.mat_replenish_qty[mat_idx]
        if rep_t >= 0.0 and rep_q > 0.0:
            events.append((rep_t, mat_idx, rep_q))

    if extra_replenishments:
        mat_idx_map = {mid: i for i, mid in enumerate(problem.material_ids)}
        for order in extra_replenishments:
            m_idx = mat_idx_map.get(order.material_id, -1)
            if m_idx >= 0 and order.quantity > 0.0:
                events.append((order.delivery_min, m_idx, order.quantity))

    j_bom = problem.job_bom
    for me in machine_evals:
        for j_idx, start_min, _, _ in me.job_timings:
            for m_idx, qty in j_bom[j_idx]:
                if qty > 0.0:
                    events.append((start_min, m_idx, -qty))

    if not has_advanced:
        if not events:
            return 0.0, 0.0, 0.0, 0.0, 0.0
        events.sort(key=lambda ev: (ev[0], -ev[2]))
        stocks = list(problem.mat_initial_stock)
        shortage = 0.0
        for _, mat_idx, delta in events:
            stocks[mat_idx] += delta
            if stocks[mat_idx] < -1e-9:
                shortage += -stocks[mat_idx]
                stocks[mat_idx] = 0.0
        return shortage, 0.0, 0.0, 0.0, 0.0

    # Advanced FIFO perishable batch & holding-cost simulation per material
    by_mat: list[list[tuple[float, float]]] = [[] for _ in range(problem.num_materials)]
    for t_ev, m_idx, delta in events:
        by_mat[m_idx].append((t_ev, delta))

    total_shortage = 0.0
    total_spoilage = 0.0
    total_overflow = 0.0
    total_holding_cost = 0.0
    total_spoilage_cost = 0.0

    for m_idx in range(problem.num_materials):
        shelf = problem.mat_shelf_life[m_idx]
        spoil_unit_cost = problem.mat_spoilage_cost[m_idx]
        cap = problem.mat_max_cap[m_idx]
        hold_hr = problem.mat_holding_cost_hr[m_idx]
        init_q = problem.mat_initial_stock[m_idx]

        # FIFO batches: [expiry_min, qty]
        batches: deque[list[float]] = deque()
        if init_q > 0.0:
            exp_0 = shelf if shelf > 0.0 else float("inf")
            batches.append([exp_0, init_q])
            if cap > 0.0 and init_q > cap:
                total_overflow += init_q - cap

        m_events = by_mat[m_idx]
        # Add expiration check timestamps if shelf life is finite
        if shelf > 0.0:
            exp_points = {shelf}
            for t_ev, delta in m_events:
                if delta > 0.0:
                    exp_points.add(t_ev + shelf)
            for ep in exp_points:
                m_events.append((ep, 0.0))

        # Sort by time, replenishments (+), then expiration checks (0), then consumptions (-)
        m_events.sort(key=lambda ev: (ev[0], -ev[1]))

        prev_t = 0.0
        cur_stock = init_q

        for t_ev, delta in m_events:
            if t_ev > prev_t and hold_hr > 0.0 and cur_stock > 0.0:
                total_holding_cost += cur_stock * ((t_ev - prev_t) / 60.0) * hold_hr
            prev_t = t_ev

            # Expire any batches whose shelf_life elapsed at or before t_ev
            while batches and batches[0][0] <= t_ev + 1e-9:
                _, exp_q = batches.popleft()
                if exp_q > 1e-9:
                    total_spoilage += exp_q
                    total_spoilage_cost += exp_q * spoil_unit_cost
                    cur_stock = max(0.0, cur_stock - exp_q)

            if delta > 0.0:
                exp_b = (t_ev + shelf) if shelf > 0.0 else float("inf")
                batches.append([exp_b, delta])
                cur_stock += delta
                if cap > 0.0 and cur_stock > cap:
                    total_overflow += cur_stock - cap
            elif delta < 0.0:
                need = -delta
                while need > 1e-9 and batches:
                    take = min(need, batches[0][1])
                    batches[0][1] -= take
                    need -= take
                    cur_stock = max(0.0, cur_stock - take)
                    if batches[0][1] <= 1e-9:
                        batches.popleft()
                if need > 1e-9:
                    total_shortage += need

    return (
        total_shortage,
        total_spoilage,
        total_overflow,
        total_holding_cost,
        total_spoilage_cost,
    )


def _evaluate_with_precedence(
    problem: CompiledProblem,
    sequences: list[list[int]] | tuple[tuple[int, ...], ...],
) -> tuple[MachineEval, ...]:
    """Evaluate exact cross-machine timings when technological precedence DAG exists."""
    n_jobs = problem.num_jobs
    n_mach = problem.num_machines
    w = problem.weights

    job_machine = [-1] * n_jobs
    job_pos = [-1] * n_jobs
    seq_prev = [-1] * n_jobs
    seq_next = [-1] * n_jobs
    in_deg = [0] * n_jobs

    present_count = 0
    for m_idx in range(n_mach):
        seq = sequences[m_idx]
        for pos, j_idx in enumerate(seq):
            present_count += 1
            if problem.job_proc_time[j_idx][m_idx] < 0.0:
                return tuple(
                    MachineEval(
                        end_min=1e9,
                        busy_min=0.0,
                        setup_min=0.0,
                        proc_min=0.0,
                        tardiness_min=1e9,
                        tardiness_cost=1e12,
                        setup_cost=0.0,
                        run_cost=0.0,
                        overtime_cost=0.0,
                        late_jobs=n_jobs,
                        total_machine_cost=1e12,
                        job_timings=(),
                    )
                    for _ in range(n_mach)
                )
            job_machine[j_idx] = m_idx
            job_pos[j_idx] = pos
            if pos > 0:
                p_job = seq[pos - 1]
                seq_prev[j_idx] = p_job
                seq_next[p_job] = j_idx
                in_deg[j_idx] += 1

    for j_idx in range(n_jobs):
        if job_machine[j_idx] >= 0:
            for p_idx in problem.job_predecessors[j_idx]:
                if job_machine[p_idx] >= 0:
                    in_deg[j_idx] += 1

    q = deque(j for j in range(n_jobs) if job_machine[j] >= 0 and in_deg[j] == 0)
    job_start = [0.0] * n_jobs
    job_end = [0.0] * n_jobs
    job_setup_m = [0.0] * n_jobs
    job_setup_c = [0.0] * n_jobs
    job_tard_c = [0.0] * n_jobs
    job_run_c = [0.0] * n_jobs
    processed = 0

    while q:
        j_idx = q.popleft()
        processed += 1
        m_idx = job_machine[j_idx]
        if m_idx < 0:
            continue
        sp = seq_prev[j_idx]
        cur_t = problem.mach_avail_from[m_idx] if sp < 0 else job_end[sp]
        prev_fam = problem.mach_init_family_idx[m_idx] if sp < 0 else problem.job_family_idx[sp]

        fam = problem.job_family_idx[j_idx]
        proc_dur = problem.job_proc_time[j_idx][m_idx]
        s_min = problem.setup_min[prev_fam][fam]
        s_cost = problem.setup_cost[prev_fam][fam] * w.setup_multiplier

        ready_t = problem.job_release[j_idx]
        for p_idx in problem.job_predecessors[j_idx]:
            if job_end[p_idx] > ready_t:
                ready_t = job_end[p_idx]

        _, proc_start = _resolve_blackout_windows(
            cur_t,
            s_min,
            proc_dur,
            ready_t,
            problem.mach_blackouts[m_idx],
        )
        end_t = proc_start + proc_dur
        tard_min = max(0.0, end_t - problem.job_due[j_idx])
        t_cost = (tard_min / 60.0) * problem.job_weight[j_idx] * w.tardiness_multiplier
        r_cost = (proc_dur / 60.0) * problem.mach_hourly_cost[m_idx] * w.run_cost_multiplier

        job_start[j_idx] = proc_start
        job_end[j_idx] = end_t
        job_setup_m[j_idx] = s_min
        job_setup_c[j_idx] = s_cost
        job_tard_c[j_idx] = t_cost
        job_run_c[j_idx] = r_cost

        nxt = seq_next[j_idx]
        if nxt >= 0:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                q.append(nxt)
        for succ in problem.job_successors[j_idx]:
            if job_machine[succ] >= 0:
                in_deg[succ] -= 1
                if in_deg[succ] == 0:
                    q.append(succ)

    if processed != present_count:
        # Cycle between machine order and precedence DAG
        return tuple(
            MachineEval(
                end_min=1e9,
                busy_min=0.0,
                setup_min=0.0,
                proc_min=0.0,
                tardiness_min=1e9,
                tardiness_cost=1e12,
                setup_cost=0.0,
                run_cost=0.0,
                overtime_cost=0.0,
                late_jobs=n_jobs,
                total_machine_cost=1e12,
                job_timings=(),
            )
            for _ in range(n_mach)
        )

    m_evals: list[MachineEval] = []
    for m_idx in range(n_mach):
        seq = sequences[m_idx]
        t_setup_m = 0.0
        t_proc_m = 0.0
        t_tard_m = 0.0
        t_tard_c = 0.0
        t_setup_c = 0.0
        t_run_c = 0.0
        late = 0
        timings: list[tuple[int, float, float, float]] = []
        end_m = problem.mach_avail_from[m_idx]

        for j_idx in seq:
            proc_dur = problem.job_proc_time[j_idx][m_idx]
            s_t = job_start[j_idx]
            e_t = job_end[j_idx]
            end_m = e_t
            tard_m = max(0.0, e_t - problem.job_due[j_idx])
            if tard_m > 0.0:
                late += 1
            t_setup_m += job_setup_m[j_idx]
            t_proc_m += proc_dur
            t_tard_m += tard_m
            t_tard_c += job_tard_c[j_idx]
            t_setup_c += job_setup_c[j_idx]
            t_run_c += job_run_c[j_idx]
            timings.append(
                (j_idx, s_t, e_t, job_tard_c[j_idx] + job_setup_c[j_idx] + job_run_c[j_idx])
            )

        ot_min = max(0.0, end_m - problem.mach_overtime_thresh[m_idx]) if seq else 0.0
        ot_cost = (ot_min / 60.0) * problem.mach_overtime_cost_hr[m_idx] * w.overtime_multiplier
        m_evals.append(
            MachineEval(
                end_min=end_m,
                busy_min=t_setup_m + t_proc_m,
                setup_min=t_setup_m,
                proc_min=t_proc_m,
                tardiness_min=t_tard_m,
                tardiness_cost=t_tard_c,
                setup_cost=t_setup_c,
                run_cost=t_run_c,
                overtime_cost=ot_cost,
                late_jobs=late,
                total_machine_cost=t_tard_c + t_setup_c + t_run_c + ot_cost,
                job_timings=tuple(timings),
            )
        )
    return tuple(m_evals)


def evaluate_solution(
    problem: CompiledProblem,
    sequences: list[list[int]] | tuple[tuple[int, ...], ...],
    cached_machine_evals: list[MachineEval] | None = None,
    extra_replenishments: list[ProcurementOrder] | None = None,
) -> SolutionEval:
    """Aggregate machine evaluations, makespan, and material balance into SolutionEval."""
    if problem.has_precedence:
        m_evals = _evaluate_with_precedence(problem, sequences)
    elif cached_machine_evals is not None:
        m_evals = tuple(cached_machine_evals)
    else:
        m_evals = tuple(
            evaluate_machine_sequence(problem, m_idx, sequences[m_idx])
            for m_idx in range(problem.num_machines)
        )

    tard_cost = 0.0
    setup_cost = 0.0
    run_cost = 0.0
    ot_cost = 0.0
    makespan_min = 0.0
    tard_min = 0.0
    setup_min = 0.0
    proc_min = 0.0
    late_jobs = 0

    for me in m_evals:
        tard_cost += me.tardiness_cost
        setup_cost += me.setup_cost
        run_cost += me.run_cost
        ot_cost += me.overtime_cost
        if me.end_min > makespan_min:
            makespan_min = me.end_min
        tard_min += me.tardiness_min
        setup_min += me.setup_min
        proc_min += me.proc_min
        late_jobs += me.late_jobs

    makespan_cost = (makespan_min / 60.0) * problem.weights.makespan_per_hour
    shortage, spoilage, overflow, holding_cost, spoilage_cost = _evaluate_material_logistics(
        problem, m_evals, extra_replenishments=extra_replenishments
    )
    stockout_penalty = (shortage + overflow) * problem.weights.stockout_penalty_per_unit
    total_cost = (
        tard_cost
        + setup_cost
        + run_cost
        + ot_cost
        + makespan_cost
        + stockout_penalty
        + holding_cost
        + spoilage_cost
    )

    return SolutionEval(
        total_cost=total_cost,
        tardiness_cost=tard_cost,
        setup_cost=setup_cost,
        run_cost=run_cost,
        overtime_cost=ot_cost,
        makespan_cost=makespan_cost,
        stockout_penalty=stockout_penalty,
        holding_cost=holding_cost,
        spoilage_cost=spoilage_cost,
        makespan_min=makespan_min,
        total_tardiness_min=tard_min,
        total_setup_min=setup_min,
        total_proc_min=proc_min,
        late_jobs_count=late_jobs,
        material_shortage_units=shortage,
        material_spoilage_units=spoilage,
        storage_overflow_units=overflow,
        machine_evals=m_evals,
    )


def build_detailed_schedule(
    problem: CompiledProblem,
    sequences: list[list[int]],
    risk_by_job: dict[str, float] | None = None,
    procurement_plan: list[ProcurementOrder] | None = None,
    procurement_cost: float = 0.0,
) -> tuple[KPIBreakdown, list[MachineScheduleSummary], list[ScheduledOperation]]:
    """Expand an integer schedule into full domain KPIs, machine summaries, and operations."""
    sol_eval = evaluate_solution(problem, sequences, extra_replenishments=procurement_plan)
    risks = risk_by_job or {}

    operations: list[ScheduledOperation] = []
    machine_summaries: list[MachineScheduleSummary] = []

    w = problem.weights
    ds_jobs = problem.source_dataset.jobs
    horizon = max(sol_eval.makespan_min, 1.0)
    total_busy_across_machines = 0.0

    # Lookup map for job end times across all machines (used for precedence wait breakdown)
    job_end_lookup: dict[int, float] = {}
    for me in sol_eval.machine_evals:
        for j_idx, _, end_m, _ in me.job_timings:
            job_end_lookup[j_idx] = end_m

    for m_idx, seq in enumerate(sequences):
        me = sol_eval.machine_evals[m_idx]
        cur_t = problem.mach_avail_from[m_idx]
        prev_fam = problem.mach_init_family_idx[m_idx]
        hourly_cost = problem.mach_hourly_cost[m_idx]
        ot_thresh = problem.mach_overtime_thresh[m_idx]
        ot_cost_hr = problem.mach_overtime_cost_hr[m_idx]
        blackouts = problem.mach_blackouts[m_idx]

        for pos, j_idx in enumerate(seq):
            job = ds_jobs[j_idx]
            fam_idx = problem.job_family_idx[j_idx]
            proc_dur = problem.job_proc_time[j_idx][m_idx]
            s_min = problem.setup_min[prev_fam][fam_idx]
            s_cost = round(problem.setup_cost[prev_fam][fam_idx] * w.setup_multiplier, 2)

            if me.job_timings and pos < len(me.job_timings) and me.job_timings[pos][0] == j_idx:
                proc_start = me.job_timings[pos][1]
                end_t = me.job_timings[pos][2]
                setup_start = proc_start - s_min
            else:
                setup_start, proc_start = _resolve_blackout_windows(
                    cur_t, s_min, proc_dur, job.release_min, blackouts
                )
                end_t = proc_start + proc_dur

            pred_end = max(
                (job_end_lookup.get(p_idx, 0.0) for p_idx in problem.job_predecessors[j_idx]),
                default=0.0,
            )
            wait_line = max(0.0, cur_t - problem.mach_avail_from[m_idx])
            wait_pred = max(0.0, pred_end - cur_t - s_min)
            wait_rel = max(0.0, job.release_min - max(cur_t + s_min, pred_end))
            unblocked_start = max(cur_t + s_min, pred_end, job.release_min)
            wait_maint = max(0.0, proc_start - unblocked_start)

            tard_min = max(0.0, end_t - job.due_min)
            if tard_min <= 0.01:
                reason = "В срок"
            else:
                factors = [
                    (wait_pred, f"Ожидание передела ({round(wait_pred)}м)"),
                    (wait_maint, f"Плановое ТО ({round(wait_maint)}м)"),
                    (s_min, f"Переналадка ({round(s_min)}м)"),
                    (wait_line, f"Очередь линии ({round(wait_line)}м)"),
                    (wait_rel, f"Доступность сырья/заказа ({round(wait_rel)}м)"),
                ]
                top_val, top_label = max(factors, key=lambda x: x[0])
                reason = top_label if top_val > 0.5 else "Жёсткий дедлайн"

            tard_cost = round((tard_min / 60.0) * job.priority_weight * w.tardiness_multiplier, 2)
            r_cost = round((proc_dur / 60.0) * hourly_cost * w.run_cost_multiplier, 2)

            prev_ot = max(0.0, cur_t - ot_thresh)
            new_ot = max(0.0, end_t - ot_thresh)
            op_ot_cost = round(((new_ot - prev_ot) / 60.0) * ot_cost_hr * w.overtime_multiplier, 2)

            operations.append(
                ScheduledOperation(
                    job_id=job.id,
                    sku=job.sku,
                    family=job.family,
                    quantity=job.quantity,
                    machine_id=problem.machine_ids[m_idx],
                    machine_name=problem.machine_names[m_idx],
                    position=pos,
                    prev_family=problem.family_names[prev_fam],
                    setup_start_min=round(setup_start, 2),
                    setup_min=round(s_min, 2),
                    setup_cost=s_cost,
                    start_min=round(proc_start, 2),
                    end_min=round(end_t, 2),
                    duration_min=round(proc_dur, 2),
                    release_min=round(job.release_min, 2),
                    due_min=round(job.due_min, 2),
                    tardiness_min=round(tard_min, 2),
                    tardiness_cost=tard_cost,
                    run_cost=r_cost,
                    overtime_cost=op_ot_cost,
                    priority_weight=job.priority_weight,
                    predecessor_ids=list(job.predecessor_ids),
                    material_id=job.material_id,
                    material_qty=job.material_qty,
                    bom_items=list(job.bom_items),
                    neural_risk=round(risks.get(job.id, 0.0), 4),
                    wait_predecessor_min=round(wait_pred, 2),
                    wait_release_min=round(wait_rel, 2),
                    wait_line_queue_min=round(wait_line, 2),
                    wait_maintenance_min=round(wait_maint, 2),
                    bottleneck_reason=reason,
                )
            )
            cur_t = end_t
            prev_fam = fam_idx

        total_busy_across_machines += me.busy_min
        idle_min = max(0.0, horizon - me.busy_min)
        util_pct = min(100.0, (me.busy_min / horizon) * 100.0)
        machine_summaries.append(
            MachineScheduleSummary(
                machine_id=problem.machine_ids[m_idx],
                machine_name=problem.machine_names[m_idx],
                job_count=len(seq),
                busy_min=round(me.busy_min, 2),
                setup_min=round(me.setup_min, 2),
                idle_min=round(idle_min, 2),
                end_min=round(me.end_min, 2),
                utilization_pct=round(util_pct, 2),
                run_cost=round(me.run_cost, 2),
                setup_cost=round(me.setup_cost, 2),
                overtime_cost=round(me.overtime_cost, 2),
                tardiness_cost=round(me.tardiness_cost, 2),
            )
        )

    operations.sort(key=lambda op: (op.start_min, op.machine_id, op.position))
    on_time_pct = ((problem.num_jobs - sol_eval.late_jobs_count) / max(problem.num_jobs, 1)) * 100.0
    global_util = min(
        100.0,
        (total_busy_across_machines / (horizon * max(problem.num_machines, 1))) * 100.0,
    )

    kpis = KPIBreakdown(
        total_cost=round(sol_eval.total_cost + procurement_cost, 2),
        tardiness_cost=round(sol_eval.tardiness_cost, 2),
        setup_cost=round(sol_eval.setup_cost, 2),
        run_cost=round(sol_eval.run_cost, 2),
        overtime_cost=round(sol_eval.overtime_cost, 2),
        makespan_cost=round(sol_eval.makespan_cost, 2),
        stockout_penalty=round(sol_eval.stockout_penalty, 2),
        holding_cost=round(sol_eval.holding_cost, 2),
        spoilage_cost=round(sol_eval.spoilage_cost, 2),
        procurement_cost=round(procurement_cost, 2),
        makespan_min=round(sol_eval.makespan_min, 2),
        total_tardiness_min=round(sol_eval.total_tardiness_min, 2),
        total_setup_min=round(sol_eval.total_setup_min, 2),
        total_proc_min=round(sol_eval.total_proc_min, 2),
        late_jobs_count=sol_eval.late_jobs_count,
        on_time_pct=round(on_time_pct, 2),
        utilization_pct=round(global_util, 2),
        material_shortage_units=round(sol_eval.material_shortage_units, 3),
        material_spoilage_units=round(sol_eval.material_spoilage_units, 3),
        storage_overflow_units=round(sol_eval.storage_overflow_units, 3),
    )
    return kpis, machine_summaries, operations
