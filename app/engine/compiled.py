"""Flat integer-indexed problem representation for microsecond solver loops."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from app.domain.errors import DatasetValidationError, InfeasibleProblemError
from app.domain.models import ObjectiveWeights, ProblemDataset


@dataclass(frozen=True)
class CompiledProblem:
    """Immutable, cache-friendly representation of a scheduling problem.

    All IDs are mapped to contiguous integer indices so the ALNS solver and
    delta-evaluator operate strictly on flat lists and tuples without Pydantic
    or dictionary-key string hashing overhead in hot loops.
    """

    num_machines: int
    num_jobs: int
    num_families: int
    num_materials: int

    # String lookup tables (for reporting / feature extraction)
    machine_ids: tuple[str, ...]
    machine_names: tuple[str, ...]
    job_ids: tuple[str, ...]
    family_names: tuple[str, ...]
    material_ids: tuple[str, ...]

    # Machine attributes (length = num_machines)
    mach_speed: tuple[float, ...]
    mach_hourly_cost: tuple[float, ...]
    mach_overtime_thresh: tuple[float, ...]
    mach_overtime_cost_hr: tuple[float, ...]
    mach_avail_from: tuple[float, ...]
    mach_init_family_idx: tuple[int, ...]
    mach_maint_start: tuple[float, ...]  # -1.0 if none
    mach_maint_end: tuple[float, ...]  # -1.0 if none
    mach_blackouts: tuple[tuple[tuple[float, float], ...], ...]

    # Job attributes (length = num_jobs)
    job_family_idx: tuple[int, ...]
    job_base_dur: tuple[float, ...]
    job_release: tuple[float, ...]
    job_due: tuple[float, ...]
    job_weight: tuple[float, ...]
    job_allowed_machines: tuple[tuple[int, ...], ...]
    job_allowed_mask: tuple[tuple[bool, ...], ...]
    job_proc_time: tuple[tuple[float, ...], ...]  # [j][m], -1.0 if disallowed
    job_material_idx: tuple[int, ...]  # -1 if none
    job_material_qty: tuple[float, ...]
    job_bom: tuple[tuple[tuple[int, float], ...], ...]
    job_predecessors: tuple[tuple[int, ...], ...]
    job_successors: tuple[tuple[int, ...], ...]
    has_precedence: bool
    topo_order: tuple[int, ...]

    # Dense sequence-dependent setup matrices [from_fam][to_fam]
    setup_min: tuple[tuple[float, ...], ...]
    setup_cost: tuple[tuple[float, ...], ...]

    # Material profiles (length = num_materials)
    mat_initial_stock: tuple[float, ...]
    mat_replenish_min: tuple[float, ...]  # -1.0 if none
    mat_replenish_qty: tuple[float, ...]
    mat_shelf_life: tuple[float, ...]  # -1.0 if non-perishable
    mat_spoilage_cost: tuple[float, ...]
    mat_max_cap: tuple[float, ...]  # -1.0 if uncapped
    mat_holding_cost_hr: tuple[float, ...]

    weights: ObjectiveWeights
    source_dataset: ProblemDataset


def compile_problem(dataset: ProblemDataset) -> CompiledProblem:
    """Validate and compile a ProblemDataset into a flat CompiledProblem."""
    machine_id_to_idx: dict[str, int] = {}
    for idx, m in enumerate(dataset.machines):
        if m.id in machine_id_to_idx:
            raise DatasetValidationError(f"Duplicate machine id: '{m.id}'")
        machine_id_to_idx[m.id] = idx

    job_id_to_idx: dict[str, int] = {}
    for idx, j in enumerate(dataset.jobs):
        if j.id in job_id_to_idx:
            raise DatasetValidationError(f"Duplicate job id: '{j.id}'")
        job_id_to_idx[j.id] = idx

    material_id_to_idx: dict[str, int] = {}
    for idx, mat in enumerate(dataset.materials):
        if mat.id in material_id_to_idx:
            raise DatasetValidationError(f"Duplicate material id: '{mat.id}'")
        material_id_to_idx[mat.id] = idx

    # Collect all family names across machines, jobs, and setup rules
    family_to_idx: dict[str, int] = {}

    def _intern_family(name: str) -> int:
        key = name.strip() or "GENERAL"
        if key not in family_to_idx:
            family_to_idx[key] = len(family_to_idx)
        return family_to_idx[key]

    for m in dataset.machines:
        _intern_family(m.initial_family)
    for j in dataset.jobs:
        _intern_family(j.family)
    for r in dataset.setup_rules:
        _intern_family(r.from_family)
        _intern_family(r.to_family)

    num_machines = len(dataset.machines)
    num_jobs = len(dataset.jobs)
    num_families = len(family_to_idx)
    num_materials = len(dataset.materials)

    # Dense setup matrices initialized with same-family=0 and cross-family=default
    setup_min_mut = [
        [0.0 if a == b else dataset.default_setup_min for b in range(num_families)]
        for a in range(num_families)
    ]
    setup_cost_mut = [
        [0.0 if a == b else dataset.default_setup_cost for b in range(num_families)]
        for a in range(num_families)
    ]
    for rule in dataset.setup_rules:
        fa = family_to_idx[rule.from_family.strip() or "GENERAL"]
        fb = family_to_idx[rule.to_family.strip() or "GENERAL"]
        setup_min_mut[fa][fb] = rule.setup_min
        setup_cost_mut[fa][fb] = rule.setup_cost

    # Build job arrays & check eligibility / material references
    job_allowed_machines: list[tuple[int, ...]] = []
    job_allowed_mask: list[tuple[bool, ...]] = []
    job_proc_time: list[tuple[float, ...]] = []
    job_material_idx: list[int] = []
    job_material_qty: list[float] = []
    job_bom: list[tuple[tuple[int, float], ...]] = []
    job_family_idx: list[int] = []

    for j in dataset.jobs:
        fam_idx = family_to_idx[j.family.strip() or "GENERAL"]
        job_family_idx.append(fam_idx)

        if j.allowed_machines:
            allowed_indices: list[int] = []
            for mid in j.allowed_machines:
                if mid not in machine_id_to_idx:
                    raise DatasetValidationError(f"Job '{j.id}' references unknown machine '{mid}'")
                m_idx = machine_id_to_idx[mid]
                if m_idx not in allowed_indices:
                    allowed_indices.append(m_idx)
            if not allowed_indices:
                raise InfeasibleProblemError(f"Job '{j.id}' has zero eligible machines")
        else:
            allowed_indices = list(range(num_machines))

        allowed_set = set(allowed_indices)
        mask = tuple(m_idx in allowed_set for m_idx in range(num_machines))
        proc_row = tuple(
            round(j.base_duration_min / dataset.machines[m_idx].speed_factor, 4)
            if mask[m_idx]
            else -1.0
            for m_idx in range(num_machines)
        )
        job_allowed_machines.append(tuple(allowed_indices))
        job_allowed_mask.append(mask)
        job_proc_time.append(proc_row)

        bom_acc: dict[int, float] = {}
        if j.material_id:
            if j.material_id not in material_id_to_idx:
                raise DatasetValidationError(
                    f"Job '{j.id}' references unknown material '{j.material_id}'"
                )
            midx = material_id_to_idx[j.material_id]
            job_material_idx.append(midx)
            job_material_qty.append(j.material_qty)
            if j.material_qty > 0:
                bom_acc[midx] = bom_acc.get(midx, 0.0) + j.material_qty
        else:
            job_material_idx.append(-1)
            job_material_qty.append(0.0)

        for req_item in j.bom_items:
            if req_item.material_id not in material_id_to_idx:
                raise DatasetValidationError(
                    f"Job '{j.id}' BOM references unknown material '{req_item.material_id}'"
                )
            midx = material_id_to_idx[req_item.material_id]
            bom_acc[midx] = bom_acc.get(midx, 0.0) + req_item.qty

        if not j.material_id and bom_acc:
            first_idx, first_q = next(iter(bom_acc.items()))
            job_material_idx[-1] = first_idx
            job_material_qty[-1] = first_q

        job_bom.append(tuple(bom_acc.items()))

    family_names = tuple(name for name, _ in sorted(family_to_idx.items(), key=lambda kv: kv[1]))

    # Compile and validate precedence DAG (technological operations order)
    preds_mut: list[list[int]] = [[] for _ in range(num_jobs)]
    succs_mut: list[list[int]] = [[] for _ in range(num_jobs)]
    in_deg = [0] * num_jobs
    has_precedence = False

    for j_idx, j in enumerate(dataset.jobs):
        seen_p: set[int] = set()
        for pid in j.predecessor_ids:
            if pid not in job_id_to_idx:
                raise DatasetValidationError(f"Job '{j.id}' references unknown predecessor '{pid}'")
            p_idx = job_id_to_idx[pid]
            if p_idx == j_idx:
                raise DatasetValidationError(f"Job '{j.id}' cannot depend on itself")
            if p_idx not in seen_p:
                seen_p.add(p_idx)
                preds_mut[j_idx].append(p_idx)
                succs_mut[p_idx].append(j_idx)
                in_deg[j_idx] += 1
                has_precedence = True

    q = deque(i for i in range(num_jobs) if in_deg[i] == 0)
    topo_mut: list[int] = []
    deg_tmp = list(in_deg)
    while q:
        u = q.popleft()
        topo_mut.append(u)
        for v in succs_mut[u]:
            deg_tmp[v] -= 1
            if deg_tmp[v] == 0:
                q.append(v)
    if len(topo_mut) != num_jobs:
        raise DatasetValidationError(
            "Circular technological dependency detected in predecessor_ids"
        )

    for sup in dataset.suppliers:
        if sup.material_id not in material_id_to_idx:
            raise DatasetValidationError(
                f"Supplier '{sup.id}' references unknown material '{sup.material_id}'"
            )

    mach_blackouts_mut: list[tuple[tuple[float, float], ...]] = []
    for m in dataset.machines:
        wins: list[tuple[float, float]] = []
        if m.maintenance_start_min is not None and m.maintenance_end_min is not None:
            wins.append((m.maintenance_start_min, m.maintenance_end_min))
        for bw in m.blackout_windows:
            wins.append((bw.start_min, bw.end_min))
        wins.sort(key=lambda w: (w[0], w[1]))
        mach_blackouts_mut.append(tuple(wins))

    return CompiledProblem(
        num_machines=num_machines,
        num_jobs=num_jobs,
        num_families=num_families,
        num_materials=num_materials,
        machine_ids=tuple(m.id for m in dataset.machines),
        machine_names=tuple(m.name for m in dataset.machines),
        job_ids=tuple(j.id for j in dataset.jobs),
        family_names=family_names,
        material_ids=tuple(mat.id for mat in dataset.materials),
        mach_speed=tuple(m.speed_factor for m in dataset.machines),
        mach_hourly_cost=tuple(m.hourly_cost for m in dataset.machines),
        mach_overtime_thresh=tuple(m.overtime_threshold_min for m in dataset.machines),
        mach_overtime_cost_hr=tuple(m.overtime_cost_per_hour for m in dataset.machines),
        mach_avail_from=tuple(m.available_from_min for m in dataset.machines),
        mach_init_family_idx=tuple(
            family_to_idx[m.initial_family.strip() or "GENERAL"] for m in dataset.machines
        ),
        mach_maint_start=tuple(
            m.maintenance_start_min if m.maintenance_start_min is not None else -1.0
            for m in dataset.machines
        ),
        mach_maint_end=tuple(
            m.maintenance_end_min if m.maintenance_end_min is not None else -1.0
            for m in dataset.machines
        ),
        mach_blackouts=tuple(mach_blackouts_mut),
        job_family_idx=tuple(job_family_idx),
        job_base_dur=tuple(j.base_duration_min for j in dataset.jobs),
        job_release=tuple(j.release_min for j in dataset.jobs),
        job_due=tuple(j.due_min for j in dataset.jobs),
        job_weight=tuple(j.priority_weight for j in dataset.jobs),
        job_allowed_machines=tuple(job_allowed_machines),
        job_allowed_mask=tuple(job_allowed_mask),
        job_proc_time=tuple(job_proc_time),
        job_material_idx=tuple(job_material_idx),
        job_material_qty=tuple(job_material_qty),
        job_bom=tuple(job_bom),
        job_predecessors=tuple(tuple(p) for p in preds_mut),
        job_successors=tuple(tuple(s) for s in succs_mut),
        has_precedence=has_precedence,
        topo_order=tuple(topo_mut),
        setup_min=tuple(tuple(row) for row in setup_min_mut),
        setup_cost=tuple(tuple(row) for row in setup_cost_mut),
        mat_initial_stock=tuple(mat.initial_stock for mat in dataset.materials),
        mat_replenish_min=tuple(
            mat.replenishment_min if mat.replenishment_min is not None else -1.0
            for mat in dataset.materials
        ),
        mat_replenish_qty=tuple(mat.replenishment_qty for mat in dataset.materials),
        mat_shelf_life=tuple(
            mat.shelf_life_min if mat.shelf_life_min is not None else -1.0
            for mat in dataset.materials
        ),
        mat_spoilage_cost=tuple(mat.spoilage_cost_per_unit for mat in dataset.materials),
        mat_max_cap=tuple(
            mat.max_storage_capacity if mat.max_storage_capacity is not None else -1.0
            for mat in dataset.materials
        ),
        mat_holding_cost_hr=tuple(mat.holding_cost_per_unit_hr for mat in dataset.materials),
        weights=dataset.weights,
        source_dataset=dataset,
    )
