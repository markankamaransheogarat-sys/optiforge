"""Realistic enterprise production planning presets for immediate evaluation."""

from __future__ import annotations

import random

from app.domain.errors import ResourceNotFoundError
from app.domain.models import (
    JobSpec,
    MachineSpec,
    MaterialSpec,
    ObjectiveWeights,
    ProblemDataset,
    SetupRule,
)


def _build_dairy_plant() -> ProblemDataset:
    """Dairy & Yogurt Plant: sequence-dependent allergen/CIP wash rules + maintenance."""
    machines = [
        MachineSpec(
            id="LINE-A",
            name="Ultra-Clean Line A (High Speed)",
            speed_factor=1.25,
            hourly_cost=165.0,
            overtime_threshold_min=540.0,
            overtime_cost_per_hour=290.0,
            initial_family="WHITE_MILK",
            maintenance_start_min=360.0,
            maintenance_end_min=405.0,
        ),
        MachineSpec(
            id="LINE-B",
            name="Standard Dairy Line B",
            speed_factor=1.0,
            hourly_cost=125.0,
            overtime_threshold_min=540.0,
            overtime_cost_per_hour=230.0,
            initial_family="BERRY_YOGURT",
        ),
        MachineSpec(
            id="LINE-C",
            name="Dessert & Chocolate Line C",
            speed_factor=0.95,
            hourly_cost=135.0,
            overtime_threshold_min=540.0,
            overtime_cost_per_hour=245.0,
            initial_family="CHOCOLATE",
        ),
        MachineSpec(
            id="LINE-D",
            name="Specialty & Allergen Line D",
            speed_factor=0.9,
            hourly_cost=145.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=260.0,
            initial_family="NUT_CRUNCH",
        ),
    ]

    families = ["WHITE_MILK", "BERRY_YOGURT", "CHOCOLATE", "NUT_CRUNCH"]
    # Realistic CIP / allergen wash matrix (going from Nut/Choc -> White Milk requires heavy wash!)
    matrix = {
        ("WHITE_MILK", "BERRY_YOGURT"): (20.0, 60.0),
        ("WHITE_MILK", "CHOCOLATE"): (25.0, 75.0),
        ("WHITE_MILK", "NUT_CRUNCH"): (30.0, 90.0),
        ("BERRY_YOGURT", "WHITE_MILK"): (55.0, 180.0),
        ("BERRY_YOGURT", "CHOCOLATE"): (30.0, 95.0),
        ("BERRY_YOGURT", "NUT_CRUNCH"): (35.0, 110.0),
        ("CHOCOLATE", "WHITE_MILK"): (85.0, 310.0),
        ("CHOCOLATE", "BERRY_YOGURT"): (70.0, 240.0),
        ("CHOCOLATE", "NUT_CRUNCH"): (25.0, 80.0),
        ("NUT_CRUNCH", "WHITE_MILK"): (115.0, 460.0),
        ("NUT_CRUNCH", "BERRY_YOGURT"): (100.0, 390.0),
        ("NUT_CRUNCH", "CHOCOLATE"): (65.0, 220.0),
    }
    setup_rules = [
        SetupRule(
            from_family=fa,
            to_family=fb,
            setup_min=0.0 if fa == fb else matrix[(fa, fb)][0],
            setup_cost=0.0 if fa == fb else matrix[(fa, fb)][1],
        )
        for fa in families
        for fb in families
    ]

    materials = [
        MaterialSpec(
            id="RAW_MILK",
            name="Grade-A Raw Milk (Tons)",
            initial_stock=120.0,
            replenishment_min=240.0,
            replenishment_qty=140.0,
        ),
        MaterialSpec(
            id="COCOA_PASTE",
            name="Belgian Cocoa Paste (kg)",
            initial_stock=350.0,
            replenishment_min=300.0,
            replenishment_qty=400.0,
        ),
    ]

    rng = random.Random(101)
    skus = {
        "WHITE_MILK": [
            "Kefir 2.5% 1L",
            "Greek Yogurt Plain",
            "Milk Pasteurized 3.2%",
            "Cream 20% 500ml",
        ],
        "BERRY_YOGURT": [
            "Strawberry Bio-Yogurt",
            "Blueberry Drinking Yogurt",
            "Raspberry Smoothie",
        ],
        "CHOCOLATE": ["Choco Mousse Dessert", "Dark Cocoa Milkshake", "Pudding Choco-Caramel"],
        "NUT_CRUNCH": ["Hazelnut Granola Cup", "Almond Protein Shake", "Pistachio Cream Dessert"],
    }
    jobs: list[JobSpec] = []
    for i in range(1, 33):
        fam = families[(i * 3 + rng.randint(0, 2)) % len(families)]
        dur = round(rng.uniform(35.0, 85.0), 1)
        rel = float(rng.choice([0, 0, 0, 60, 120, 180]))
        due = round(rel + dur + rng.uniform(90.0, 420.0), 1)
        prio = float(rng.choice([80, 140, 240, 420]))
        allowed = (
            ["LINE-D", "LINE-C"]
            if fam == "NUT_CRUNCH"
            else (["LINE-A", "LINE-B", "LINE-C"] if fam == "WHITE_MILK" else [])
        )
        mat_id = "COCOA_PASTE" if fam == "CHOCOLATE" else "RAW_MILK"
        mat_qty = (
            round(rng.uniform(18.0, 45.0), 1)
            if mat_id == "COCOA_PASTE"
            else round(rng.uniform(4.0, 11.0), 1)
        )
        jobs.append(
            JobSpec(
                id=f"ORD-{i:03d}",
                sku=rng.choice(skus[fam]),
                family=fam,
                quantity=round(rng.uniform(400.0, 2400.0), 0),
                base_duration_min=dur,
                release_min=rel,
                due_min=due,
                priority_weight=prio,
                allowed_machines=allowed,
                material_id=mat_id,
                material_qty=mat_qty,
            )
        )

    return ProblemDataset(
        id="preset-dairy-plant",
        name="Dairy & Allergen Wash Plant (32 Orders)",
        description=(
            "4 production lines with sequence-dependent CIP allergen washes, "
            "scheduled maintenance on Line A, and raw milk / cocoa BOM replenishment."
        ),
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        materials=materials,
        weights=ObjectiveWeights(makespan_per_hour=45.0),
    )


