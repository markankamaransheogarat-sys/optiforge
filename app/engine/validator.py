"""Zero-trust independent hard-constraint schedule auditor."""

from __future__ import annotations

from collections import defaultdict

from app.domain.models import (
    ProblemDataset,
    ScheduledOperation,
    ValidationIssue,
    ValidationReport,
)


def validate_schedule(
    dataset: ProblemDataset,
    operations: list[ScheduledOperation],
) -> ValidationReport:
    """Independently verify every hard constraint without trusting solver internals."""
    issues: list[ValidationIssue] = []

    machine_map = {m.id: m for m in dataset.machines}
    job_map = {j.id: j for j in dataset.jobs}
    material_map = {mat.id: mat for mat in dataset.materials}
    setup_lookup = {
        (r.from_family.strip() or "GENERAL", r.to_family.strip() or "GENERAL"): r.setup_min
        for r in dataset.setup_rules
    }

    # 1. Completeness & uniqueness: every job scheduled exactly once
    seen_jobs: dict[str, int] = defaultdict(int)
    for op in operations:
        seen_jobs[op.job_id] += 1

    for job_id in job_map:
        count = seen_jobs.get(job_id, 0)
        if count == 0:
            issues.append(
                ValidationIssue(
                    severity="error",
                    constraint="job_completeness",
                    message=f"Job '{job_id}' is missing from schedule",
                    job_id=job_id,
                )
            )
        elif count > 1:
            issues.append(
                ValidationIssue(
                    severity="error",
                    constraint="job_uniqueness",
                    message=f"Job '{job_id}' was scheduled {count} times",
                    job_id=job_id,
                )
            )

    for op in operations:
        if op.job_id not in job_map:
            issues.append(
                ValidationIssue(
                    severity="error",
                    constraint="unknown_job",
                    message=f"Operation references unknown job '{op.job_id}'",
                    job_id=op.job_id,
                )
            )
        if op.machine_id not in machine_map:
            issues.append(
                ValidationIssue(
                    severity="error",
                    constraint="unknown_machine",
                    message=f"Operation references unknown machine '{op.machine_id}'",
                    job_id=op.job_id,
                    machine_id=op.machine_id,
                )
            )

    # 2. Per-machine non-overlap, eligibility, release, maintenance, setup integrity
    ops_by_machine: dict[str, list[ScheduledOperation]] = defaultdict(list)
    for op in operations:
        ops_by_machine[op.machine_id].append(op)

    for m_id, m_ops in ops_by_machine.items():
        machine = machine_map.get(m_id)
        if machine is None:
            continue
        m_ops.sort(key=lambda o: (o.position, o.start_min))
        prev_end = machine.available_from_min
        prev_fam = machine.initial_family.strip() or "GENERAL"

        for op in m_ops:
            job = job_map.get(op.job_id)
            if job is None:
                continue

            if job.allowed_machines and m_id not in job.allowed_machines:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        constraint="machine_eligibility",
                        message=f"Job '{op.job_id}' assigned to ineligible machine '{m_id}'",
                        job_id=op.job_id,
                        machine_id=m_id,
                    )
                )

            if op.start_min + 1e-4 < job.release_min:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        constraint="release_time",
                        message=(
                            f"Job '{op.job_id}' starts at {op.start_min:.2f} before "
                            f"release_min {job.release_min:.2f}"
                        ),
                        job_id=op.job_id,
                        machine_id=m_id,
                    )
                )

            if op.setup_start_min + 1e-4 < prev_end:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        constraint="machine_overlap",
                        message=(
                            f"Job '{op.job_id}' setup starts at {op.setup_start_min:.2f} "
                            f"before previous job finished at {prev_end:.2f} on '{m_id}'"
                        ),
                        job_id=op.job_id,
                        machine_id=m_id,
                    )
                )

            job_fam = job.family.strip() or "GENERAL"
            expected_setup = (
                0.0
                if prev_fam == job_fam
                else setup_lookup.get((prev_fam, job_fam), dataset.default_setup_min)
            )
            if op.setup_min + 1e-3 < expected_setup:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        constraint="setup_duration",
                        message=(
                            f"Job '{op.job_id}' setup {op.setup_min:.2f} < expected "
                            f"{expected_setup:.2f} ({prev_fam} -> {job_fam})"
                        ),
                        job_id=op.job_id,
                        machine_id=m_id,
                    )
                )

            if (
                machine.maintenance_start_min is not None
                and machine.maintenance_end_min is not None
                and op.setup_start_min < machine.maintenance_end_min - 1e-4
                and op.end_min > machine.maintenance_start_min + 1e-4
            ):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        constraint="maintenance_window",
                        message=(
                            f"Job '{op.job_id}' [{op.setup_start_min:.1f}, {op.end_min:.1f}] "
                            f"overlaps maintenance [{machine.maintenance_start_min:.1f}, "
                            f"{machine.maintenance_end_min:.1f}] on '{m_id}'"
                        ),
                        job_id=op.job_id,
                        machine_id=m_id,
                    )
                )

            prev_end = op.end_min
            prev_fam = job_fam

    # 2b. Precedence DAG check (predecessor must finish before successor starts)
    op_by_job = {op.job_id: op for op in operations}
    for job_id, job in job_map.items():
        cur_op = op_by_job.get(job_id)
        if cur_op is None:
            continue
        for pid in job.predecessor_ids:
            pred_op = op_by_job.get(pid)
            if pred_op is not None and cur_op.start_min + 1e-4 < pred_op.end_min:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        constraint="precedence",
                        message=(
                            f"Заказ '{job_id}' стартует в {cur_op.start_min:.1f}м раньше "
                            f"окончания предшественника '{pid}' ({pred_op.end_min:.1f}м)"
                        ),
                        job_id=job_id,
                        machine_id=cur_op.machine_id,
                    )
                )

    # 3. Material stock balance check across time
    if material_map:
        events: list[tuple[float, str, float, str | None]] = []
        for mat in material_map.values():
            if mat.replenishment_min is not None and mat.replenishment_qty > 0:
                events.append((mat.replenishment_min, mat.id, mat.replenishment_qty, None))
        for op in operations:
            if op.material_id and op.material_qty > 0:
                events.append((op.start_min, op.material_id, -op.material_qty, op.job_id))
        events.sort(key=lambda ev: (ev[0], -ev[2]))
        stocks = {mid: mat.initial_stock for mid, mat in material_map.items()}
        for t_min, mat_id, delta, j_id in events:
            if mat_id not in stocks:
                continue
            stocks[mat_id] += delta
            if stocks[mat_id] < -1e-6:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        constraint="material_stockout",
                        message=(
                            f"Material '{mat_id}' short by {-stocks[mat_id]:.2f} units at "
                            f"t={t_min:.1f} min (job '{j_id}')"
                        ),
                        job_id=j_id,
                    )
                )
                stocks[mat_id] = 0.0

    has_errors = any(issue.severity == "error" for issue in issues)
    return ValidationReport(
        is_valid=not has_errors,
        checked_operations=len(operations),
        checked_machines=len(dataset.machines),
        checked_materials=len(dataset.materials),
        issues=issues,
    )
