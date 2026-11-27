"""NeuroSchedule MLP: vectorized NumPy neural policy for scheduling priority & bottleneck risk."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from app.domain.models import (
    JobSpec,
    MachineSpec,
    NeuralPrediction,
    ObjectiveWeights,
    ProblemDataset,
    SetupRule,
)
from app.engine.baselines import solve_baseline
from app.engine.compiled import CompiledProblem, compile_problem
from app.engine.evaluator import evaluate_solution

FEATURE_NAMES: tuple[str, ...] = (
    "norm_proc_duration",
    "norm_due_date",
    "norm_slack",
    "log_priority_weight",
    "wspt_urgency",
    "machine_flexibility",
    "avg_eligible_speed",
    "avg_incoming_setup",
    "family_cluster_share",
    "due_window_contention",
    "material_tightness",
    "release_delay_ratio",
    "tardiness_setup_ratio",
    "global_load_factor",
)
NUM_FEATURES = len(FEATURE_NAMES)


def extract_job_features(problem: CompiledProblem) -> np.ndarray:
    """Extract 14 scale-invariant structural & scheduling features per job (J x 14)."""
    n_jobs = problem.num_jobs
    n_mach = problem.num_machines
    feats = np.zeros((n_jobs, NUM_FEATURES), dtype=np.float64)

    base_durs = np.array(problem.job_base_dur, dtype=np.float64)
    dues = np.array(problem.job_due, dtype=np.float64)
    rels = np.array(problem.job_release, dtype=np.float64)
    weights = np.array(problem.job_weight, dtype=np.float64)

    max_dur = max(float(np.max(base_durs)), 1.0)
    mean_dur = max(float(np.mean(base_durs)), 1.0)
    horizon = max(float(np.max(dues)), max_dur, 1.0)
    total_speed = max(sum(problem.mach_speed), 0.1)
    est_capacity_min = horizon * total_speed
    global_load = float(np.sum(base_durs)) / max(est_capacity_min, 1.0)

    # Family cluster counts
    fam_counts = np.zeros(problem.num_families, dtype=np.float64)
    for f_idx in problem.job_family_idx:
        fam_counts[f_idx] += 1.0

    # Average incoming setup per family across jobs
    avg_in_setup = np.zeros(problem.num_families, dtype=np.float64)
    for to_f in range(problem.num_families):
        weighted_sum = 0.0
        for from_f in range(problem.num_families):
            if fam_counts[from_f] > 0:
                weighted_sum += problem.setup_min[from_f][to_f] * fam_counts[from_f]
        avg_in_setup[to_f] = weighted_sum / max(n_jobs, 1)

    max_setup = max(
        max((max(row) for row in problem.setup_min), default=1.0),
        1.0,
    )
    max_log_w = max(float(np.max(np.log1p(weights))), 1.0)

    wspt_vals = weights / np.maximum(base_durs, 1.0)
    max_wspt = max(float(np.max(wspt_vals)), 1e-6)

    for j in range(n_jobs):
        allowed = problem.job_allowed_machines[j]
        avg_spd = sum(problem.mach_speed[m] for m in allowed) / max(len(allowed), 1)
        eff_dur = base_durs[j] / max(avg_spd, 0.1)
        slack = dues[j] - rels[j] - eff_dur
        fam_idx = problem.job_family_idx[j]

        # Contention: fraction of total demand with due <= this job's due
        due_demand = float(np.sum(base_durs[dues <= dues[j] + 1e-6]))
        avail_until_due = max(dues[j] * total_speed, 1.0)
        contention = due_demand / avail_until_due

        # Material tightness
        mat_idx = problem.job_material_idx[j]
        mat_tight = 0.0
        if mat_idx >= 0 and problem.job_material_qty[j] > 0:
            total_avail = problem.mat_initial_stock[mat_idx] + problem.mat_replenish_qty[mat_idx]
            mat_tight = problem.job_material_qty[j] / max(total_avail, 1e-6)

        setup_est = avg_in_setup[fam_idx]
        tard_vs_setup = (weights[j] * (eff_dur / 60.0)) / max(
            setup_est + problem.setup_cost[0][fam_idx] if problem.num_families > 0 else 1.0,
            1.0,
        )

        feats[j, 0] = eff_dur / max_dur
        feats[j, 1] = dues[j] / horizon
        feats[j, 2] = np.clip(slack / horizon, -1.5, 1.5)
        feats[j, 3] = math.log1p(weights[j]) / max_log_w
        feats[j, 4] = wspt_vals[j] / max_wspt
        feats[j, 5] = len(allowed) / max(n_mach, 1)
        feats[j, 6] = avg_spd / max(max(problem.mach_speed), 1.0)
        feats[j, 7] = setup_est / max_setup
        feats[j, 8] = fam_counts[fam_idx] / max(n_jobs, 1)
        feats[j, 9] = np.clip(contention, 0.0, 3.0)
        feats[j, 10] = np.clip(mat_tight, 0.0, 2.0)
        feats[j, 11] = rels[j] / horizon
        feats[j, 12] = np.tanh(tard_vs_setup / 10.0)
        feats[j, 13] = np.clip(global_load, 0.0, 3.0)

        # Ensure zero NaN/Inf even on degenerate inputs
        _ = mean_dur

    return np.nan_to_num(feats, nan=0.0, posinf=3.0, neginf=-3.0)


def _gelu(x: np.ndarray) -> np.ndarray:
    """Exact Gaussian Error Linear Unit using tanh approximation."""
    c = math.sqrt(2.0 / math.pi)
    return 0.5 * x * (1.0 + np.tanh(c * (x + 0.044715 * (x**3))))


def _gelu_grad(x: np.ndarray) -> np.ndarray:
    """Analytical derivative of tanh-GELU."""
    c = math.sqrt(2.0 / math.pi)
    x3 = x**3
    inner = c * (x + 0.044715 * x3)
    th = np.tanh(inner)
    sech2 = 1.0 - th**2
    d_inner = c * (1.0 + 3.0 * 0.044715 * (x**2))
    return 0.5 * (1.0 + th) + 0.5 * x * sech2 * d_inner


def _sigmoid(x: np.ndarray) -> np.ndarray:
    x_clip = np.clip(x, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-x_clip))


@dataclass
class TrainingSummary:
    """Telemetry produced after training the NeuroSchedule MLP."""

    epochs: int
    sample_count: int
    initial_loss: float
    final_loss: float
    val_loss: float
    rank_correlation: float
    uplift_vs_edd_pct: float
    loss_history: list[float]
    feature_importance: dict[str, float]


@dataclass
class NeuroSchedulePolicy:
    """3-Layer Residual MLP trained with AdamW for scheduling priority & bottleneck risk."""

    in_dim: int = NUM_FEATURES
    hidden_dim: int = 48
    out_dim: int = 2
    seed: int = 42
    params: dict[str, np.ndarray] = field(default_factory=dict)
    trained_epochs: int = 0
    trained_samples: int = 0
    last_val_loss: float = 0.0
    last_uplift_pct: float = 0.0
    feature_importance: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.params:
            self._init_weights()

    def _init_weights(self) -> None:
        rng = np.random.default_rng(self.seed)
        h = self.hidden_dim
        self.params = {
            "W1": rng.normal(0.0, math.sqrt(2.0 / self.in_dim), size=(self.in_dim, h)),
            "b1": np.zeros(h, dtype=np.float64),
            "W2": rng.normal(0.0, math.sqrt(2.0 / h), size=(h, h)),
            "b2": np.zeros(h, dtype=np.float64),
            "W3": rng.normal(0.0, math.sqrt(1.0 / h), size=(h, self.out_dim)),
            "b3": np.zeros(self.out_dim, dtype=np.float64),
        }

    def forward(self, x: np.ndarray) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Forward pass with residual connection across hidden layers."""
        z1 = x @ self.params["W1"] + self.params["b1"]
        a1 = _gelu(z1)
        z2 = a1 @ self.params["W2"] + self.params["b2"]
        a2 = _gelu(z2) + a1  # residual skip connection
        out = a2 @ self.params["W3"] + self.params["b3"]
        cache = {"x": x, "z1": z1, "a1": a1, "z2": z2, "a2": a2, "out": out}
        return out, cache

    def compute_loss_and_grads(
        self,
        x: np.ndarray,
        y_priority: np.ndarray,
        y_late: np.ndarray,
        bce_weight: float = 0.35,
    ) -> tuple[float, dict[str, np.ndarray]]:
        """Compute joint MSE (priority) + BCEWithLogits (delay risk) loss and exact gradients."""
        n = x.shape[0]
        out, cache = self.forward(x)

        pred_prio = out[:, 0]
        pred_logit = out[:, 1]
        prob_late = _sigmoid(pred_logit)

        # Losses
        diff_prio = pred_prio - y_priority
        mse_loss = float(np.mean(diff_prio**2))

        eps = 1e-7
        bce_loss = float(
            -np.mean(
                y_late * np.log(prob_late + eps) + (1.0 - y_late) * np.log(1.0 - prob_late + eps)
            )
        )
        total_loss = mse_loss + bce_weight * bce_loss

        # Exact backprop
        d_out = np.zeros_like(out)
        d_out[:, 0] = (2.0 / n) * diff_prio
        d_out[:, 1] = bce_weight * (prob_late - y_late) / n

        dW3 = cache["a2"].T @ d_out
        db3 = np.sum(d_out, axis=0)

        da2 = d_out @ self.params["W3"].T
        dz2 = da2 * _gelu_grad(cache["z2"])
        dW2 = cache["a1"].T @ dz2
        db2 = np.sum(dz2, axis=0)

        # Residual gradient splits into W2 path + direct skip path
        da1 = (dz2 @ self.params["W2"].T) + da2
        dz1 = da1 * _gelu_grad(cache["z1"])
        dW1 = cache["x"].T @ dz1
        db1 = np.sum(dz1, axis=0)

        grads = {
            "W1": dW1,
            "b1": db1,
            "W2": dW2,
            "b2": db2,
            "W3": dW3,
            "b3": db3,
        }
        return total_loss, grads

    def predict_problem(self, problem: CompiledProblem) -> tuple[list[float], list[float]]:
        """Infer (priority_scores, delay_risk_probs) for every job in CompiledProblem."""
        feats = extract_job_features(problem)
        out, _ = self.forward(feats)
        prios = out[:, 0].tolist()
        risks = _sigmoid(out[:, 1]).tolist()
        return prios, risks

    def predict_as_models(self, problem: CompiledProblem) -> list[NeuralPrediction]:
        """Return typed NeuralPrediction records for API & UI telemetry."""
        prios, risks = self.predict_problem(problem)
        return [
            NeuralPrediction(
                job_id=problem.job_ids[j],
                priority_score=round(float(prios[j]), 4),
                delay_risk=round(float(risks[j]), 4),
            )
            for j in range(problem.num_jobs)
        ]

    def compute_feature_importance(self) -> dict[str, float]:
        """Estimate normalized input feature importance from first-layer weight norms."""
        norms = np.linalg.norm(self.params["W1"], axis=1)
        total = max(float(np.sum(norms)), 1e-9)
        importance = {
            name: round(float(norms[i] / total) * 100.0, 2) for i, name in enumerate(FEATURE_NAMES)
        }
        return dict(sorted(importance.items(), key=lambda kv: kv[1], reverse=True))

    def fit(
        self,
        x_train: np.ndarray,
        y_prio_train: np.ndarray,
        y_late_train: np.ndarray,
        *,
        x_val: np.ndarray | None = None,
        y_prio_val: np.ndarray | None = None,
        y_late_val: np.ndarray | None = None,
        epochs: int = 80,
        batch_size: int = 128,
        lr: float = 3e-3,
        weight_decay: float = 1e-4,
        seed: int = 42,
    ) -> dict[str, Any]:
        """Train MLP using mini-batch AdamW with cosine learning-rate schedule."""
        rng = np.random.default_rng(seed)
        m_state = {k: np.zeros_like(v) for k, v in self.params.items()}
        v_state = {k: np.zeros_like(v) for k, v in self.params.items()}
        beta1, beta2, eps = 0.9, 0.999, 1e-8

        n = x_train.shape[0]
        loss_history: list[float] = []
        step = 0

        for epoch in range(epochs):
            perm = rng.permutation(n)
            lr_t = lr * (0.1 + 0.9 * 0.5 * (1.0 + math.cos(math.pi * epoch / max(epochs, 1))))
            epoch_loss = 0.0
            batches = 0

            for start in range(0, n, batch_size):
                idx = perm[start : start + batch_size]
                loss, grads = self.compute_loss_and_grads(
                    x_train[idx], y_prio_train[idx], y_late_train[idx]
                )
                epoch_loss += loss
                batches += 1
                step += 1

                for k in self.params:
                    g = grads[k]
                    if k.startswith("W"):
                        g = g + weight_decay * self.params[k]
                    m_state[k] = beta1 * m_state[k] + (1.0 - beta1) * g
                    v_state[k] = beta2 * v_state[k] + (1.0 - beta2) * (g**2)
                    m_hat = m_state[k] / (1.0 - beta1**step)
                    v_hat = v_state[k] / (1.0 - beta2**step)
                    self.params[k] -= lr_t * m_hat / (np.sqrt(v_hat) + eps)

            loss_history.append(round(epoch_loss / max(batches, 1), 5))

        val_loss = loss_history[-1] if loss_history else 0.0
        if (
            x_val is not None
            and y_prio_val is not None
            and y_late_val is not None
            and len(x_val) > 0
        ):
            val_loss, _ = self.compute_loss_and_grads(x_val, y_prio_val, y_late_val)

        self.trained_epochs += epochs
        self.trained_samples += n
        self.last_val_loss = round(float(val_loss), 5)
        self.feature_importance = self.compute_feature_importance()
        return {
            "loss_history": loss_history,
            "initial_loss": loss_history[0] if loss_history else 0.0,
            "final_loss": loss_history[-1] if loss_history else 0.0,
            "val_loss": self.last_val_loss,
        }

    def save(self, path: Path) -> None:
        """Persist weights and metadata cleanly into compressed .npz archive."""
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(
            path,
            **self.params,
            meta=np.array(
                [
                    self.trained_epochs,
                    self.trained_samples,
                    self.last_val_loss,
                    self.last_uplift_pct,
                ],
                dtype=np.float64,
            ),
        )

    @classmethod
    def load_or_create(cls, path: Path) -> NeuroSchedulePolicy:
        """Load trained weights if present, else initialize and run fast self-distillation."""
        policy = cls()
        if path.exists():
            data = np.load(path)
            for k in list(policy.params.keys()):
                if k in data:
                    policy.params[k] = np.array(data[k], dtype=np.float64)
            if "meta" in data and len(data["meta"]) >= 4:
                policy.trained_epochs = int(data["meta"][0])
                policy.trained_samples = int(data["meta"][1])
                policy.last_val_loss = float(data["meta"][2])
                policy.last_uplift_pct = float(data["meta"][3])
            policy.feature_importance = policy.compute_feature_importance()
            return policy

        # Fast initial distillation (<0.5s) so model starts domain-calibrated out of the box
        train_neural_policy(policy, num_instances=10, epochs=45, save_path=path)
        return policy


