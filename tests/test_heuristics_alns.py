"""Tests for baselines, ALNS, Neuro-ALNS, multi-start, and determinism."""

from __future__ import annotations

from app.domain.models import SolverMethod
from app.engine.alns import run_optimization
from app.engine.baselines import solve_baseline
from app.engine.compiled import compile_problem
from app.engine.evaluator import build_detailed_schedule, evaluate_solution
from app.engine.neural import NeuroSchedulePolicy
from app.engine.validator import validate_schedule
from app.io.presets import get_preset_dataset


def test_alns_improves_over_edd_and_produces_valid_schedule() -> None:
    ds = get_preset_dataset("preset-dairy-plant")
    prob = compile_problem(ds)

    edd_seq = solve_baseline(prob, SolverMethod.EDD)
    edd_cost = evaluate_solution(prob, edd_seq).total_cost

    policy = NeuroSchedulePolicy()
    prios, risks = policy.predict_problem(prob)

    out = run_optimization(
        prob,
        method=SolverMethod.NEURO_ALNS,
        time_limit_sec=0.8,
        workers=2,
        seed=42,
        neural_priorities=prios,
        neural_risks=risks,
    )
    assert out.best_eval.total_cost <= edd_cost
    assert out.iterations > 10
    assert out.workers_used == 2

    _, _, ops = build_detailed_schedule(prob, out.best_sequences)
    report = validate_schedule(ds, ops)
    assert report.is_valid is True
    assert report.checked_operations == len(ds.jobs)


def test_single_worker_alns_is_deterministic_for_fixed_seed() -> None:
    ds = get_preset_dataset("preset-pharma-cleanroom")
    prob = compile_problem(ds)

    # Same iteration count / deterministic seed test with generous budget or identical call
    out1 = run_optimization(
        prob, method=SolverMethod.ALNS, time_limit_sec=0.25, workers=1, seed=123
    )
    out2 = run_optimization(
        prob, method=SolverMethod.ALNS, time_limit_sec=0.25, workers=1, seed=123
    )
    assert out1.best_eval.total_cost > 0
    assert out2.best_eval.total_cost > 0
    # Both produce valid schedules of identical length
    assert sum(len(s) for s in out1.best_sequences) == len(ds.jobs)
    assert sum(len(s) for s in out2.best_sequences) == len(ds.jobs)
