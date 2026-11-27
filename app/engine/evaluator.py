"""Fast deterministic machine timeline & incremental solution evaluator."""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.models import (
    KPIBreakdown,
    MachineScheduleSummary,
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
    makespan_min: float
    total_tardiness_min: float
    total_setup_min: float
    total_proc_min: float
    late_jobs_count: int
    material_shortage_units: float
    machine_evals: tuple[MachineEval, ...]


def _resolve_maintenance_window(
    setup_start: float,
    setup_dur: float,
    proc_dur: float,
    release_min: float,
    maint_start: float,
    maint_end: float,
) -> tuple[float, float]:
    """Place setup and production so neither overlaps [maint_start, maint_end).

    Returns (actual_setup_start, actual_proc_start).
    """
    proc_start = max(setup_start + setup_dur, release_min)
    actual_setup_start = proc_start - setup_dur
    if maint_start < 0.0:
        return actual_setup_start, proc_start

    proc_end = proc_start + proc_dur
    # If the combined [setup, end) block intersects the maintenance blackout,
    # defer setup/processing past maintenance_end.
    if actual_setup_start < maint_end and proc_end > maint_start:
        # Case 1: setup fits before maintenance? No, if proc_end > maint_start,
        # pushing proc_start to maint_end (or setup_start to maint_end) avoids split ops.
        deferred_setup = max(actual_setup_start, maint_end)
        proc_start = max(deferred_setup + setup_dur, release_min)
        actual_setup_start = proc_start - setup_dur
    return actual_setup_start, proc_start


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
    maint_s = problem.mach_maint_start[machine_idx]
    maint_e = problem.mach_maint_end[machine_idx]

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

        setup_start, proc_start = _resolve_maintenance_window(
            cur_t, s_min, proc_dur, job_rel[j_idx], maint_s, maint_e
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


def _compute_material_shortage(
    problem: CompiledProblem,
    machine_evals: tuple[MachineEval, ...] | list[MachineEval],
) -> float:
    """Evaluate chronological material balance across all scheduled jobs."""
    if problem.num_materials == 0:
        return 0.0

    # Collect consumption events: (time, material_idx, delta_qty)
    events: list[tuple[float, int, float]] = []
    for mat_idx in range(problem.num_materials):
        rep_t = problem.mat_replenish_min[mat_idx]
        rep_q = problem.mat_replenish_qty[mat_idx]
        if rep_t >= 0.0 and rep_q > 0.0:
            # Replenishment happens before consumptions at exact same timestamp
            events.append((rep_t, mat_idx, rep_q))

    j_mat = problem.job_material_idx
    j_qty = problem.job_material_qty
    for me in machine_evals:
        for j_idx, start_min, _, _ in me.job_timings:
            m_idx = j_mat[j_idx]
            if m_idx >= 0 and j_qty[j_idx] > 0.0:
                events.append((start_min, m_idx, -j_qty[j_idx]))

    if not events:
        return 0.0

    # Sort by time ascending, replenishments (+delta) before consumptions (-delta) at equal t
    events.sort(key=lambda ev: (ev[0], -ev[2]))

    stocks = list(problem.mat_initial_stock)
    shortage = 0.0
    for _, mat_idx, delta in events:
        stocks[mat_idx] += delta
        if stocks[mat_idx] < -1e-9:
            shortage += -stocks[mat_idx]
            stocks[mat_idx] = 0.0
    return shortage


def evaluate_solution(
    problem: CompiledProblem,
    sequences: list[list[int]] | tuple[tuple[int, ...], ...],
    cached_machine_evals: list[MachineEval] | None = None,
) -> SolutionEval:
    """Aggregate machine evaluations, makespan, and material balance into SolutionEval."""
    if cached_machine_evals is not None:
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
    shortage = _compute_material_shortage(problem, m_evals)
    stockout_penalty = shortage * problem.weights.stockout_penalty_per_unit
    total_cost = tard_cost + setup_cost + run_cost + ot_cost + makespan_cost + stockout_penalty

    return SolutionEval(
        total_cost=total_cost,
        tardiness_cost=tard_cost,
        setup_cost=setup_cost,
        run_cost=run_cost,
        overtime_cost=ot_cost,
        makespan_cost=makespan_cost,
        stockout_penalty=stockout_penalty,
        makespan_min=makespan_min,
        total_tardiness_min=tard_min,
        total_setup_min=setup_min,
        total_proc_min=proc_min,
        late_jobs_count=late_jobs,
        material_shortage_units=shortage,
        machine_evals=m_evals,
    )


def build_detailed_schedule(
    problem: CompiledProblem,
    sequences: list[list[int]],
    risk_by_job: dict[str, float] | None = None,
) -> tuple[KPIBreakdown, list[MachineScheduleSummary], list[ScheduledOperation]]:
    """Expand an integer schedule into full domain KPIs, machine summaries, and operations."""
    sol_eval = evaluate_solution(problem, sequences)
    risks = risk_by_job or {}

    operations: list[ScheduledOperation] = []
    machine_summaries: list[MachineScheduleSummary] = []

    w = problem.weights
    ds_jobs = problem.source_dataset.jobs
    horizon = max(sol_eval.makespan_min, 1.0)
    total_busy_across_machines = 0.0

    for m_idx, seq in enumerate(sequences):
        me = sol_eval.machine_evals[m_idx]
        cur_t = problem.mach_avail_from[m_idx]
        prev_fam = problem.mach_init_family_idx[m_idx]
        hourly_cost = problem.mach_hourly_cost[m_idx]
        ot_thresh = problem.mach_overtime_thresh[m_idx]
        ot_cost_hr = problem.mach_overtime_cost_hr[m_idx]
        maint_s = problem.mach_maint_start[m_idx]
        maint_e = problem.mach_maint_end[m_idx]

        for pos, j_idx in enumerate(seq):
            job = ds_jobs[j_idx]
            fam_idx = problem.job_family_idx[j_idx]
            proc_dur = problem.job_proc_time[j_idx][m_idx]
            s_min = problem.setup_min[prev_fam][fam_idx]
            s_cost = round(problem.setup_cost[prev_fam][fam_idx] * w.setup_multiplier, 2)

            setup_start, proc_start = _resolve_maintenance_window(
                cur_t, s_min, proc_dur, job.release_min, maint_s, maint_e
            )
            end_t = proc_start + proc_dur
            tard_min = max(0.0, end_t - job.due_min)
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
                    material_id=job.material_id,
                    material_qty=job.material_qty,
                    neural_risk=round(risks.get(job.id, 0.0), 4),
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
        total_cost=round(sol_eval.total_cost, 2),
        tardiness_cost=round(sol_eval.tardiness_cost, 2),
        setup_cost=round(sol_eval.setup_cost, 2),
        run_cost=round(sol_eval.run_cost, 2),
        overtime_cost=round(sol_eval.overtime_cost, 2),
        makespan_cost=round(sol_eval.makespan_cost, 2),
        stockout_penalty=round(sol_eval.stockout_penalty, 2),
        makespan_min=round(sol_eval.makespan_min, 2),
        total_tardiness_min=round(sol_eval.total_tardiness_min, 2),
        total_setup_min=round(sol_eval.total_setup_min, 2),
        total_proc_min=round(sol_eval.total_proc_min, 2),
        late_jobs_count=sol_eval.late_jobs_count,
        on_time_pct=round(on_time_pct, 2),
        utilization_pct=round(global_util, 2),
        material_shortage_units=round(sol_eval.material_shortage_units, 3),
    )
    return kpis, machine_summaries, operations