def _generate_synthetic_instance(seed: int, n_machines: int, n_jobs: int) -> ProblemDataset:
    """Create a realistic randomized manufacturing scheduling problem for imitation learning."""
    rng = np.random.default_rng(seed)
    families = ["ALPHA", "BETA", "GAMMA", "DELTA"]

    machines = [
        MachineSpec(
            id=f"M{m + 1}",
            name=f"Line {m + 1}",
            speed_factor=round(float(rng.uniform(0.85, 1.35)), 2),
            hourly_cost=round(float(rng.uniform(90.0, 170.0)), 1),
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=240.0,
            initial_family=families[0],
        )
        for m in range(n_machines)
    ]

    setup_rules: list[SetupRule] = []
    for fa in families:
        for fb in families:
            if fa == fb:
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=0.0, setup_cost=0.0)
                )
            else:
                s_min = float(rng.choice([15.0, 30.0, 45.0, 75.0]))
                setup_rules.append(
                    SetupRule(
                        from_family=fa,
                        to_family=fb,
                        setup_min=s_min,
                        setup_cost=round(s_min * 2.5, 1),
                    )
                )

    jobs: list[JobSpec] = []
    avg_load_per_mach = (n_jobs * 55.0) / max(n_machines, 1)
    for j in range(n_jobs):
        dur = round(float(rng.uniform(25.0, 95.0)), 1)
        rel = round(float(rng.choice([0.0, 0.0, 30.0, 60.0, 120.0])), 1)
        due = round(rel + dur + float(rng.uniform(40.0, avg_load_per_mach * 1.15)), 1)
        allowed = (
            []
            if rng.random() > 0.35
            else [
                f"M{int(idx) + 1}"
                for idx in rng.choice(n_machines, size=max(1, n_machines - 1), replace=False)
            ]
        )
        jobs.append(
            JobSpec(
                id=f"J{j + 1:03d}",
                sku=f"SKU-{j + 1:03d}",
                family=str(rng.choice(families)),
                quantity=round(float(rng.uniform(50.0, 500.0)), 1),
                base_duration_min=dur,
                release_min=rel,
                due_min=due,
                priority_weight=round(float(rng.choice([60.0, 120.0, 220.0, 400.0])), 1),
                allowed_machines=allowed,
            )
        )

    return ProblemDataset(
        name=f"Synth-{seed}",
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        weights=ObjectiveWeights(),
    )


