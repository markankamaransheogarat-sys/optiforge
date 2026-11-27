"""Pre-solve Data Quality & Anomaly Firewall for APS datasets with safe auto-remediation."""

from __future__ import annotations

import statistics
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.models import MaterialSpec, ProblemDataset


class DQIssue(BaseModel):
    """Single structural, capacity, or statistical data quality finding."""

    code: str
    severity: Literal["critical", "warning", "info"]
    entity_type: Literal["dataset", "machine", "job", "material", "setup"]
    entity_id: str
    message: str
    fixable: bool = False


class DataQualityReport(BaseModel):
    """Aggregate pre-solve data quality audit result."""

    dataset_id: str
    dataset_name: str
    score_pct: float
    status: Literal["PASS", "WARN", "FAIL"]
    total_checks: int
    critical_count: int
    warning_count: int
    fixable_count: int
    issues: list[DQIssue] = Field(default_factory=list)


def _has_dependency_cycle(dataset: ProblemDataset) -> list[str]:
    """Return IDs involved in a predecessor cycle if any exist."""
    adj = {j.id: j.predecessor_ids for j in dataset.jobs}
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    cyc: list[str] = []

    def dfs(node: str) -> bool:
        st = state.get(node, 0)
        if st == 1:
            cyc.append(node)
            return True
        if st == 2:
            return False
        state[node] = 1
        for nxt in adj.get(node, ()):
            if nxt in adj and dfs(nxt):
                cyc.append(node)
                return True
        state[node] = 2
        return False

    for jid in adj:
        if state.get(jid, 0) == 0 and dfs(jid):
            return list(dict.fromkeys(cyc))
    return []


def audit_dataset_quality(dataset: ProblemDataset) -> DataQualityReport:
    """Audit jobs, machines, BOM materials, dependencies, and statistical outliers."""
    issues: list[DQIssue] = []
    machine_ids = {m.id for m in dataset.machines}
    job_ids = {j.id for j in dataset.jobs}
    mat_ids = {m.id for m in dataset.materials}

    # 1. Duplicate IDs
    seen_m: set[str] = set()
    for m in dataset.machines:
        if m.id in seen_m:
            issues.append(
                DQIssue(
                    code="DUP_MACHINE_ID",
                    severity="critical",
                    entity_type="machine",
                    entity_id=m.id,
                    message=f"Дублирующийся ID линии «{m.id}».",
                    fixable=False,
                )
            )
        seen_m.add(m.id)

    seen_j: set[str] = set()
    for j in dataset.jobs:
        if j.id in seen_j:
            issues.append(
                DQIssue(
                    code="DUP_JOB_ID",
                    severity="critical",
                    entity_type="job",
                    entity_id=j.id,
                    message=f"Дублирующийся ID заказа «{j.id}».",
                    fixable=False,
                )
            )
        seen_j.add(j.id)

    # 2. Job deadlines, machine links, predecessors & missing BOM materials
    material_demand: dict[str, float] = {}
    for j in dataset.jobs:
        if j.due_min <= j.release_min:
            issues.append(
                DQIssue(
                    code="DUE_BEFORE_RELEASE",
                    severity="critical",
                    entity_type="job",
                    entity_id=j.id,
                    message=f"Срок сдачи ({j.due_min} м) <= времени поступления ({j.release_min} м).",
                    fixable=True,
                )
            )
        elif (j.due_min - j.release_min) < j.base_duration_min:
            issues.append(
                DQIssue(
                    code="IMPOSSIBLE_WINDOW",
                    severity="warning",
                    entity_type="job",
                    entity_id=j.id,
                    message=f"Окно выполнения ({j.due_min - j.release_min:.0f} м) короче базовой длительности ({j.base_duration_min:.0f} м).",
                    fixable=True,
                )
            )

        bad_machines = [mid for mid in j.allowed_machines if mid not in machine_ids]
        if bad_machines:
            issues.append(
                DQIssue(
                    code="UNKNOWN_ALLOWED_MACHINE",
                    severity="critical",
                    entity_type="job",
                    entity_id=j.id,
                    message=f"Ссылка на несуществующие линии: {', '.join(bad_machines)}.",
                    fixable=True,
                )
            )

        bad_preds = [pid for pid in j.predecessor_ids if pid not in job_ids or pid == j.id]
        if bad_preds:
            issues.append(
                DQIssue(
                    code="ORPHAN_PREDECESSOR",
                    severity="warning",
                    entity_type="job",
                    entity_id=j.id,
                    message=f"Некорректные предшественники: {', '.join(bad_preds)}.",
                    fixable=True,
                )
            )

        reqs = list(j.bom_items)
        if j.material_id and j.material_qty > 0 and not reqs:
            from app.domain.models import MaterialRequirement

            reqs = [MaterialRequirement(material_id=j.material_id, qty=j.material_qty)]
        for req in reqs:
            material_demand[req.material_id] = material_demand.get(req.material_id, 0.0) + req.qty
            if req.material_id not in mat_ids:
                issues.append(
                    DQIssue(
                        code="MISSING_MATERIAL_SPEC",
                        severity="critical",
                        entity_type="material",
                        entity_id=req.material_id,
                        message=f"Заказ «{j.id}» требует сырьё «{req.material_id}», отсутствующее в справочнике материалов.",
                        fixable=True,
                    )
                )

    # 3. Predecessor DAG cycle check
    cyc = _has_dependency_cycle(dataset)
    if cyc:
        issues.append(
            DQIssue(
                code="PREDECESSOR_CYCLE",
                severity="critical",
                entity_type="dataset",
                entity_id=dataset.id or "dataset",
                message=f"Обнаружен цикл технологических зависимостей между заказами: {' -> '.join(cyc)}.",
                fixable=False,
            )
        )

    # 4. Aggregate supply sufficiency check
    supplier_max: dict[str, float] = {}
    for sup in dataset.suppliers:
        supplier_max[sup.material_id] = supplier_max.get(sup.material_id, 0.0) + sup.max_order_qty
    for mat in dataset.materials:
        total_avail = mat.initial_stock + mat.replenishment_qty + supplier_max.get(mat.id, 0.0)
        dem = material_demand.get(mat.id, 0.0)
        if dem > total_avail + 1e-6:
            issues.append(
                DQIssue(
                    code="MATERIAL_SUPPLY_DEFICIT",
                    severity="warning",
                    entity_type="material",
                    entity_id=mat.id,
                    message=f"Суммарный спрос ({dem:.1f}) превышает доступный запас + поставки ({total_avail:.1f}).",
                    fixable=False,
                )
            )

    # 5. Statistical outlier detection (> 5x median base duration)
    if len(dataset.jobs) >= 4:
        med_dur = statistics.median(j.base_duration_min for j in dataset.jobs)
        if med_dur > 0:
            for j in dataset.jobs:
                if j.base_duration_min > med_dur * 5.0:
                    issues.append(
                        DQIssue(
                            code="DURATION_OUTLIER",
                            severity="info",
                            entity_type="job",
                            entity_id=j.id,
                            message=f"Аномальная длительность {j.base_duration_min:.1f} м (> 5x медианы {med_dur:.1f} м).",
                            fixable=False,
                        )
                    )

    crit = sum(1 for i in issues if i.severity == "critical")
    warn = sum(1 for i in issues if i.severity == "warning")
    info = sum(1 for i in issues if i.severity == "info")
    fixable = sum(1 for i in issues if i.fixable)
    score = round(max(0.0, 100.0 - crit * 20.0 - warn * 7.0 - info * 2.0), 1)
    status: Literal["PASS", "WARN", "FAIL"] = (
        "FAIL" if crit > 0 else ("WARN" if warn > 0 else "PASS")
    )

    return DataQualityReport(
        dataset_id=dataset.id or "",
        dataset_name=dataset.name,
        score_pct=score,
        status=status,
        total_checks=7,
        critical_count=crit,
        warning_count=warn,
        fixable_count=fixable,
        issues=issues,
    )


