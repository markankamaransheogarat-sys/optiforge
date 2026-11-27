"""Constructive dispatching heuristics (EDD, SPT, WSPT, ATCS, Min-Setup Greedy)."""

from __future__ import annotations

import heapq
import math

from app.domain.models import SolverMethod
from app.engine.compiled import CompiledProblem
from app.engine.evaluator import _resolve_maintenance_window, evaluate_machine_sequence


def _assign_in_order(
    problem: CompiledProblem,
    ordered_jobs: list[int],
) -> list[list[int]]:
    """Assign jobs in topological-safe priority order to lowest marginal-cost eligible lines."""
    sequences: list[list[int]] = [[] for _ in range(problem.num_machines)]
    mach_cur_t = list(problem.mach_avail_from)
    mach_prev_fam = list(problem.mach_init_family_idx)
    job_end_t = [0.0] * problem.num_jobs
    w = problem.weights

    # Priority rank lookup so precedence-unlocked jobs follow caller's priority order
    rank = [0] * problem.num_jobs
    for pos, j_idx in enumerate(ordered_jobs):
        rank[j_idx] = pos

    in_deg = [len(problem.job_predecessors[j]) for j in range(problem.num_jobs)]
    ready_heap: list[tuple[int, int]] = []
    for j in range(problem.num_jobs):
        if in_deg[j] == 0:
            heapq.heappush(ready_heap, (rank[j], j))

    while ready_heap:
        _, j_idx = heapq.heappop(ready_heap)
        best_m = -1
        best_score = float("inf")
        best_end = 0.0

        fam = problem.job_family_idx[j_idx]
        rel = problem.job_release[j_idx]
        for p_idx in problem.job_predecessors[j_idx]:
            if job_end_t[p_idx] > rel:
                rel = job_end_t[p_idx]

        due = problem.job_due[j_idx]
        wt = problem.job_weight[j_idx]

        for m_idx in problem.job_allowed_machines[j_idx]:
            proc_dur = problem.job_proc_time[j_idx][m_idx]
            s_min = problem.setup_min[mach_prev_fam[m_idx]][fam]
            s_cost = problem.setup_cost[mach_prev_fam[m_idx]][fam] * w.setup_multiplier
            _, proc_start = _resolve_maintenance_window(
                mach_cur_t[m_idx],
                s_min,
                proc_dur,
                rel,
                problem.mach_maint_start[m_idx],
                problem.mach_maint_end[m_idx],
            )
            end_t = proc_start + proc_dur
            tard = max(0.0, end_t - due)
            tard_cost = (tard / 60.0) * wt * w.tardiness_multiplier
            run_cost = (proc_dur / 60.0) * problem.mach_hourly_cost[m_idx] * w.run_cost_multiplier
            score = (
                tard_cost
                + s_cost
                + run_cost
                + (end_t / 60.0) * w.makespan_per_hour * 0.25
                + end_t * 0.01
            )
            if score < best_score:
                best_score = score
                best_m = m_idx
                best_end = end_t

        sequences[best_m].append(j_idx)
        mach_cur_t[best_m] = best_end
        mach_prev_fam[best_m] = fam
        job_end_t[j_idx] = best_end

        for succ in problem.job_successors[j_idx]:
            in_deg[succ] -= 1
            if in_deg[succ] == 0:
                heapq.heappush(ready_heap, (rank[succ], succ))

    return sequences


