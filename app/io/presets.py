"""Реалистичные промышленные пресеты для мгновенного тестирования на русском языке."""

from __future__ import annotations

import random

from app.domain.errors import ResourceNotFoundError
from app.domain.models import (
    BlackoutWindow,
    JobSpec,
    MachineSpec,
    MaterialRequirement,
    MaterialSpec,
    ObjectiveWeights,
    ProblemDataset,
    SetupRule,
    SupplierOffer,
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


def _build_cnc_metal() -> ProblemDataset:
    """Металлообработка и ЧПУ: многошаговые DAG-маршруты (токарка -> фрезеровка -> термообработка)."""
    machines = [
        MachineSpec(
            id="ЧПУ-ТОКАР-1",
            name="Токарный центр ЧПУ №1",
            speed_factor=1.15,
            hourly_cost=9500.0,
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=16500.0,
            initial_family="СТАЛЬ_45",
            blackout_windows=[
                BlackoutWindow(start_min=240.0, end_min=270.0, reason="Смена пластин")
            ],
        ),
        MachineSpec(
            id="ЧПУ-ФРЕЗ-2",
            name="5-осевой фрезерный центр №2",
            speed_factor=1.0,
            hourly_cost=12000.0,
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=21000.0,
            initial_family="АЛЮМИНИЙ",
        ),
        MachineSpec(
            id="ТЕРМО-3",
            name="Печь закалки и ОТК №3",
            speed_factor=1.0,
            hourly_cost=7200.0,
            overtime_threshold_min=540.0,
            overtime_cost_per_hour=12000.0,
            initial_family="ТЕРМО",
        ),
    ]
    setup_rules = [
        SetupRule(
            from_family="СТАЛЬ_45", to_family="НЕРЖАВЕЙКА", setup_min=45.0, setup_cost=8500.0
        ),
        SetupRule(
            from_family="НЕРЖАВЕЙКА", to_family="СТАЛЬ_45", setup_min=30.0, setup_cost=5500.0
        ),
        SetupRule(from_family="АЛЮМИНИЙ", to_family="ТИТАН", setup_min=65.0, setup_cost=14000.0),
        SetupRule(from_family="ТИТАН", to_family="АЛЮМИНИЙ", setup_min=40.0, setup_cost=7500.0),
    ]
    materials = [
        MaterialSpec(
            id="MAT-STEEL45",
            name="Пруток Сталь 45 (кг)",
            initial_stock=600.0,
            holding_cost_per_unit_hr=2.5,
        ),
        MaterialSpec(
            id="MAT-AL7075",
            name="Плита Д16Т / 7075 (кг)",
            initial_stock=350.0,
            holding_cost_per_unit_hr=4.0,
        ),
    ]
    suppliers = [
        SupplierOffer(
            id="SUP-METALL",
            name="МеталлСервис (срочная поставка)",
            material_id="MAT-STEEL45",
            unit_price=180.0,
            min_order_qty=100.0,
            max_order_qty=1000.0,
            lead_time_min=180.0,
            fixed_delivery_cost=4500.0,
        )
    ]
    jobs = [
        JobSpec(
            id="CNC-101-A",
            sku="Вал приводной (Токарка)",
            family="СТАЛЬ_45",
            quantity=120.0,
            base_duration_min=95.0,
            release_min=0.0,
            due_min=300.0,
            priority_weight=18000.0,
            allowed_machines=["ЧПУ-ТОКАР-1"],
            materials=[MaterialRequirement(material_id="MAT-STEEL45", qty=180.0)],
        ),
        JobSpec(
            id="CNC-101-B",
            sku="Вал приводной (Закалка)",
            family="ТЕРМО",
            quantity=120.0,
            base_duration_min=70.0,
            release_min=0.0,
            due_min=420.0,
            priority_weight=22000.0,
            allowed_machines=["ТЕРМО-3"],
            predecessor_ids=["CNC-101-A"],
        ),
        JobSpec(
            id="CNC-102-A",
            sku="Корпус редуктора (Фрезеровка)",
            family="АЛЮМИНИЙ",
            quantity=40.0,
            base_duration_min=130.0,
            release_min=0.0,
            due_min=360.0,
            priority_weight=25000.0,
            allowed_machines=["ЧПУ-ФРЕЗ-2"],
            materials=[MaterialRequirement(material_id="MAT-AL7075", qty=140.0)],
        ),
        JobSpec(
            id="CNC-103",
            sku="Фланец напорный (Нержавейка)",
            family="НЕРЖАВЕЙКА",
            quantity=80.0,
            base_duration_min=110.0,
            release_min=30.0,
            due_min=460.0,
            priority_weight=16000.0,
            allowed_machines=["ЧПУ-ТОКАР-1"],
        ),
        JobSpec(
            id="CNC-104",
            sku="Кронштейн силовой (Титан)",
            family="ТИТАН",
            quantity=25.0,
            base_duration_min=140.0,
            release_min=45.0,
            due_min=520.0,
            priority_weight=32000.0,
            allowed_machines=["ЧПУ-ФРЕЗ-2"],
        ),
        JobSpec(
            id="CNC-105",
            sku="Шестерня коническая (Закалка)",
            family="ТЕРМО",
            quantity=90.0,
            base_duration_min=85.0,
            release_min=60.0,
            due_min=490.0,
            priority_weight=19000.0,
            allowed_machines=["ТЕРМО-3"],
        ),
    ]
    return ProblemDataset(
        id="preset-cnc-metal",
        name="Металлообработка и ЧПУ (DAG + Инструмент)",
        description="Токарный и фрезерный центры ЧПУ + печь закалки, технологические маршруты предшествования и переналадки оснастки.",
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        materials=materials,
        suppliers=suppliers,
        weights=ObjectiveWeights(makespan_per_hour=2500.0),
    )


def _build_apparel_sewing() -> ProblemDataset:
    """Швейное и сборочное производство: раскрой, потоки пошива, смена цвета ниток и упаковка."""
    machines = [
        MachineSpec(
            id="РАСКРОЙ-1",
            name="Автоматический раскройный комплекс",
            speed_factor=1.2,
            hourly_cost=6500.0,
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=11000.0,
            initial_family="ЧЕРНЫЙ",
        ),
        MachineSpec(
            id="ПОТОК-А",
            name="Швейный поток А (трикотаж)",
            speed_factor=1.0,
            hourly_cost=8200.0,
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=14000.0,
            initial_family="ЧЕРНЫЙ",
        ),
        MachineSpec(
            id="ПОТОК-Б",
            name="Швейный поток Б (верхняя одежда)",
            speed_factor=0.95,
            hourly_cost=7800.0,
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=13500.0,
            initial_family="БЕЛЫЙ",
        ),
    ]
    setup_rules = [
        SetupRule(from_family="ЧЕРНЫЙ", to_family="БЕЛЫЙ", setup_min=35.0, setup_cost=4200.0),
        SetupRule(from_family="БЕЛЫЙ", to_family="ЧЕРНЫЙ", setup_min=20.0, setup_cost=2400.0),
        SetupRule(from_family="ЧЕРНЫЙ", to_family="ХАКИ", setup_min=15.0, setup_cost=1800.0),
        SetupRule(from_family="БЕЛЫЙ", to_family="ХАКИ", setup_min=25.0, setup_cost=3000.0),
    ]
    jobs = [
        JobSpec(
            id="SEW-01-CUT",
            sku="Худи оверсайз (Раскрой)",
            family="ЧЕРНЫЙ",
            quantity=300.0,
            base_duration_min=75.0,
            release_min=0.0,
            due_min=240.0,
            priority_weight=14000.0,
            allowed_machines=["РАСКРОЙ-1"],
        ),
        JobSpec(
            id="SEW-01-RUN",
            sku="Худи оверсайз (Пошив)",
            family="ЧЕРНЫЙ",
            quantity=300.0,
            base_duration_min=150.0,
            release_min=0.0,
            due_min=420.0,
            priority_weight=21000.0,
            allowed_machines=["ПОТОК-А", "ПОТОК-Б"],
            predecessor_ids=["SEW-01-CUT"],
        ),
        JobSpec(
            id="SEW-02-CUT",
            sku="Футболка базовая (Раскрой)",
            family="БЕЛЫЙ",
            quantity=500.0,
            base_duration_min=65.0,
            release_min=0.0,
            due_min=260.0,
            priority_weight=12000.0,
            allowed_machines=["РАСКРОЙ-1"],
        ),
        JobSpec(
            id="SEW-02-RUN",
            sku="Футболка базовая (Пошив)",
            family="БЕЛЫЙ",
            quantity=500.0,
            base_duration_min=135.0,
            release_min=0.0,
            due_min=450.0,
            priority_weight=18000.0,
            allowed_machines=["ПОТОК-А", "ПОТОК-Б"],
            predecessor_ids=["SEW-02-CUT"],
        ),
        JobSpec(
            id="SEW-03",
            sku="Куртка парка (Срочный ритейл)",
            family="ХАКИ",
            quantity=180.0,
            base_duration_min=160.0,
            release_min=20.0,
            due_min=400.0,
            priority_weight=28000.0,
            allowed_machines=["ПОТОК-Б"],
        ),
    ]
    return ProblemDataset(
        id="preset-apparel-sewing",
        name="Швейный цех и сборка (Раскрой -> Пошив)",
        description="Синхронизация раскройного участка и швейных потоков с переналадками по цветам нитей и лекалам.",
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        weights=ObjectiveWeights(makespan_per_hour=1800.0),
    )


def _build_ecom_fulfillment() -> ProblemDataset:
    """Фулфилмент / Селлеры маркетплейсов: фасовка, маркировка «Честный ЗНАК», отгрузка в слот."""
    machines = [
        MachineSpec(
            id="ФАСОВКА-1",
            name="Линия фасовки и термоусадки №1",
            speed_factor=1.1,
            hourly_cost=5500.0,
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=9500.0,
            initial_family="WB_BOX",
        ),
        MachineSpec(
            id="СТИКЕР-2",
            name="Линия маркировки и Честный ЗНАК №2",
            speed_factor=1.25,
            hourly_cost=4800.0,
            overtime_threshold_min=480.0,
            overtime_cost_per_hour=8500.0,
            initial_family="OZON_PALLET",
        ),
    ]
    setup_rules = [
        SetupRule(from_family="WB_BOX", to_family="OZON_PALLET", setup_min=25.0, setup_cost=2800.0),
        SetupRule(from_family="OZON_PALLET", to_family="WB_BOX", setup_min=20.0, setup_cost=2200.0),
    ]
    jobs = [
        JobSpec(
            id="MP-WB-01",
            sku="Поставка WB Коледино (Короба)",
            family="WB_BOX",
            quantity=1200.0,
            base_duration_min=110.0,
            release_min=0.0,
            due_min=210.0,
            priority_weight=24000.0,
        ),
        JobSpec(
            id="MP-OZ-02",
            sku="Поставка Ozon Хоругвино (Паллеты)",
            family="OZON_PALLET",
            quantity=900.0,
            base_duration_min=95.0,
            release_min=0.0,
            due_min=240.0,
            priority_weight=22000.0,
        ),
        JobSpec(
            id="MP-WB-03",
            sku="Поставка WB Казань (Маркировка)",
            family="WB_BOX",
            quantity=1500.0,
            base_duration_min=125.0,
            release_min=30.0,
            due_min=360.0,
            priority_weight=19000.0,
        ),
        JobSpec(
            id="MP-OZ-04",
            sku="Поставка Ozon СПб (Термоусадка)",
            family="OZON_PALLET",
            quantity=750.0,
            base_duration_min=85.0,
            release_min=60.0,
            due_min=390.0,
            priority_weight=17500.0,
        ),
    ]
    return ProblemDataset(
        id="preset-ecom-fulfillment",
        name="Селлеры и Фулфилмент (WB / Ozon слоты)",
        description="Сборка, маркировка и отгрузка партий под жёсткие временные слоты складов маркетплейсов.",
        machines=machines,
        jobs=jobs,
        setup_rules=setup_rules,
        weights=ObjectiveWeights(makespan_per_hour=1500.0),
    )


_PRESETS: dict[str, ProblemDataset] = {
    "preset-dairy-plant": _build_dairy_plant(),
    "preset-pharma-cleanroom": _build_pharma_cleanroom(),
    "preset-fmcg-bottling": _build_fmcg_stress(),
    "preset-cnc-metal": _build_cnc_metal(),
    "preset-apparel-sewing": _build_apparel_sewing(),
    "preset-ecom-fulfillment": _build_ecom_fulfillment(),
}


def list_presets() -> list[ProblemDataset]:
    """Return all built-in enterprise datasets."""
    return [ds.model_copy(deep=True) for ds in _PRESETS.values()]


def get_preset_dataset(preset_id: str) -> ProblemDataset:
    """Fetch a deep copy of a named preset dataset."""
    if preset_id not in _PRESETS:
        raise ResourceNotFoundError(f"Пресет '{preset_id}' не найден")
    return _PRESETS[preset_id].model_copy(deep=True)
