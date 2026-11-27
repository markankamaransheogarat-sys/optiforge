"""Tests for zero-trust hard-constraint schedule auditor."""

from __future__ import annotations

from app.domain.models import SolverMethod
from app.engine.baselines import solve_baseline
from app.engine.compiled import compile_problem
from app.engine.evaluator import build_detailed_schedule
from app.engine.validator import validate_schedule
from app.io.presets import get_preset_dataset


def test_validator_catches_injected_violations() -> None:
    ds = get_preset_dataset("preset-dairy-plant")
    prob = compile_problem(ds)
    seq = solve_baseline(prob, SolverMethod.EDD)
    _, _, ops = build_detailed_schedule(prob, seq)

    # Clean schedule passes
    assert validate_schedule(ds, ops).is_valid is True

    # 1. Inject machine overlap
    tampered = [op.model_copy(deep=True) for op in ops]
    same_m = [o for o in tampered if o.machine_id == tampered[0].machine_id]
    if len(same_m) >= 2:
        same_m[1].setup_start_min = same_m[0].start_min
        rep = validate_schedule(ds, tampered)
        assert rep.is_valid is False
        assert any(i.constraint == "machine_overlap" for i in rep.issues)

    # 2. Inject missing job
    rep_missing = validate_schedule(ds, ops[1:])
    assert rep_missing.is_valid is False
    assert any(i.constraint == "job_completeness" for i in rep_missing.issues)

    # 3. Inject ineligible machine for ОРЕХ_АЛЛЕРГЕН job
    nut_op = next(o for o in ops if o.family == "ОРЕХ_АЛЛЕРГЕН")
    bad_ops = [o.model_copy(deep=True) for o in ops]
    for o in bad_ops:
        if o.job_id == nut_op.job_id:
            o.machine_id = "ЛИНИЯ-А"
    rep_elig = validate_schedule(ds, bad_ops)
    assert rep_elig.is_valid is False
    assert any(i.constraint == "machine_eligibility" for i in rep_elig.issues)