def autofix_dataset_quality(dataset: ProblemDataset) -> tuple[ProblemDataset, list[str]]:
    """Safely remediate fixable data quality defects without guessing structural cycles."""
    ds = dataset.model_copy(deep=True)
    fixes: list[str] = []
    machine_ids = {m.id for m in ds.machines}
    job_ids = {j.id for j in ds.jobs}
    mat_map = {m.id: m for m in ds.materials}

    for j in ds.jobs:
        min_due = round(j.release_min + j.base_duration_min, 2)
        if j.due_min < min_due:
            fixes.append(f"Заказ {j.id}: срок сдачи расширен {j.due_min} -> {min_due} м")
            j.due_min = min_due

        clean_machines = [mid for mid in j.allowed_machines if mid in machine_ids]
        if len(clean_machines) != len(j.allowed_machines):
            removed = set(j.allowed_machines) - set(clean_machines)
            fixes.append(f"Заказ {j.id}: удалены неизвестные линии {', '.join(sorted(removed))}")
            j.allowed_machines = clean_machines

        clean_preds = [pid for pid in j.predecessor_ids if pid in job_ids and pid != j.id]
        if len(clean_preds) != len(j.predecessor_ids):
            fixes.append(
                f"Заказ {j.id}: очищены несуществующие/циклические ссылки предшественников"
            )
            j.predecessor_ids = clean_preds

        req_ids = [b.material_id for b in j.bom_items]
        if j.material_id and j.material_qty > 0:
            req_ids.append(j.material_id)
        for mid in req_ids:
            if mid not in mat_map:
                stub = MaterialSpec(
                    id=mid,
                    name=f"Сырьё {mid} (Автозаглушка DQ)",
                    initial_stock=1000.0,
                )
                ds.materials.append(stub)
                mat_map[mid] = stub
                fixes.append(f"Создана запись материала «{mid}» (начальный запас 1000.0)")

    return ds, fixes