def _build_pharma_cleanroom() -> ProblemDataset:
    """Pharma Sterile Batch Scheduling: strict machine certifications & sterile changeover."""
    machines = [
        MachineSpec(
            id="ISO5-VIAL-1",
            name="ISO-5 Sterile Vial Line 1",
            speed_factor=1.15,
            hourly_cost=260.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=450.0,
            initial_family="ANTIBIOTIC",
        ),
        MachineSpec(
            id="ISO5-VIAL-2",
            name="ISO-5 Sterile Vial Line 2",
            speed_factor=1.0,
            hourly_cost=240.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=410.0,
            initial_family="ONCOLOGY",
            maintenance_start_min=420.0,
            maintenance_end_min=480.0,
        ),
        MachineSpec(
            id="BLISTER-3",
            name="Solid Blister Packager 3",
            speed_factor=1.2,
            hourly_cost=175.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=310.0,
            initial_family="CARDIO_TAB",
        ),
        MachineSpec(
            id="BLISTER-4",
            name="Solid Blister Packager 4",
            speed_factor=0.95,
            hourly_cost=160.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=290.0,
            initial_family="VITAMIN_TAB",
        ),
    ]

    families = ["ANTIBIOTIC", "ONCOLOGY", "CARDIO_TAB", "VITAMIN_TAB"]
    setup_rules: list[SetupRule] = []
    for fa in families:
        for fb in families:
            if fa == fb:
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=10.0, setup_cost=35.0)
                )
            elif fa == "ONCOLOGY" or fb == "ONCOLOGY":
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=120.0, setup_cost=650.0)
                )
            elif fa == "ANTIBIOTIC":
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=90.0, setup_cost=420.0)
                )
            else:
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=35.0, setup_cost=140.0)
                )

    rng = random.Random(202)
    jobs: list[JobSpec] = []
    for i in range(1, 41):
        is_sterile = i % 2 == 0
        fam = (
            rng.choice(["ANTIBIOTIC", "ONCOLOGY"])
            if is_sterile
            else rng.choice(["CARDIO_TAB", "VITAMIN_TAB"])
        )
        allowed = ["ISO5-VIAL-1", "ISO5-VIAL-2"] if is_sterile else ["BLISTER-3", "BLISTER-4"]
        dur = round(rng.uniform(40.0, 95.0), 1)
        rel = float(rng.choice([0, 0, 45, 90, 150]))
        due = round(rel + dur + rng.uniform(110.0, 520.0), 1)
        jobs.append(
            JobSpec(
                id=f"PH-{i:03d}",
                sku=f"{fam[:4]}-Batch-{i:02d}",
                family=fam,
                quantity=round(rng.uniform(1000, 15000), 0),
                base_duration_min=dur,
                release_min=rel,
                due_min=due,
                priority_weight=float(rng.choice([180, 300, 550])),
                allowed_machines=allowed,
            )
        )

    return ProblemDataset(
        id="preset-pharma-cleanroom",
        name="Pharma GMP Cleanroom (40 Batches)",
        description=(
            "Sterile vial vs solid blister lines with strict GMP certification constraints "
            "and high-cost oncology decontamination changeovers."
        ),
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        weights=ObjectiveWeights(makespan_per_hour=55.0),
    )


