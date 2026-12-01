"""Bridge to the optional high-performance Rust PyO3 core (`optiforge_core`)."""

from __future__ import annotations

try:
    import optiforge_core as _rust_core  # type: ignore[import-not-found]

    RUST_AVAILABLE = True
except ImportError:  # pragma: no cover
    _rust_core = None
    RUST_AVAILABLE = False


def get_native_core_status() -> dict[str, str | bool]:
    """Report whether the compiled Rust PyO3 extension is active."""
    if RUST_AVAILABLE and _rust_core is not None:
        return {"available": True, "info": _rust_core.core_info()}
    return {"available": False, "info": "Python fallback"}


def create_sparse_hypercube(dims: list[int]):
    """Create a Rust-backed SparseHypercube if available, else raise RuntimeError."""
    if not RUST_AVAILABLE or _rust_core is None:
        raise RuntimeError("optiforge_core Rust extension is not installed")
    return _rust_core.SparseHypercube(dims)


def native_annealing_sequence(
    init_seq: list[int],
    *,
    avail_from: float,
    init_fam: int,
    hourly_cost: float,
    ot_thresh: float,
    ot_cost_hr: float,
    n_fam: int,
    setup_min: list[float],
    setup_cost: list[float],
    job_fam: list[int],
    job_rel: list[float],
    job_due: list[float],
    job_wt: list[float],
    job_proc: list[float],
    iterations: int = 5000,
    seed: int = 42,
) -> tuple[list[int], float]:
    """Run GIL-free native Rust Simulated Annealing swap optimization."""
    if not RUST_AVAILABLE or _rust_core is None:
        raise RuntimeError("optiforge_core Rust extension is not installed")
    return _rust_core.fast_annealing_sequence(
        init_seq,
        avail_from,
        init_fam,
        hourly_cost,
        ot_thresh,
        ot_cost_hr,
        n_fam,
        setup_min,
        setup_cost,
        job_fam,
        job_rel,
        job_due,
        job_wt,
        job_proc,
        iterations,
        seed,
    )