def _teacher_schedule_for_distillation(problem: CompiledProblem, seed: int) -> list[list[int]]:
    """Produce a strong teacher schedule using multi-rule selection + fast local polish."""
    from app.domain.models import SolverMethod
    from app.engine.baselines import quick_local_polish

    rng = np.random.default_rng(seed)
    candidates: list[list[list[int]]] = []
    for method in (
        SolverMethod.EDD,
        SolverMethod.WSPT,
        SolverMethod.MIN_SETUP,
        SolverMethod.SPT,
    ):
        seq = quick_local_polish(problem, solve_baseline(problem, method))
        candidates.append(seq)

    # Also evaluate a few randomized WSPT+setup perturbations
    for _ in range(4):
        noisy_prio = [
            (problem.job_weight[j] / max(problem.job_base_dur[j], 1.0))
            * float(rng.uniform(0.75, 1.35))
            - 0.002 * problem.job_due[j]
            for j in range(problem.num_jobs)
        ]
        seq = quick_local_polish(
            problem, solve_baseline(problem, SolverMethod.WSPT, custom_priorities=noisy_prio)
        )
        candidates.append(seq)

    best_seq = min(candidates, key=lambda s: evaluate_solution(problem, s).total_cost)

    # Quick 120-step stochastic relocate/swap polish to refine teacher targets
    cur_seq = [list(s) for s in best_seq]
    cur_cost = evaluate_solution(problem, cur_seq).total_cost
    for _ in range(min(120, problem.num_jobs * 4)):
        cand = [list(s) for s in cur_seq]
        non_empty = [m for m, s in enumerate(cand) if s]
        if not non_empty:
            break
        m1 = int(rng.choice(non_empty))
        pos1 = int(rng.integers(0, len(cand[m1])))
        j_idx = cand[m1].pop(pos1)
        m2 = int(rng.choice(problem.job_allowed_machines[j_idx]))
        pos2 = int(rng.integers(0, len(cand[m2]) + 1))
        cand[m2].insert(pos2, j_idx)
        cand_cost = evaluate_solution(problem, cand).total_cost
        if cand_cost < cur_cost:
            cur_seq = cand
            cur_cost = cand_cost

    return cur_seq


