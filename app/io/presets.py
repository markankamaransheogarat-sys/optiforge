"""Реалистичные промышленные пресеты для мгновенного тестирования на русском языке."""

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
    """Молочный комбинат: переналадки и CIP-мойки аллергенов + ТО + сырьё."""
    machines = [
        MachineSpec(
            id="ЛИНИЯ-А",
            name="Ультрачистая линия А (быстрая)",
            speed_factor=1.25,
            hourly_cost=14500.0,
            overtime_threshold_min=540.0,
            overtime_cost_per_hour=26000.0,
            initial_family="БЕЛОЕ_МОЛОКО",
            maintenance_start_min=360.0,
            maintenance_end_min=405.0,
        ),
        MachineSpec(
            id="ЛИНИЯ-Б",
            name="Стандартная молочная линия Б",
            speed_factor=1.0,
            hourly_cost=11200.0,
            overtime_threshold_min=540.0,
            overtime_cost_per_hour=21000.0,
            initial_family="ЯГОДНЫЙ_ЙОГУРТ",
        ),
        MachineSpec(
            id="ЛИНИЯ-В",
            name="Десертная шоколадная линия В",
            speed_factor=0.95,
            hourly_cost=12000.0,
            overtime_threshold_min=540.0,
            overtime_cost_per_hour=22500.0,
            initial_family="ШОКОЛАД",
        ),
        MachineSpec(
            id="ЛИНИЯ-Г",
            name="Линия спецпродуктов и орехов Г",
            speed_factor=0.9,
            hourly_cost=12800.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=24000.0,
            initial_family="ОРЕХ_АЛЛЕРГЕН",
        ),
    ]

    families = ["БЕЛОЕ_МОЛОКО", "ЯГОДНЫЙ_ЙОГУРТ", "ШОКОЛАД", "ОРЕХ_АЛЛЕРГЕН"]
    # Матрица CIP-моек: переход с орехов/шоколада на чистое молоко требует полной мойки!
    matrix = {
        ("БЕЛОЕ_МОЛОКО", "ЯГОДНЫЙ_ЙОГУРТ"): (20.0, 5500.0),
        ("БЕЛОЕ_МОЛОКО", "ШОКОЛАД"): (25.0, 6800.0),
        ("БЕЛОЕ_МОЛОКО", "ОРЕХ_АЛЛЕРГЕН"): (30.0, 8200.0),
        ("ЯГОДНЫЙ_ЙОГУРТ", "БЕЛОЕ_МОЛОКО"): (55.0, 16500.0),
        ("ЯГОДНЫЙ_ЙОГУРТ", "ШОКОЛАД"): (30.0, 8500.0),
        ("ЯГОДНЫЙ_ЙОГУРТ", "ОРЕХ_АЛЛЕРГЕН"): (35.0, 9800.0),
        ("ШОКОЛАД", "БЕЛОЕ_МОЛОКО"): (85.0, 28000.0),
        ("ШОКОЛАД", "ЯГОДНЫЙ_ЙОГУРТ"): (70.0, 21500.0),
        ("ШОКОЛАД", "ОРЕХ_АЛЛЕРГЕН"): (25.0, 7200.0),
        ("ОРЕХ_АЛЛЕРГЕН", "БЕЛОЕ_МОЛОКО"): (115.0, 42000.0),
        ("ОРЕХ_АЛЛЕРГЕН", "ЯГОДНЫЙ_ЙОГУРТ"): (100.0, 35000.0),
        ("ОРЕХ_АЛЛЕРГЕН", "ШОКОЛАД"): (65.0, 19500.0),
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
            id="СЫРОЕ_МОЛОКО",
            name="Сырое молоко высший сорт (т)",
            initial_stock=120.0,
            replenishment_min=240.0,
            replenishment_qty=140.0,
        ),
        MaterialSpec(
            id="КАКАО_ПАСТА",
            name="Какао-паста кондитерская (кг)",
            initial_stock=350.0,
            replenishment_min=300.0,
            replenishment_qty=400.0,
        ),
    ]

    rng = random.Random(101)
    skus = {
        "БЕЛОЕ_МОЛОКО": [
            "Кефир 2.5% 1л",
            "Греческий йогурт натуральный",
            "Молоко пастеризованное 3.2%",
            "Сливки 20% 500мл",
        ],
        "ЯГОДНЫЙ_ЙОГУРТ": [
            "Био-йогурт Клубника",
            "Йогурт питьевой Черника",
            "Смузи Малина-Злаки",
        ],
        "ШОКОЛАД": [
            "Мусс Шоколадный десертный",
            "Коктейль Какао-Пломбир",
            "Пудинг Шоколад-Карамель",
        ],
        "ОРЕХ_АЛЛЕРГЕН": [
            "Десерт Фундук-Гранола",
            "Протеиновый шейк Миндаль",
            "Крем-десерт Фисташка",
        ],
    }
    jobs: list[JobSpec] = []
    for i in range(1, 33):
        fam = families[(i * 3 + rng.randint(0, 2)) % len(families)]
        dur = round(rng.uniform(35.0, 85.0), 1)
        rel = float(rng.choice([0, 0, 0, 60, 120, 180]))
        due = round(rel + dur + rng.uniform(90.0, 420.0), 1)
        prio = float(rng.choice([7500, 12500, 22000, 38000]))
        allowed = (
            ["ЛИНИЯ-Г", "ЛИНИЯ-В"]
            if fam == "ОРЕХ_АЛЛЕРГЕН"
            else (["ЛИНИЯ-А", "ЛИНИЯ-Б", "ЛИНИЯ-В"] if fam == "БЕЛОЕ_МОЛОКО" else [])
        )
        mat_id = "КАКАО_ПАСТА" if fam == "ШОКОЛАД" else "СЫРОЕ_МОЛОКО"
        mat_qty = (
            round(rng.uniform(18.0, 45.0), 1)
            if mat_id == "КАКАО_ПАСТА"
            else round(rng.uniform(4.0, 11.0), 1)
        )
        jobs.append(
            JobSpec(
                id=f"ЗАК-{i:03d}",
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
        name="Молочный комбинат — CIP-мойки и сырьё (32 заказа)",
        description=(
            "4 линии розлива с матрицей аллергенных CIP-моек, плановым ТО на Линии А "
            "и графиком подвоза сырого молока и какао-пасты."
        ),
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        materials=materials,
        weights=ObjectiveWeights(makespan_per_hour=4200.0, stockout_penalty_per_unit=150000.0),
    )


def _build_pharma_cleanroom() -> ProblemDataset:
    """Фармзавод GMP: строгие допуски стерильных линий и дорогая деконтаминация."""
    machines = [
        MachineSpec(
            id="ISO5-АМПУЛА-1",
            name="Стерильная линия ампул ISO-5 №1",
            speed_factor=1.15,
            hourly_cost=24000.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=42000.0,
            initial_family="АНТИБИОТИК",
        ),
        MachineSpec(
            id="ISO5-АМПУЛА-2",
            name="Стерильная линия ампул ISO-5 №2",
            speed_factor=1.0,
            hourly_cost=22000.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=38000.0,
            initial_family="ОНКОЛОГИЯ",
            maintenance_start_min=420.0,
            maintenance_end_min=480.0,
        ),
        MachineSpec(
            id="БЛИСТЕР-3",
            name="Блистерная упаковка таблеток №3",
            speed_factor=1.2,
            hourly_cost=15500.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=28000.0,
            initial_family="КАРДИО",
        ),
        MachineSpec(
            id="БЛИСТЕР-4",
            name="Блистерная упаковка таблеток №4",
            speed_factor=0.95,
            hourly_cost=14000.0,
            overtime_threshold_min=600.0,
            overtime_cost_per_hour=26000.0,
            initial_family="ВИТАМИНЫ",
        ),
    ]

    families = ["АНТИБИОТИК", "ОНКОЛОГИЯ", "КАРДИО", "ВИТАМИНЫ"]
    setup_rules: list[SetupRule] = []
    for fa in families:
        for fb in families:
            if fa == fb:
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=10.0, setup_cost=3200.0)
                )
            elif fa == "ОНКОЛОГИЯ" or fb == "ОНКОЛОГИЯ":
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=120.0, setup_cost=58000.0)
                )
            elif fa == "АНТИБИОТИК":
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=90.0, setup_cost=39000.0)
                )
            else:
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=35.0, setup_cost=12500.0)
                )

    rng = random.Random(202)
    sku_prefixes = {
        "АНТИБИОТИК": "Цефтриаксон-фл",
        "ОНКОЛОГИЯ": "Цитостатик-стерил",
        "КАРДИО": "Бисопролол-таб",
        "ВИТАМИНЫ": "Мультивитамин-Д3",
    }
    jobs: list[JobSpec] = []
    for i in range(1, 41):
        is_sterile = i % 2 == 0
        fam = (
            rng.choice(["АНТИБИОТИК", "ОНКОЛОГИЯ"])
            if is_sterile
            else rng.choice(["КАРДИО", "ВИТАМИНЫ"])
        )
        allowed = ["ISO5-АМПУЛА-1", "ISO5-АМПУЛА-2"] if is_sterile else ["БЛИСТЕР-3", "БЛИСТЕР-4"]
        dur = round(rng.uniform(40.0, 95.0), 1)
        rel = float(rng.choice([0, 0, 45, 90, 150]))
        due = round(rel + dur + rng.uniform(110.0, 520.0), 1)
        jobs.append(
            JobSpec(
                id=f"ФАРМ-{i:03d}",
                sku=f"{sku_prefixes[fam]} #{i:02d}",
                family=fam,
                quantity=round(rng.uniform(1000, 15000), 0),
                base_duration_min=dur,
                release_min=rel,
                due_min=due,
                priority_weight=float(rng.choice([16000, 28000, 49000])),
                allowed_machines=allowed,
            )
        )

    return ProblemDataset(
        id="preset-pharma-cleanroom",
        name="Фармзавод GMP — Чистые зоны (40 партий)",
        description=(
            "Стерильные ампульные и твёрдые блистерные линии с жёсткой сертификацией GMP "
            "и дорогостоящей деконтаминацией после онкопрепаратов."
        ),
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        weights=ObjectiveWeights(makespan_per_hour=5000.0),
    )


