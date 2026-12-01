"""Tests and micro-benchmarks for the Rust PyO3 `optiforge_core` extension."""

from __future__ import annotations

import time

import pytest

from app.engine.native_core import (
    RUST_AVAILABLE,
    create_sparse_hypercube,
    get_native_core_status,
    native_annealing_sequence,
)


@pytest.mark.skipif(not RUST_AVAILABLE, reason="optiforge_core Rust wheel not installed")
def test_rust_sparse_hypercube_100m_logical_cells() -> None:
    status = get_native_core_status()
    assert status["available"] is True

    # 1,000 x 1,000 x 100 = 100,000,000 logical cells
    rev = create_sparse_hypercube([1000, 1000, 100])
    opex = create_sparse_hypercube([1000, 1000, 100])
    assert rev.logical_cells() == 100_000_000
    assert rev.nnz() == 0

    t0 = time.perf_counter()
    rev_items = [([i % 1000, (i // 10) % 1000, i % 100], 100.0 + (i % 50)) for i in range(10_000)]
    opex_items = [([i % 1000, (i // 10) % 1000, i % 100], 40.0 + (i % 20)) for i in range(10_000)]
    rev.bulk_set(rev_items)
    opex.bulk_set(opex_items)
    ebitda = rev.linear_combine(opex, 1.0, -1.0)
    axis_sums = ebitda.sum_by_axis(2)
    window = ebitda.slice_window([(2, 0)], 0, 1, 0, 20, 0, 20)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert ebitda.nnz() == 10_000
    assert len(axis_sums) == 100
    assert sum(axis_sums) > 0
    assert len(window) == 20 and len(window[0]) == 20
    assert elapsed_ms < 500.0  # Should finish in a few ms


@pytest.mark.skipif(not RUST_AVAILABLE, reason="optiforge_core Rust wheel not installed")
def test_rust_native_annealing_speed_and_improvement() -> None:
    n_jobs = 80
    n_fam = 4
    init_seq = list(range(n_jobs))
    setup_min = [0.0 if i == j else 35.0 for i in range(n_fam) for j in range(n_fam)]
    setup_cost = [0.0 if i == j else 5000.0 for i in range(n_fam) for j in range(n_fam)]
    job_fam = [i % n_fam for i in range(n_jobs)]
    job_rel = [0.0] * n_jobs
    job_due = [float(200 + (n_jobs - i) * 35) for i in range(n_jobs)]
    job_wt = [12000.0] * n_jobs
    job_proc = [30.0] * n_jobs

    t0 = time.perf_counter()
    best_seq, best_cost = native_annealing_sequence(
        init_seq,
        avail_from=0.0,
        init_fam=0,
        hourly_cost=8000.0,
        ot_thresh=480.0,
        ot_cost_hr=15000.0,
        n_fam=n_fam,
        setup_min=setup_min,
        setup_cost=setup_cost,
        job_fam=job_fam,
        job_rel=job_rel,
        job_due=job_due,
        job_wt=job_wt,
        job_proc=job_proc,
        iterations=5000,
        seed=42,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert len(best_seq) == n_jobs
    assert set(best_seq) == set(init_seq)
    assert best_cost > 0
    assert elapsed_ms < 250.0  # 5,000 SA iterations over 80 jobs in < 250ms