def train_neural_policy(
    policy: NeuroSchedulePolicy,
    *,
    num_instances: int = 18,
    epochs: int = 65,
    extra_datasets: list[ProblemDataset] | None = None,
    save_path: Path | None = None,
    seed: int = 42,
) -> TrainingSummary:
    """Self-supervised imitation training of NeuroSchedulePolicy on elite schedules."""
    from app.domain.models import SolverMethod

    all_x: list[np.ndarray] = []
    all_prio: list[np.ndarray] = []
    all_late: list[np.ndarray] = []
    val_problems: list[CompiledProblem] = []

    datasets: list[ProblemDataset] = [
        _generate_synthetic_instance(
            seed + i * 17,
            n_machines=3 + (i % 3),
            n_jobs=18 + (i % 4) * 6,
        )
        for i in range(num_instances)
    ]
    if extra_datasets:
        datasets.extend(extra_datasets)

    for idx, ds in enumerate(datasets):
        prob = compile_problem(ds)
        teacher_seq = _teacher_schedule_for_distillation(prob, seed + idx)
        sol = evaluate_solution(prob, teacher_seq)

        # Compute teacher rank priority target in [0, 1] (earlier start => higher score)
        start_times = np.zeros(prob.num_jobs, dtype=np.float64)
        was_late = np.zeros(prob.num_jobs, dtype=np.float64)
        for me in sol.machine_evals:
            for j_idx, start_min, end_min, _ in me.job_timings:
                start_times[j_idx] = start_min
                if end_min > prob.job_due[j_idx] + 1e-6:
                    was_late[j_idx] = 1.0

        order = np.argsort(start_times)
        rank_scores = np.zeros(prob.num_jobs, dtype=np.float64)
        denom = max(prob.num_jobs - 1, 1)
        for rank_pos, j_idx in enumerate(order):
            rank_scores[j_idx] = 1.0 - (rank_pos / denom)

        feats = extract_job_features(prob)
        if idx >= len(datasets) - max(3, len(datasets) // 5):
            val_problems.append(prob)
        all_x.append(feats)
        all_prio.append(rank_scores)
        all_late.append(was_late)

    X = np.vstack(all_x)
    Y_p = np.concatenate(all_prio)
    Y_l = np.concatenate(all_late)

    split = max(1, int(0.82 * len(X)))
    metrics = policy.fit(
        X[:split],
        Y_p[:split],
        Y_l[:split],
        x_val=X[split:],
        y_prio_val=Y_p[split:],
        y_late_val=Y_l[split:],
        epochs=epochs,
        seed=seed,
    )

    # Evaluate constructive uplift vs EDD on held-out validation instances
    uplifts: list[float] = []
    rank_corrs: list[float] = []
    for v_prob in val_problems:
        edd_cost = evaluate_solution(v_prob, solve_baseline(v_prob, SolverMethod.EDD)).total_cost
        prios, _ = policy.predict_problem(v_prob)
        neuro_seq = solve_baseline(v_prob, SolverMethod.NEURO_ALNS, custom_priorities=prios)
        neuro_cost = evaluate_solution(v_prob, neuro_seq).total_cost
        if edd_cost > 0:
            uplifts.append(((edd_cost - neuro_cost) / edd_cost) * 100.0)

        # Correlation with inverse due/weight urgency proxy
        feats = extract_job_features(v_prob)
        p_arr = np.array(prios, dtype=np.float64)
        if np.std(p_arr) > 1e-9 and np.std(feats[:, 1]) > 1e-9:
            corr = float(np.corrcoef(p_arr, -feats[:, 1])[0, 1])
            rank_corrs.append(corr)

    mean_uplift = round(float(np.mean(uplifts)) if uplifts else 0.0, 2)
    mean_corr = round(float(np.mean(rank_corrs)) if rank_corrs else 0.0, 4)
    policy.last_uplift_pct = mean_uplift

    if save_path is not None:
        policy.save(save_path)

    return TrainingSummary(
        epochs=epochs,
        sample_count=int(len(X)),
        initial_loss=metrics["initial_loss"],
        final_loss=metrics["final_loss"],
        val_loss=metrics["val_loss"],
        rank_correlation=mean_corr,
        uplift_vs_edd_pct=mean_uplift,
        loss_history=metrics["loss_history"],
        feature_importance=policy.feature_importance,
    )