def _solve_atcs(problem: CompiledProblem) -> list[list[int]]:
    """Apparent Tardiness Cost with Setups (ATCS) — Western APS dispatching heuristic."""
    sequences: list[list[int]] = [[] for _ in range(problem.num_machines)]
    mach_cur_t = list(problem.mach_avail_from)
    mach_prev_fam = list(problem.mach_init_family_idx)
    job_end_t = [0.0] * problem.num_jobs

    avg_p = max(sum(problem.job_base_dur) / max(problem.num_jobs, 1), 1.0)
    nonzero_setups = [v for row in problem.setup_min for v in row if v > 0.0]
    avg_s = max(sum(nonzero_setups) / max(len(nonzero_setups), 1), 1.0) if nonzero_setups else 1.0
    k1, k2 = 2.0, 1.5

    in_deg = [len(problem.job_predecessors[j]) for j in range(problem.num_jobs)]
    ready = {j for j in range(problem.num_jobs) if in_deg[j] == 0}

    while ready:
        # Dispatch onto the machine with earliest availability among machines that have a ready job
        best_choice: tuple[float, int, int, float] | None = None
        eligible_machines = [
            m_idx
            for m_idx in range(problem.num_machines)
            if any(problem.job_allowed_mask[j][m_idx] for j in ready)
        ]
        if not eligible_machines:
            break
        # Focus on machines closest to earliest availability (within 15m window)
        min_mach_t = min(mach_cur_t[m] for m in eligible_machines)
        candidate_machines = [
            m for m in eligible_machines if mach_cur_t[m] <= min_mach_t + avg_p * 0.5
        ]

        for m_idx in candidate_machines:
            cur_t = mach_cur_t[m_idx]
            prev_fam = mach_prev_fam[m_idx]
            for j_idx in ready:
                if not problem.job_allowed_mask[j_idx][m_idx]:
                    continue
                proc_dur = problem.job_proc_time[j_idx][m_idx]
                fam = problem.job_family_idx[j_idx]
                s_min = problem.setup_min[prev_fam][fam]
                rel = problem.job_release[j_idx]
                for p_idx in problem.job_predecessors[j_idx]:
                    if job_end_t[p_idx] > rel:
                        rel = job_end_t[p_idx]

                _, proc_start = _resolve_maintenance_window(
                    cur_t,
                    s_min,
                    proc_dur,
                    rel,
                    problem.mach_maint_start[m_idx],
                    problem.mach_maint_end[m_idx],
                )
                slack = max(0.0, problem.job_due[j_idx] - proc_dur - proc_start)
                wt = max(problem.job_weight[j_idx], 1.0)
                atcs_idx = (
                    (wt / max(proc_dur, 1.0))
                    * math.exp(-min(slack / (k1 * avg_p), 30.0))
                    * math.exp(-min(s_min / (k2 * avg_s), 30.0))
                )
                # Penalize idle wait before this job can start (release/predecessor delay)
                idle_gap = max(0.0, proc_start - cur_t)
                score = atcs_idx / (1.0 + idle_gap / max(avg_p, 1.0))
                if best_choice is None or score > best_choice[0]:
                    best_choice = (score, j_idx, m_idx, proc_start + proc_dur)

        assert best_choice is not None
        _, chosen_j, chosen_m, new_end = best_choice
        ready.remove(chosen_j)
        sequences[chosen_m].append(chosen_j)
        mach_cur_t[chosen_m] = new_end
        mach_prev_fam[chosen_m] = problem.job_family_idx[chosen_j]
        job_end_t[chosen_j] = new_end
        for succ in problem.job_successors[chosen_j]:
            in_deg[succ] -= 1
            if in_deg[succ] == 0:
                ready.add(succ)

    return sequences