def _build_fmcg_stress(n_jobs: int = 120, n_machines: int = 6) -> ProblemDataset:
    """High-volume FMCG Bottling Plant benchmark (120 Orders, 6 Lines)."""
    families = ["COLA", "CITRUS", "ENERGY", "TEA", "SPARKLING_WATER"]
    machines = [
        MachineSpec(
            id=f"BOTTLE-{m + 1}",
            name=f"High-Speed Bottler #{m + 1}",
            speed_factor=round(0.88 + 0.08 * m, 2),
            hourly_cost=140.0 + 15.0 * m,
            overtime_threshold_min=720.0,
            overtime_cost_per_hour=280.0,
            initial_family=families[m % len(families)],
        )
        for m in range(n_machines)
    ]

    rng = random.Random(303)
    setup_rules: list[SetupRule] = []
    for fa in families:
        for fb in families:
            if fa == fb:
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=0.0, setup_cost=0.0)
                )
            elif fb == "SPARKLING_WATER":
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=65.0, setup_cost=260.0)
                )
            else:
                s = float(rng.choice([20.0, 35.0, 50.0]))
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=s, setup_cost=s * 3.5)
                )

    jobs: list[JobSpec] = []
    for i in range(1, n_jobs + 1):
        fam = families[(i * 7 + rng.randint(0, 3)) % len(families)]
        dur = round(rng.uniform(22.0, 68.0), 1)
        rel = float(rng.choice([0, 0, 0, 60, 120, 240]))
        due = round(rel + dur + rng.uniform(140.0, 760.0), 1)
        allowed = (
            []
            if rng.random() > 0.3
            else [
                f"BOTTLE-{k + 1}" for k in rng.sample(range(n_machines), k=max(2, n_machines - 2))
            ]
        )
        jobs.append(
            JobSpec(
                id=f"FMCG-{i:03d}",
                sku=f"{fam}-PET-{rng.choice(['0.5L', '1.0L', '1.5L'])}",
                family=fam,
                quantity=round(rng.uniform(2000, 12000), 0),
                base_duration_min=dur,
                release_min=rel,
                due_min=due,
                priority_weight=float(rng.choice([90, 150, 280, 450])),
                allowed_machines=allowed,
            )
        )

    return ProblemDataset(
        id="preset-fmcg-bottling",
        name="FMCG Bottling Mega-Plant (120 Orders)",
        description=(
            "6 high-speed bottling lines with 120 SKU orders, partial eligibility, "
            "and flavor/sugar-free changeover penalties."
        ),
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        weights=ObjectiveWeights(makespan_per_hour=40.0),
    )


_PRESETS: dict[str, ProblemDataset] = {
    "preset-dairy-plant": _build_dairy_plant(),
    "preset-pharma-cleanroom": _build_pharma_cleanroom(),
    "preset-fmcg-bottling": _build_fmcg_stress(),
}


def list_presets() -> list[ProblemDataset]:
    """Return all built-in enterprise datasets."""
    return [ds.model_copy(deep=True) for ds in _PRESETS.values()]


def get_preset_dataset(preset_id: str) -> ProblemDataset:
    """Fetch a deep copy of a named preset dataset."""
    if preset_id not in _PRESETS:
        raise ResourceNotFoundError(f"Preset '{preset_id}' not found")
    return _PRESETS[preset_id].model_copy(deep=True)
