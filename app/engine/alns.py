"""Adaptive Large Neighborhood Search (ALNS) + Simulated Annealing + Multi-Start Engine."""

from __future__ import annotations

import math
import random
import sys
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

from app.domain.models import (
    ConvergencePoint,
    OperatorStats,
    SolverMethod,
)
from app.engine.baselines import quick_local_polish, solve_baseline
from app.engine.compiled import CompiledProblem
from app.engine.evaluator import (
    MachineEval,
    SolutionEval,
    evaluate_machine_sequence,
    evaluate_solution,
)

ProgressCallback = Callable[[ConvergencePoint], None]


@dataclass
class ALNSRunOutput:
    """Raw output from ALNS / baseline engine execution."""

    best_sequences: list[list[int]]
    best_eval: SolutionEval
    iterations: int
    convergence: list[ConvergencePoint]
    operator_stats: list[OperatorStats]
    workers_used: int


def _roulette_select(rng: random.Random, weights: list[float]) -> int:
    total = sum(weights)
    if total <= 0.0:
        return rng.randrange(len(weights))
    r = rng.random() * total
    acc = 0.0
    for i, w in enumerate(weights):
        acc += w
        if acc >= r:
            return i
    return len(weights) - 1


def _job_insertion_cost_delta(
    problem: CompiledProblem,
    sequences: list[list[int]],
    m_evals: list[MachineEval],
    cur_sol: SolutionEval,
    job_idx: int,
    m_idx: int,
    pos: int,
) -> tuple[float, MachineEval]:
    """Compute exact global objective after inserting job_idx into (m_idx, pos)."""
    seq = sequences[m_idx]
    cand_seq = seq[:pos] + [job_idx] + seq[pos:]
    new_me = evaluate_machine_sequence(problem, m_idx, cand_seq)

    if problem.num_materials == 0 and not problem.has_precedence:
        # Fast O(M) exact delta without full sequence re-evaluation
        old_me = m_evals[m_idx]
        delta_mach = new_me.total_machine_cost - old_me.total_machine_cost
        new_makespan = max(
            (new_me.end_min if k == m_idx else m_evals[k].end_min)
            for k in range(problem.num_machines)
        )
        delta_ms = (
            (new_makespan - cur_sol.makespan_min) / 60.0
        ) * problem.weights.makespan_per_hour
        return cur_sol.total_cost + delta_mach + delta_ms, new_me

    # When material stock constraints exist, evaluate exact chronological balance
    cand_seqs = list(sequences)
    cand_seqs[m_idx] = cand_seq
    cand_evals = list(m_evals)
    cand_evals[m_idx] = new_me
    full_eval = evaluate_solution(problem, cand_seqs, cached_machine_evals=cand_evals)
    return full_eval.total_cost, new_me


def _destroy_worst_cost(
    problem: CompiledProblem,
    sequences: list[list[int]],
    m_evals: list[MachineEval],
    k_remove: int,
    rng: random.Random,
) -> list[int]:
    """Remove jobs with highest marginal tardiness/setup penalty (with randomized noise)."""
    scored: list[tuple[float, int, int, int]] = []
    for m_idx, me in enumerate(m_evals):
        for pos, (j_idx, _, _, job_cost) in enumerate(me.job_timings):
            noisy = job_cost * rng.uniform(0.7, 1.35)
            scored.append((noisy, m_idx, pos, j_idx))
    scored.sort(key=lambda x: x[0], reverse=True)
    chosen = scored[:k_remove]
    # Remove from sequences in reverse positional order per machine
    by_mach: dict[int, list[int]] = {}
    removed: list[int] = []
    for _, m_idx, pos, j_idx in chosen:
        by_mach.setdefault(m_idx, []).append(pos)
        removed.append(j_idx)
    for m_idx, positions in by_mach.items():
        for pos in sorted(positions, reverse=True):
            sequences[m_idx].pop(pos)
    return removed


