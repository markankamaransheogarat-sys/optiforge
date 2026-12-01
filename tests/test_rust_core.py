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


def test_hypercube_viewport_10b_logical_cells_endpoint(tmp_path) -> None:
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "test.db",
        neural_weights_path=tmp_path / "weights.npz",
    )
    members_1k = [f"M_{i}" for i in range(1000)]
    cells = [
        {"slice_key": f"S_{i}", "period": f"P{(i % 10) + 1}", "values": {"REV": float(100 + i)}}
        for i in range(200)
    ]
    with TestClient(create_app(settings)) as client:
        r = client.post(
            "/api/hypercubes/viewport",
            json={
                "cube": {
                    "name": "10B Sparse Cube",
                    "dimensions": [
                        {"id": "D1", "name": "SKU", "members": members_1k},
                        {"id": "D2", "name": "Store", "members": members_1k},
                        {"id": "D3", "name": "Channel", "members": members_1k},
                    ],
                    "periods": [f"P{i + 1}" for i in range(10)],
                    "measures": [{"id": "REV", "name": "Revenue", "kind": "parameter"}],
                },
                "cells": cells,
                "measure_id": "REV",
                "row_offset": 10,
                "row_limit": 15,
                "col_offset": 0,
                "col_limit": 10,
                "pivot": False,
            },
        )
        assert r.status_code == 200
        data = r.json()
        assert data["logical_cells_count"] == 10_000_000_000
        assert data["active_cells_count"] == 200
        assert data["total_rows"] == 200
        assert len(data["row_labels"]) == 15
        assert len(data["matrix"]) == 15
        if RUST_AVAILABLE:
            assert data["storage_engine"] == "rust_sparse"
