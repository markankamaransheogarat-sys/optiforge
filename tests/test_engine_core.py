"""Unit tests for problem compilation, timeline evaluation, maintenance & materials."""

from __future__ import annotations

import pytest

from app.domain.errors import DatasetValidationError
from app.domain.models import (
    JobSpec,
    MachineSpec,
    MaterialSpec,
    ObjectiveWeights,
    ProblemDataset,
    SetupRule,
)
from app.engine.compiled import compile_problem
from app.engine.evaluator import build_detailed_schedule, evaluate_solution


def test_compile_rejects_duplicate_and_unknown_refs() -> None:
    bad_dup = ProblemDataset(
        name="dup",
        machines=[MachineSpec(id="M1", name="L1"), MachineSpec(id="M1", name="L2")],
        jobs=[JobSpec(id="J1", sku="S1", base_duration_min=30, due_min=60)],
    )
    with pytest.raises(DatasetValidationError, match="Duplicate machine"):
        compile_problem(bad_dup)

    bad_ref = ProblemDataset(
        name="ref",
        machines=[MachineSpec(id="M1", name="L1")],
        jobs=[
            JobSpec(
                id="J1",
                sku="S1",
                base_duration_min=30,
                due_min=60,
                allowed_machines=["M99"],
            )
        ],
    )
    with pytest.raises(DatasetValidationError, match="unknown machine"):
        compile_problem(bad_ref)


def test_maintenance_window_and_sequence_setup_evaluated_accurately() -> None:
    ds = ProblemDataset(
        name="maint",
        machines=[
            MachineSpec(
                id="M1",
                name="Line 1",
                speed_factor=1.0,
                initial_family="A",
                maintenance_start_min=50.0,
                maintenance_end_min=100.0,
            )
        ],
        jobs=[
            JobSpec(id="J1", sku="S1", family="A", base_duration_min=40.0, due_min=100.0),
            JobSpec(id="J2", sku="S2", family="B", base_duration_min=30.0, due_min=120.0),
        ],
        setup_rules=[SetupRule(from_family="A", to_family="B", setup_min=20.0, setup_cost=50.0)],
    )
    prob = compile_problem(ds)
    kpis, _, ops = build_detailed_schedule(prob, [[0, 1]])

    assert ops[0].start_min == 0.0
    assert ops[0].end_min == 40.0
    # J2 setup (20m) + proc (30m) starting at 40m would end at 90m -> overlaps [50, 100),
    # so setup is deferred to 100m, proc starts at 120m, ends at 150m.
    assert ops[1].setup_start_min == 100.0
    assert ops[1].start_min == 120.0
    assert ops[1].end_min == 150.0
    assert ops[1].tardiness_min == 30.0
    assert kpis.late_jobs_count == 1


def test_material_balance_accounts_for_replenishment() -> None:
    ds = ProblemDataset(
        name="mat",
        machines=[MachineSpec(id="M1", name="Line 1", initial_family="A")],
        materials=[
            MaterialSpec(
                id="MILK",
                name="Milk",
                initial_stock=10.0,
                replenishment_min=50.0,
                replenishment_qty=15.0,
            )
        ],
        jobs=[
            JobSpec(
                id="J1",
                sku="S1",
                family="A",
                base_duration_min=40.0,
                due_min=100.0,
                material_id="MILK",
                material_qty=10.0,
            ),
            JobSpec(
                id="J2",
                sku="S2",
                family="A",
                base_duration_min=30.0,
                release_min=60.0,
                due_min=120.0,
                material_id="MILK",
                material_qty=12.0,
            ),
        ],
        weights=ObjectiveWeights(),
    )
    prob = compile_problem(ds)
    sol = evaluate_solution(prob, [[0, 1]])
    assert sol.material_shortage_units == 0.0

    # If J2 runs before replenishment at t=40 (release=0), shortage of 12 units occurs
    ds_short = ds.model_copy(
        update={
            "jobs": [
                ds.jobs[0],
                ds.jobs[1].model_copy(update={"release_min": 0.0}),
            ]
        }
    )
    prob_short = compile_problem(ds_short)
    sol_short = evaluate_solution(prob_short, [[0, 1]])
    assert sol_short.material_shortage_units == pytest.approx(12.0)
    assert sol_short.stockout_penalty > 0.0


def test_precedence_dag_enforced_and_cycles_rejected() -> None:
    # Stage 1 -> Stage 2 across 2 machines
    ds = ProblemDataset(
        name="dag",
        machines=[
            MachineSpec(id="MIX", name="Mixer"),
            MachineSpec(id="PACK", name="Packer"),
        ],
        jobs=[
            JobSpec(
                id="STAGE-1",
                sku="Mix",
                base_duration_min=50.0,
                due_min=100.0,
                allowed_machines=["MIX"],
            ),
            JobSpec(
                id="STAGE-2",
                sku="Pack",
                base_duration_min=30.0,
                due_min=120.0,
                allowed_machines=["PACK"],
                predecessor_ids=["STAGE-1"],
            ),
        ],
    )
    prob = compile_problem(ds)
    assert prob.has_precedence is True
    _, _, ops = build_detailed_schedule(prob, [[0], [1]])
    by_id = {op.job_id: op for op in ops}
    assert by_id["STAGE-2"].start_min >= by_id["STAGE-1"].end_min

    # Circular dependency rejected
    cyc = ds.model_copy(
        update={
            "jobs": [
                ds.jobs[0].model_copy(update={"predecessor_ids": ["STAGE-2"]}),
                ds.jobs[1],
            ]
        }
    )
    with pytest.raises(DatasetValidationError, match="Circular"):
        compile_problem(cyc)