def _destroy_shaw_related(
    problem: CompiledProblem,
    sequences: list[list[int]],
    m_evals: list[MachineEval],
    k_remove: int,
    rng: random.Random,
) -> list[int]:
    """Remove jobs closely related in family, due date, and machine eligibility."""
    loc: dict[int, tuple[int, int, float]] = {}
    all_jobs: list[int] = []
    for m_idx, me in enumerate(m_evals):
        for pos, (j_idx, start_min, _, _) in enumerate(me.job_timings):
            loc[j_idx] = (m_idx, pos, start_min)
            all_jobs.append(j_idx)
    if not all_jobs:
        return []

    seed_j = rng.choice(all_jobs)
    seed_fam = problem.job_family_idx[seed_j]
    seed_due = problem.job_due[seed_j]
    seed_start = loc[seed_j][2]
    max_due = max(max(problem.job_due), 1.0)

    related: list[tuple[float, int]] = []
    for j in all_jobs:
        if j == seed_j:
            related.append((-1.0, j))
            continue
        fam_dist = 0.0 if problem.job_family_idx[j] == seed_fam else 1.0
        due_dist = abs(problem.job_due[j] - seed_due) / max_due
        time_dist = abs(loc[j][2] - seed_start) / max_due
        score = (0.45 * fam_dist + 0.35 * due_dist + 0.20 * time_dist) * rng.uniform(0.8, 1.2)
        related.append((score, j))

    related.sort(key=lambda x: x[0])
    chosen_jobs = [j for _, j in related[:k_remove]]
    by_mach: dict[int, list[int]] = {}
    for j in chosen_jobs:
        m_idx, pos, _ = loc[j]
        by_mach.setdefault(m_idx, []).append(pos)
    for m_idx, positions in by_mach.items():
        for pos in sorted(positions, reverse=True):
            sequences[m_idx].pop(pos)
    return chosen_jobs