def _build_fmcg_stress(n_jobs: int = 150, n_machines: int = 6) -> ProblemDataset:
    """Крупный завод напитков FMCG: 150 заказов на 6 скоростных линиях розлива."""
    families = ["КОЛА", "ЦИТРУС", "ЭНЕРГЕТИК", "ХОЛОДНЫЙ_ЧАЙ", "ВОДА_ГАЗ"]
    machines = [
        MachineSpec(
            id=f"РОЗЛИВ-{m + 1}",
            name=f"Скоростная линия розлива №{m + 1}",
            speed_factor=round(0.88 + 0.08 * m, 2),
            hourly_cost=12500.0 + 1400.0 * m,
            overtime_threshold_min=720.0,
            overtime_cost_per_hour=25000.0,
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
            elif fb == "ВОДА_ГАЗ":
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=65.0, setup_cost=24000.0)
                )
            else:
                s = float(rng.choice([20.0, 35.0, 50.0]))
                setup_rules.append(
                    SetupRule(from_family=fa, to_family=fb, setup_min=s, setup_cost=s * 320.0)
                )

    jobs: list[JobSpec] = []
    for i in range(1, n_jobs + 1):
        fam = families[(i * 7 + rng.randint(0, 3)) % len(families)]
        dur = round(rng.uniform(22.0, 68.0), 1)
        rel = float(rng.choice([0, 0, 0, 60, 120, 240]))
        due = round(rel + dur + rng.uniform(160.0, 880.0), 1)
        allowed = (
            []
            if rng.random() > 0.3
            else [
                f"РОЗЛИВ-{k + 1}" for k in rng.sample(range(n_machines), k=max(2, n_machines - 2))
            ]
        )
        jobs.append(
            JobSpec(
                id=f"НАП-{i:03d}",
                sku=f"{fam} ПЭТ {rng.choice(['0.5л', '1.0л', '1.5л'])}",
                family=fam,
                quantity=round(rng.uniform(2000, 12000), 0),
                base_duration_min=dur,
                release_min=rel,
                due_min=due,
                priority_weight=float(rng.choice([8500, 14000, 25000, 41000])),
                allowed_machines=allowed,
            )
        )

    return ProblemDataset(
        id="preset-fmcg-bottling",
        name="Мега-завод напитков FMCG (150 заказов)",
        description=(
            "6 высокоскоростных линий розлива, 150 заказов SKU, частичные ограничения "
            "по линиям и вкусовые/безсахарные переналадки."
        ),
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        weights=ObjectiveWeights(makespan_per_hour=3800.0),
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
        raise ResourceNotFoundError(f"Пресет '{preset_id}' не найден")
    return _PRESETS[preset_id].model_copy(deep=True)