def _solve_min_setup_greedy(problem: CompiledProblem) -> list[list[int]]:
    """Construct schedule by greedily picking the next (job, machine) minimizing setup + urgency."""
    sequences: list[list[int]] = [[] for _ in range(problem.num_machines)]
    mach_cur_t = list(problem.mach_avail_from)
    mach_prev_fam = list(problem.mach_init_family_idx)
    job_end_t = [0.0] * problem.num_jobs
    in_deg = [len(problem.job_predecessors[j]) for j in range(problem.num_jobs)]
    ready = {j for j in range(problem.num_jobs) if in_deg[j] == 0}
    w = problem.weights

    while ready:
        best_choice: tuple[float, int, int, float] | None = None
        for m_idx in range(problem.num_machines):
            cur_t = mach_cur_t[m_idx]
            prev_fam = mach_prev_fam[m_idx]
            for j_idx in ready:
                if not problem.job_allowed_mask[j_idx][m_idx]:
                    continue
                proc_dur = problem.job_proc_time[j_idx][m_idx]
                fam = problem.job_family_idx[j_idx]
                s_min = problem.setup_min[prev_fam][fam]
                s_cost = problem.setup_cost[prev_fam][fam] * w.setup_multiplier
                rel = problem.job_release[j_idx]
                for p_idx in problem.job_predecessors[j_idx]:
                    if job_end_t[p_idx] > rel:
                        rel = job_end_t[p_idx]

                _, proc_start = _resolve_maintenance_window(
                    cur_t,
                    s_min,
                    proc_dur,
                    rel,
                    problem.mach_maint_start[m_idx],
                    problem.mach_maint_end[m_idx],
                )
                end_t = proc_start + proc_dur
                slack = problem.job_due[j_idx] - end_t
                urgency_penalty = max(0.0, -slack) / 60.0 * problem.job_weight[j_idx]
                score = s_cost + s_min * 2.0 + urgency_penalty + end_t * 0.35
                if best_choice is None or score < best_choice[0]:
                    best_choice = (score, j_idx, m_idx, end_t)

        assert best_choice is not None
        _, chosen_j, chosen_m, new_end = best_choice
        ready.remove(chosen_j)
        sequences[chosen_m].append(chosen_j)
        mach_cur_t[chosen_m] = new_end
        mach_prev_fam[chosen_m] = problem.job_family_idx[chosen_j]
        job_end_t[chosen_j] = new_end
        for succ in problem.job_successors[chosen_j]:
            in_deg[succ] -= 1
            if in_deg[succ] == 0:
                ready.add(succ)

    return sequences


def solve_baseline(
    problem: CompiledProblem,
    method: SolverMethod,
    custom_priorities: list[float] | None = None,
) -> list[list[int]]:
    """Generate a valid initial schedule using a dispatching rule or neural priority scores."""
    indices = list(range(problem.num_jobs))

    if custom_priorities is not None:
        ordered = sorted(indices, key=lambda j: (-custom_priorities[j], problem.job_due[j]))
        return _assign_in_order(problem, ordered)

    if method == SolverMethod.ATCS:
        return _solve_atcs(problem)

    if method == SolverMethod.EDD:
        ordered = sorted(
            indices,
            key=lambda j: (problem.job_due[j], -problem.job_weight[j], problem.job_base_dur[j]),
        )
        return _assign_in_order(problem, ordered)

    if method == SolverMethod.SPT:
        ordered = sorted(
            indices,
            key=lambda j: (problem.job_base_dur[j], problem.job_due[j]),
        )
        return _assign_in_order(problem, ordered)

    if method == SolverMethod.WSPT:
        ordered = sorted(
            indices,
            key=lambda j: (
                -(problem.job_weight[j] / max(problem.job_base_dur[j], 1.0)),
                problem.job_due[j],
            ),
        )
        return _assign_in_order(problem, ordered)

    if method == SolverMethod.MIN_SETUP:
        return _solve_min_setup_greedy(problem)

    ordered = sorted(
        indices,
        key=lambda j: (
            problem.job_due[j] - 0.15 * problem.job_weight[j],
            problem.job_base_dur[j],
        ),
    )
    return _assign_in_order(problem, ordered)


def quick_local_polish(problem: CompiledProblem, sequences: list[list[int]]) -> list[list[int]]:
    """Fast 1-pass adjacent swap polish (skipped when precedence couples machines)."""
    if problem.has_precedence:
        return [list(s) for s in sequences]
    seqs = [list(s) for s in sequences]
    for m_idx in range(problem.num_machines):
        seq = seqs[m_idx]
        if len(seq) < 2:
            continue
        cur_eval = evaluate_machine_sequence(problem, m_idx, seq)
        for i in range(len(seq) - 1):
            seq[i], seq[i + 1] = seq[i + 1], seq[i]
            cand_eval = evaluate_machine_sequence(problem, m_idx, seq)
            if cand_eval.total_machine_cost < cur_eval.total_machine_cost - 1e-6:
                cur_eval = cand_eval
            else:
                seq[i], seq[i + 1] = seq[i + 1], seq[i]
    return seqs
