"""OLAP Dimensions (Справочники / Master Data) builder."""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.domain.models import ProblemDataset


def extract_dimensions(
    dataset: ProblemDataset,
    versions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build structured OLAP dimension tables with attributes from a dataset."""
    fam_counts = Counter(j.family for j in dataset.jobs)
    fam_dur = Counter()
    for j in dataset.jobs:
        fam_dur[j.family] += j.base_duration_min

    dim_families = [
        {
            "id": fam,
            "name": fam,
            "order_count": count,
            "total_base_min": round(fam_dur[fam], 1),
            "incoming_rules": sum(1 for r in dataset.setup_rules if r.to_family == fam),
        }
        for fam, count in sorted(fam_counts.items())
    ]

    dim_lines = [
        {
            "id": m.id,
            "name": m.name,
            "speed_factor": m.speed_factor,
            "hourly_cost": m.hourly_cost,
            "overtime_threshold_min": m.overtime_threshold_min,
            "available_from_min": m.available_from_min,
            "initial_family": m.initial_family,
            "maintenance_window": (
                f"{m.maintenance_start_min:.0f}–{m.maintenance_end_min:.0f}м"
                if m.maintenance_start_min is not None and m.maintenance_end_min is not None
                else "Нет"
            ),
        }
        for m in dataset.machines
    ]

    dim_materials = [
        {
            "id": mat.id,
            "name": mat.name,
            "initial_stock": mat.initial_stock,
            "replenishment_min": mat.replenishment_min,
            "replenishment_qty": mat.replenishment_qty,
            "shelf_life_min": mat.shelf_life_min,
            "spoilage_cost_per_unit": mat.spoilage_cost_per_unit,
            "max_storage_capacity": mat.max_storage_capacity,
            "holding_cost_per_unit_hr": mat.holding_cost_per_unit_hr,
            "consuming_jobs": sum(1 for j in dataset.jobs if j.material_id == mat.id),
        }
        for mat in dataset.materials
    ]

    dim_suppliers = [
        {
            "id": sup.id,
            "name": sup.name,
            "material_id": sup.material_id,
            "unit_price": sup.unit_price,
            "min_order_qty": sup.min_order_qty,
            "max_order_qty": sup.max_order_qty,
            "lead_time_min": sup.lead_time_min,
            "fixed_delivery_cost": sup.fixed_delivery_cost,
        }
        for sup in dataset.suppliers
    ]

    dim_versions = [
        {
            "id": v["run_id"],
            "method": str(v["method"]).upper(),
            "total_cost": v["total_cost"],
            "on_time_pct": v.get("on_time_pct", 0.0),
            "makespan_min": v.get("makespan_min", 0.0),
            "runtime_sec": v["runtime_sec"],
            "is_valid": v.get("is_valid", True),
            "created_at": v["created_at"],
        }
        for v in (versions or [])
    ]

    return {
        "DIM_LINES": {
            "title": "Справочник линий и оборудования",
            "count": len(dim_lines),
            "items": dim_lines,
        },
        "DIM_FAMILIES": {
            "title": "Справочник семейств и переналадок",
            "count": len(dim_families),
            "items": dim_families,
        },
        "DIM_MATERIALS": {
            "title": "Справочник сырья и поставок (BOM)",
            "count": len(dim_materials),
            "items": dim_materials,
        },
        "DIM_SUPPLIERS": {
            "title": "Справочник поставщиков (HiGHS MILP)",
            "count": len(dim_suppliers),
            "items": dim_suppliers,
        },
        "DIM_SKU": {
            "title": "Справочник заказов и тех. операций",
            "count": len(dataset.jobs),
            "items": [j.model_dump() for j in dataset.jobs],
        },
        "DIM_VERSIONS": {
            "title": "Версии расчёта (Сценарии)",
            "count": len(dim_versions),
            "items": dim_versions,
        },
    }