def _destroy_bottleneck_block(
    problem: CompiledProblem,
    sequences: list[list[int]],
    m_evals: list[MachineEval],
    k_remove: int,
    rng: random.Random,
) -> list[int]:
    """Pull a block of jobs off the highest-cost / latest-finishing machine."""
    non_empty = [m for m, seq in enumerate(sequences) if seq]
    if not non_empty:
        return []
    # Pick bottleneck machine weighted toward highest tardiness + end_min
    m_scores = [
        (m_evals[m].tardiness_cost * 2.0 + m_evals[m].end_min + rng.uniform(0.0, 50.0), m)
        for m in non_empty
    ]
    m_scores.sort(reverse=True)
    target_m = m_scores[0][1]
    seq = sequences[target_m]
    take = min(len(seq), max(1, k_remove // 2 + 1))
    start_pos = rng.randint(0, max(0, len(seq) - take))
    removed = seq[start_pos : start_pos + take]
    del seq[start_pos : start_pos + take]

    # Top up from random machines if needed
    while len(removed) < k_remove:
        candidates = [m for m, s in enumerate(sequences) if s]
        if not candidates:
            break
        m_pick = rng.choice(candidates)
        p_pick = rng.randrange(len(sequences[m_pick]))
        removed.append(sequences[m_pick].pop(p_pick))
    return removed


def _destroy_random(
    problem: CompiledProblem,
    sequences: list[list[int]],
    m_evals: list[MachineEval],
    k_remove: int,
    rng: random.Random,
) -> list[int]:
    """Uniformly remove k random jobs across machines."""
    _ = m_evals
    removed: list[int] = []
    for _ in range(k_remove):
        non_empty = [m for m, s in enumerate(sequences) if s]
        if not non_empty:
            break
        m_pick = rng.choice(non_empty)
        pos = rng.randrange(len(sequences[m_pick]))
        removed.append(sequences[m_pick].pop(pos))
    return removed


def _sample_candidate_positions(
    seq_len: int,
    max_positions: int,
    rng: random.Random,
) -> list[int]:
    """Return all insertion indices for short queues or strategic + sampled indices for long queues."""
    if seq_len + 1 <= max_positions:
        return list(range(seq_len + 1))
    # Always include ends + uniformly spaced + random probes
    pts = {0, seq_len, seq_len // 2}
    step = max(1, seq_len // (max_positions // 2))
    for p in range(0, seq_len + 1, step):
        pts.add(p)
    while len(pts) < max_positions:
        pts.add(rng.randint(0, seq_len))
    return sorted(pts)


def _repair_best_or_neural(
    problem: CompiledProblem,
    sequences: list[list[int]],
    removed: list[int],
    rng: random.Random,
    *,
    mode: str,
    neural_scores: list[float] | None,
) -> None:
    """Re-insert removed jobs using Best-Insertion, Family-Cluster, or Neural-Guided order."""
    if problem.has_precedence:
        topo_rank = {j: idx for idx, j in enumerate(problem.topo_order)}
        order = sorted(removed, key=lambda j: topo_rank[j])
    elif mode == "neural" and neural_scores is not None:
        order = sorted(
            removed, key=lambda j: neural_scores[j] * rng.uniform(0.92, 1.08), reverse=True
        )
    elif mode == "family":
        order = sorted(
            removed,
            key=lambda j: (problem.job_family_idx[j], problem.job_due[j]),
        )
    else:
        order = list(removed)
        rng.shuffle(order)

    m_evals = [
        evaluate_machine_sequence(problem, m, sequences[m]) for m in range(problem.num_machines)
    ]
    cur_sol = evaluate_solution(problem, sequences, cached_machine_evals=m_evals)
    max_pos = (
        10
        if (problem.has_precedence and problem.num_jobs > 80)
        else (18 if problem.num_jobs > 80 else 32)
    )

    for j_idx in order:
        best_cost = float("inf")
        best_m = problem.job_allowed_machines[j_idx][0]
        best_pos = len(sequences[best_m])
        best_me: MachineEval | None = None
        j_fam = problem.job_family_idx[j_idx]

        for m_idx in problem.job_allowed_machines[j_idx]:
            seq = sequences[m_idx]
            for pos in _sample_candidate_positions(len(seq), max_pos, rng):
                cand_cost, cand_me = _job_insertion_cost_delta(
                    problem, sequences, m_evals, cur_sol, j_idx, m_idx, pos
                )
                # Slight family clustering bonus in family mode
                if mode == "family":
                    prev_fam = (
                        problem.mach_init_family_idx[m_idx]
                        if pos == 0
                        else problem.job_family_idx[seq[pos - 1]]
                    )
                    if prev_fam == j_fam:
                        cand_cost -= 15.0
                if cand_cost < best_cost:
                    best_cost = cand_cost
                    best_m = m_idx
                    best_pos = pos
                    best_me = cand_me

        sequences[best_m].insert(best_pos, j_idx)
        assert best_me is not None
        m_evals[best_m] = best_me
        cur_sol = evaluate_solution(problem, sequences, cached_machine_evals=m_evals)


def _repair_regret_2(
    problem: CompiledProblem,
    sequences: list[list[int]],
    removed: list[int],
    rng: random.Random,
) -> None:
    """Regret-2 insertion: prioritize jobs whose 2nd-best slot is much worse than best slot."""
    remaining = list(removed)
    m_evals = [
        evaluate_machine_sequence(problem, m, sequences[m]) for m in range(problem.num_machines)
    ]
    cur_sol = evaluate_solution(problem, sequences, cached_machine_evals=m_evals)
    max_pos = 14 if problem.num_jobs > 80 else 24

    while remaining:
        chosen_job = remaining[0]
        chosen_m = problem.job_allowed_machines[chosen_job][0]
        chosen_pos = len(sequences[chosen_m])
        chosen_me: MachineEval | None = None
        max_regret = -float("inf")

        # For precedence DAGs, only consider jobs whose predecessors are already placed
        if problem.has_precedence:
            rem_set = set(remaining)
            unlocked = [
                j for j in remaining if all(p not in rem_set for p in problem.job_predecessors[j])
            ]
            pool_src = unlocked or remaining
        else:
            pool_src = remaining
        eval_pool = pool_src if len(pool_src) <= 18 else rng.sample(pool_src, 18)

        for j_idx in eval_pool:
            best1 = float("inf")
            best2 = float("inf")
            b1_m = problem.job_allowed_machines[j_idx][0]
            b1_pos = len(sequences[b1_m])
            b1_me: MachineEval | None = None

            for m_idx in problem.job_allowed_machines[j_idx]:
                seq = sequences[m_idx]
                for pos in _sample_candidate_positions(len(seq), max_pos, rng):
                    cand_cost, cand_me = _job_insertion_cost_delta(
                        problem, sequences, m_evals, cur_sol, j_idx, m_idx, pos
                    )
                    if cand_cost < best1:
                        best2 = best1
                        best1 = cand_cost
                        b1_m = m_idx
                        b1_pos = pos
                        b1_me = cand_me
                    elif cand_cost < best2:
                        best2 = cand_cost

            regret = (best2 - best1) if best2 < float("inf") else 1e6
            # Tie-break by urgency weight
            regret_score = regret + 0.01 * problem.job_weight[j_idx]
            if regret_score > max_regret:
                max_regret = regret_score
                chosen_job = j_idx
                chosen_m = b1_m
                chosen_pos = b1_pos
                chosen_me = b1_me

        remaining.remove(chosen_job)
        sequences[chosen_m].insert(chosen_pos, chosen_job)
        assert chosen_me is not None
        m_evals[chosen_m] = chosen_me
        cur_sol = evaluate_solution(problem, sequences, cached_machine_evals=m_evals)


def _single_worker_alns(
    problem: CompiledProblem,
    init_method: SolverMethod,
    time_limit_sec: float,
    seed: int,
    neural_priorities: list[float] | None = None,
    neural_risks: list[float] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> ALNSRunOutput:
    """Run one complete ALNS + Simulated Annealing search trajectory."""
    t_start = time.monotonic()
    deadline = t_start + max(time_limit_sec, 0.15)
    rng = random.Random(seed)

    # Construct strong starting solution: evaluate best dispatching candidate if ALNS/Neuro-ALNS
    candidates: list[list[list[int]]] = []
    if init_method in (SolverMethod.ALNS, SolverMethod.NEURO_ALNS):
        for b_m in (SolverMethod.ATCS, SolverMethod.EDD, SolverMethod.WSPT, SolverMethod.MIN_SETUP):
            candidates.append(solve_baseline(problem, b_m))
        if init_method == SolverMethod.NEURO_ALNS and neural_priorities is not None:
            candidates.append(
                solve_baseline(problem, init_method, custom_priorities=neural_priorities)
            )
        init_seq = min(candidates, key=lambda s: evaluate_solution(problem, s).total_cost)
    else:
        init_seq = solve_baseline(problem, init_method)
    cur_seq = quick_local_polish(problem, init_seq)
    cur_eval = evaluate_solution(problem, cur_seq)

    best_seq = [list(s) for s in cur_seq]
    best_eval = cur_eval

    # Combined neural guidance score: urgency + risk-weighted priority
    neural_scores: list[float] | None = None
    if neural_priorities is not None and neural_risks is not None:
        neural_scores = [
            (neural_priorities[j] + 0.5 * neural_risks[j]) * max(problem.job_weight[j], 1.0)
            for j in range(problem.num_jobs)
        ]

    destroy_ops = [
        ("worst_cost", _destroy_worst_cost),
        ("shaw_related", _destroy_shaw_related),
        ("bottleneck_block", _destroy_bottleneck_block),
        ("random_destroy", _destroy_random),
    ]
    repair_names = ["best_insertion", "regret_2", "family_cluster"]
    if neural_scores is not None:
        repair_names.append("neural_guided")

    d_weights = [1.0] * len(destroy_ops)
    d_scores = [0.0] * len(destroy_ops)
    d_uses = [0] * len(destroy_ops)
    d_imps = [0] * len(destroy_ops)

    r_weights = [1.0] * len(repair_names)
    r_scores = [0.0] * len(repair_names)
    r_uses = [0] * len(repair_names)
    r_imps = [0] * len(repair_names)

    # Calibrate initial temperature so ~5% worse moves start with ~50% acceptance
    temp = max(best_eval.total_cost * 0.035, 25.0)
    min_temp = 0.5
    segment_len = 25
    rho = 0.25

    convergence: list[ConvergencePoint] = [
        ConvergencePoint(
            iteration=0,
            elapsed_sec=0.0,
            best_cost=round(best_eval.total_cost, 2),
            current_cost=round(cur_eval.total_cost, 2),
            temperature=round(temp, 2),
        )
    ]
    if progress_cb is not None:
        progress_cb(convergence[0])

    iteration = 0
    stagnant = 0
    last_emit = t_start

    while time.monotonic() < deadline:
        iteration += 1
        d_idx = _roulette_select(rng, d_weights)
        r_idx = _roulette_select(rng, r_weights)
        d_uses[d_idx] += 1
        r_uses[r_idx] += 1

        # Removal size scales adaptively (tighter on precedence DAGs for high throughput)
        min_k = min(2, problem.num_jobs)
        max_cap = 8 if problem.has_precedence else 22
        max_k = min(max(min_k + 1, int(problem.num_jobs * 0.32)), max_cap)
        k_remove = rng.randint(min_k, max(min_k, max_k))

        cand_seq = [list(s) for s in cur_seq]
        removed = destroy_ops[d_idx][1](
            problem, cand_seq, list(cur_eval.machine_evals), k_remove, rng
        )
        r_name = repair_names[r_idx]
        if r_name == "regret_2":
            _repair_regret_2(problem, cand_seq, removed, rng)
        elif r_name == "neural_guided":
            _repair_best_or_neural(
                problem, cand_seq, removed, rng, mode="neural", neural_scores=neural_scores
            )
        elif r_name == "family_cluster":
            _repair_best_or_neural(
                problem, cand_seq, removed, rng, mode="family", neural_scores=None
            )
        else:
            _repair_best_or_neural(problem, cand_seq, removed, rng, mode="best", neural_scores=None)

        cand_eval = evaluate_solution(problem, cand_seq)
        delta = cand_eval.total_cost - cur_eval.total_cost

        accepted = False
        reward = 0.0
        if cand_eval.total_cost < best_eval.total_cost - 1e-6:
            polished = quick_local_polish(problem, cand_seq)
            pol_eval = evaluate_solution(problem, polished)
            if pol_eval.total_cost <= cand_eval.total_cost:
                cand_seq = polished
                cand_eval = pol_eval
            best_seq = [list(s) for s in cand_seq]
            best_eval = cand_eval
            cur_seq = cand_seq
            cur_eval = cand_eval
            accepted = True
            reward = 33.0
            d_imps[d_idx] += 1
            r_imps[r_idx] += 1
            stagnant = 0
        elif delta < -1e-6:
            cur_seq = cand_seq
            cur_eval = cand_eval
            accepted = True
            reward = 9.0
            stagnant += 1
        elif temp > min_temp and rng.random() < math.exp(-min(delta / temp, 40.0)):
            cur_seq = cand_seq
            cur_eval = cand_eval
            accepted = True
            reward = 3.0
            stagnant += 1
        else:
            stagnant += 1

        if accepted:
            d_scores[d_idx] += reward
            r_scores[r_idx] += reward

        # Reheat if stuck for many iterations
        if stagnant > 60:
            cur_seq = [list(s) for s in best_seq]
            cur_eval = best_eval
            temp = max(temp, best_eval.total_cost * 0.02)
            stagnant = 0

        # Geometric cooling scaled by remaining time budget
        temp = max(min_temp, temp * 0.965)

        if iteration % segment_len == 0:
            for i in range(len(d_weights)):
                if d_uses[i] > 0:
                    d_weights[i] = max(
                        0.15, (1.0 - rho) * d_weights[i] + rho * (d_scores[i] / d_uses[i])
                    )
                    d_scores[i] = 0.0
            for i in range(len(r_weights)):
                if r_uses[i] > 0:
                    r_weights[i] = max(
                        0.15, (1.0 - rho) * r_weights[i] + rho * (r_scores[i] / r_uses[i])
                    )
                    r_scores[i] = 0.0

        now = time.monotonic()
        if (now - last_emit >= 0.12) or (reward >= 33.0):
            pt = ConvergencePoint(
                iteration=iteration,
                elapsed_sec=round(now - t_start, 3),
                best_cost=round(best_eval.total_cost, 2),
                current_cost=round(cur_eval.total_cost, 2),
                temperature=round(temp, 2),
            )
            convergence.append(pt)
            if progress_cb is not None:
                progress_cb(pt)
            last_emit = now

    final_pt = ConvergencePoint(
        iteration=iteration,
        elapsed_sec=round(time.monotonic() - t_start, 3),
        best_cost=round(best_eval.total_cost, 2),
        current_cost=round(cur_eval.total_cost, 2),
        temperature=round(temp, 2),
    )
    if not convergence or convergence[-1].iteration != iteration:
        convergence.append(final_pt)
        if progress_cb is not None:
            progress_cb(final_pt)

    op_stats = [
        OperatorStats(
            name=destroy_ops[i][0],
            kind="destroy",
            weight=round(d_weights[i], 3),
            uses=d_uses[i],
            improvements=d_imps[i],
        )
        for i in range(len(destroy_ops))
    ] + [
        OperatorStats(
            name=repair_names[i],
            kind="repair",
            weight=round(r_weights[i], 3),
            uses=r_uses[i],
            improvements=r_imps[i],
        )
        for i in range(len(repair_names))
    ]

    return ALNSRunOutput(
        best_sequences=best_seq,
        best_eval=best_eval,
        iterations=iteration,
        convergence=convergence,
        operator_stats=op_stats,
        workers_used=1,
    )


def _worker_entrypoint(
    args: tuple[
        CompiledProblem,
        SolverMethod,
        float,
        int,
        list[float] | None,
        list[float] | None,
    ],
) -> ALNSRunOutput:
    """Top-level picklable entrypoint for ProcessPoolExecutor multi-start workers."""
    problem, init_method, time_limit_sec, seed, neural_prios, neural_risks = args
    return _single_worker_alns(
        problem,
        init_method,
        time_limit_sec,
        seed,
        neural_priorities=neural_prios,
        neural_risks=neural_risks,
        progress_cb=None,
    )


def _rust_polish_sequences(
    problem: CompiledProblem,
    sequences: list[list[int]],
    best_eval: SolutionEval,
    seed: int = 42,
) -> tuple[list[list[int]], SolutionEval]:
    """Optionally polish single-machine sequences using GIL-free Rust Simulated Annealing."""
    if problem.has_precedence or problem.num_materials > 0:
        return sequences, best_eval
    try:
        from app.engine.native_core import RUST_AVAILABLE, native_annealing_sequence

        if not RUST_AVAILABLE:
            return sequences, best_eval
    except Exception:
        return sequences, best_eval

    n_fam = problem.num_families
    flat_s_min = [float(problem.setup_min[i][j]) for i in range(n_fam) for j in range(n_fam)]
    flat_s_cost = [float(problem.setup_cost[i][j]) for i in range(n_fam) for j in range(n_fam)]

    cand_seqs = [list(s) for s in sequences]
    changed = False
    for m_idx, seq in enumerate(cand_seqs):
        if len(seq) < 3 or problem.mach_blackouts[m_idx]:
            continue
        k = len(seq)
        local_init = list(range(k))
        polished_local, _ = native_annealing_sequence(
            local_init,
            avail_from=float(problem.mach_avail_from[m_idx]),
            init_fam=int(problem.mach_init_family_idx[m_idx]),
            hourly_cost=float(problem.mach_hourly_cost[m_idx]),
            ot_thresh=float(problem.mach_overtime_thresh[m_idx]),
            ot_cost_hr=float(problem.mach_overtime_cost_hr[m_idx]),
            n_fam=n_fam,
            setup_min=flat_s_min,
            setup_cost=flat_s_cost,
            job_fam=[int(problem.job_family_idx[j]) for j in seq],
            job_rel=[float(problem.job_release[j]) for j in seq],
            job_due=[float(problem.job_due[j]) for j in seq],
            job_wt=[float(problem.job_weight[j]) for j in seq],
            job_proc=[float(problem.job_proc_time[j][m_idx]) for j in seq],
            iterations=1500,
            seed=seed + m_idx,
        )
        new_seq = [seq[idx] for idx in polished_local]
        if new_seq != seq:
            cand_seqs[m_idx] = new_seq
            changed = True

    if not changed:
        return sequences, best_eval
    cand_eval = evaluate_solution(problem, cand_seqs)
    if cand_eval.total_cost + 1e-6 < best_eval.total_cost:
        return cand_seqs, cand_eval
    return sequences, best_eval


def run_optimization(
    problem: CompiledProblem,
    *,
    method: SolverMethod = SolverMethod.NEURO_ALNS,
    time_limit_sec: float = 3.0,
    workers: int = 2,
    seed: int = 42,
    neural_priorities: list[float] | None = None,
    neural_risks: list[float] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> ALNSRunOutput:
    """Run either a single baseline heuristic or multi-start parallel ALNS / Neuro-ALNS."""
    if method in (
        SolverMethod.EDD,
        SolverMethod.SPT,
        SolverMethod.WSPT,
        SolverMethod.ATCS,
        SolverMethod.MIN_SETUP,
    ):
        t0 = time.monotonic()
        seq = solve_baseline(problem, method)
        ev = evaluate_solution(problem, seq)
        elapsed = round(time.monotonic() - t0, 4)
        pt = ConvergencePoint(
            iteration=1,
            elapsed_sec=elapsed,
            best_cost=round(ev.total_cost, 2),
            current_cost=round(ev.total_cost, 2),
            temperature=0.0,
        )
        if progress_cb is not None:
            progress_cb(pt)
        return ALNSRunOutput(
            best_sequences=seq,
            best_eval=ev,
            iterations=1,
            convergence=[pt],
            operator_stats=[],
            workers_used=1,
        )

    effective_prios = neural_priorities if method == SolverMethod.NEURO_ALNS else None
    effective_risks = neural_risks if method == SolverMethod.NEURO_ALNS else None

    # Use multi-core ProcessPoolExecutor when workers > 1, budget justifies spawn, and __main__ is file-backed
    main_has_file = bool(getattr(sys.modules.get("__main__"), "__file__", None))
    use_parallel = workers > 1 and time_limit_sec >= 0.7 and problem.num_jobs >= 8 and main_has_file
    if not use_parallel:
        out = _single_worker_alns(
            problem,
            method,
            time_limit_sec,
            seed,
            neural_priorities=effective_prios,
            neural_risks=effective_risks,
            progress_cb=progress_cb,
        )
        p_seqs, p_eval = _rust_polish_sequences(problem, out.best_sequences, out.best_eval, seed)
        return ALNSRunOutput(
            best_sequences=p_seqs,
            best_eval=p_eval,
            iterations=out.iterations,
            convergence=out.convergence,
            operator_stats=out.operator_stats,
            workers_used=out.workers_used,
        )

    init_pool = [
        method,
        SolverMethod.ATCS,
        SolverMethod.EDD,
        SolverMethod.MIN_SETUP,
        SolverMethod.WSPT,
        SolverMethod.SPT,
    ]
    worker_args = [
        (
            problem,
            init_pool[w % len(init_pool)],
            time_limit_sec,
            seed + w * 101,
            effective_prios,
            effective_risks,
        )
        for w in range(1, workers)
    ]

    with ProcessPoolExecutor(max_workers=workers - 1) as pool:
        futures = [pool.submit(_worker_entrypoint, arg) for arg in worker_args]
        # Primary worker runs in current process so live SSE progress_cb streams smoothly
        lead_out = _single_worker_alns(
            problem,
            method,
            time_limit_sec,
            seed,
            neural_priorities=effective_prios,
            neural_risks=effective_risks,
            progress_cb=progress_cb,
        )
        all_outs = [lead_out] + [fut.result() for fut in futures]

    champion = min(all_outs, key=lambda o: o.best_eval.total_cost)
    p_seqs, p_eval = _rust_polish_sequences(
        problem, champion.best_sequences, champion.best_eval, seed
    )
    total_iters = sum(o.iterations for o in all_outs)
    return ALNSRunOutput(
        best_sequences=p_seqs,
        best_eval=p_eval,
        iterations=total_iters,
        convergence=lead_out.convergence,
        operator_stats=champion.operator_stats,
        workers_used=workers,
    )
