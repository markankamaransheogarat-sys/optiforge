"""Tests for NeuroSchedule MLP backprop accuracy, AdamW training, and .npz persistence."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from app.engine.compiled import compile_problem
from app.engine.neural import (
    NUM_FEATURES,
    NeuroSchedulePolicy,
    extract_job_features,
    train_neural_policy,
)
from app.io.presets import get_preset_dataset


def test_analytical_gradients_match_finite_differences() -> None:
    """Verify every weight matrix & bias gradient matches central finite differences."""
    rng = np.random.default_rng(7)
    policy = NeuroSchedulePolicy(hidden_dim=12, seed=7)
    x = rng.normal(0.0, 1.0, size=(6, NUM_FEATURES))
    y_prio = rng.uniform(0.0, 1.0, size=(6,))
    y_late = rng.integers(0, 2, size=(6,)).astype(np.float64)

    _, grads = policy.compute_loss_and_grads(x, y_prio, y_late)
    eps = 1e-6

    for name, arr in policy.params.items():
        flat = arr.reshape(-1)
        g_flat = grads[name].reshape(-1)
        for idx in range(min(len(flat), 15)):
            orig = flat[idx]
            flat[idx] = orig + eps
            loss_plus, _ = policy.compute_loss_and_grads(x, y_prio, y_late)
            flat[idx] = orig - eps
            loss_minus, _ = policy.compute_loss_and_grads(x, y_prio, y_late)
            flat[idx] = orig
            num_grad = (loss_plus - loss_minus) / (2.0 * eps)
            assert abs(num_grad - g_flat[idx]) < 1e-5, f"Grad mismatch in {name}[{idx}]"


def test_training_reduces_loss_and_persists_weights(tmp_path: Path) -> None:
    weights_file = tmp_path / "policy.npz"
    policy = NeuroSchedulePolicy()
    summary = train_neural_policy(
        policy,
        num_instances=6,
        epochs=35,
        save_path=weights_file,
        seed=99,
    )
    assert summary.final_loss < summary.initial_loss
    assert weights_file.exists()

    reloaded = NeuroSchedulePolicy.load_or_create(weights_file)
    ds = get_preset_dataset("preset-dairy-plant")
    prob = compile_problem(ds)
    feats = extract_job_features(prob)
    assert feats.shape == (len(ds.jobs), NUM_FEATURES)
    p1, r1 = policy.predict_problem(prob)
    p2, r2 = reloaded.predict_problem(prob)
    assert np.allclose(p1, p2)
    assert np.allclose(r1, r2)
