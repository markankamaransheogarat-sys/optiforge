"""Industry-ready multi-domain templates for OptiForge Universal Constructor."""

from __future__ import annotations

from app.universal.models import (
    BusinessConstraint,
    DecisionVariable,
    UniversalModel,
)


def list_universal_templates() -> list[UniversalModel]:
    """Return 6 pre-built senior-grade models across FP&A, Rail, HR, Sales, Banking & Logistics."""
    fpa_model = UniversalModel(
        id="univ-fpa-cashflow",
        domain_category="fpa",
        version_tag="План Q1",
        name="FP&A: Бюджетирование (БДР/БДДС) и закрытие кассовых разрывов",
        description=(
            "Максимизация чистой маржи при планировании выручки B2B/Розницы, запуске CAPEX "
            "и выборе оптимальных источников закрытия кассового разрыва (овердрафт vs факторинг) "
            "при жёстком неснижаемом остатке кэша >= 15 млн ₽."
        ),
        sense="maximize",
        variables=[
            DecisionVariable(
                id="REV_CORP",
                name="Выручка B2B / Контракты",
                unit="млн ₽",
                lower_bound=60.0,
                upper_bound=120.0,
                obj_coeff=0.24,
            ),
            DecisionVariable(
                id="REV_RETAIL",
                name="Выручка Розница / Сети",
                unit="млн ₽",
                lower_bound=40.0,
                upper_bound=100.0,
                obj_coeff=0.31,
            ),
            DecisionVariable(
                id="CAPEX_M1",
                name="Запуск линии CAPEX в М1 (Да=1 / Перенос=0)",
                var_type="binary",
                unit="0/1",
                obj_coeff=4.5,
            ),
            DecisionVariable(
                id="OVERDRAFT_M1",
                name="Краткосрочный овердрафт в М1 (ставка 2.5%)",
                unit="млн ₽",
                lower_bound=0.0,
                upper_bound=35.0,
                obj_coeff=-0.025,
            ),
            DecisionVariable(
                id="FACTOR_M2",
                name="Факторинг дебиторки в М2 (ставка 1.8%)",
                unit="млн ₽",
                lower_bound=0.0,
                upper_bound=40.0,
                obj_coeff=-0.018,
            ),
            DecisionVariable(
                id="OPEX_MKT",
                name="Переменный OPEX (маркетинг и бонусы)",
                unit="млн ₽",
                lower_bound=10.0,
                upper_bound=30.0,
                obj_coeff=-0.40,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="CASH_M1",
                name="БДДС М1: Денежный баланс без кассового разрыва (>= 40 усл.)",
                operator=">=",
                rhs=40.0,
                unit="млн ₽",
                coefficients={
                    "REV_CORP": 0.15,
                    "REV_RETAIL": 0.20,
                    "CAPEX_M1": -18.0,
                    "OVERDRAFT_M1": 1.0,
                    "OPEX_MKT": -0.5,
                },
            ),
            BusinessConstraint(
                id="CASH_M2",
                name="БДДС М2: Возврат овердрафта + кэш-резерв (>= 28 усл.)",
                operator=">=",
                rhs=28.0,
                unit="млн ₽",
                coefficients={
                    "REV_CORP": 0.25,
                    "REV_RETAIL": 0.25,
                    "OVERDRAFT_M1": -1.025,
                    "FACTOR_M2": 1.0,
                    "OPEX_MKT": -0.5,
                },
            ),
            BusinessConstraint(
                id="CAP_SUPPLY",
                name="Мощность отгрузки по БДР (<= 185 млн ₽)",
                operator="<=",
                rhs=185.0,
                unit="млн ₽",
                coefficients={"REV_CORP": 1.0, "REV_RETAIL": 1.0},
            ),
            BusinessConstraint(
                id="MKT_SUPPORT",
                name="Минимальный OPEX на поддержку розницы (>= 4)",
                operator=">=",
                rhs=4.0,
                unit="млн ₽",
                coefficients={"OPEX_MKT": 1.0, "REV_RETAIL": -0.12},
            ),
            BusinessConstraint(
                id="COVENANT_DEBT",
                name="Банковский ковенант: лимит краткосрочного долга (<= 50 млн ₽)",
                operator="<=",
                rhs=50.0,
                unit="млн ₽",
                coefficients={"OVERDRAFT_M1": 1.0, "FACTOR_M2": 1.0},
            ),
        ],
    )

    rail_model = UniversalModel(
        id="univ-rail-fleet",
        domain_category="rail_fleet",
        version_tag="План",
        name="ЖД и Логистика: Оптимизация парка грузовых вагонов (MILP)",
        description=(
            "Маршрутизация полувагонов между Кузбассом, Уралом и Портом: "
            "максимизация доходности гружёных рейсов с минимизацией порожнего пробега, "
            "балансировкой узлов, лимитом ПТО депо и привлечением аренды."
        ),
        sense="maximize",
        variables=[
            DecisionVariable(
                id="LOAD_UP",
                name="Гружёные рейсы: Кузбасс -> Порт",
                var_type="integer",
                unit="ваг.",
                lower_bound=0.0,
                upper_bound=140.0,
                obj_coeff=95.0,
            ),
            DecisionVariable(
                id="LOAD_UM",
                name="Гружёные рейсы: Кузбасс -> Урал",
                var_type="integer",
                unit="ваг.",
                lower_bound=0.0,
                upper_bound=110.0,
                obj_coeff=72.0,
            ),
            DecisionVariable(
                id="LOAD_MP",
                name="Гружёные рейсы: Урал -> Порт",
                var_type="integer",
                unit="ваг.",
                lower_bound=0.0,
                upper_bound=90.0,
                obj_coeff=88.0,
            ),
            DecisionVariable(
                id="EMPTY_PU",
                name="Порожний возврат: Порт -> Кузбасс",
                var_type="integer",
                unit="ваг.",
                lower_bound=0.0,
                upper_bound=180.0,
                obj_coeff=-18.0,
            ),
            DecisionVariable(
                id="EMPTY_PM",
                name="Порожний возврат: Порт -> Урал",
                var_type="integer",
                unit="ваг.",
                lower_bound=0.0,
                upper_bound=120.0,
                obj_coeff=-14.0,
            ),
            DecisionVariable(
                id="LEASE_WAG",
                name="Привлечение вагонов в аренду (Кузбасс)",
                var_type="integer",
                unit="ваг.",
                lower_bound=0.0,
                upper_bound=60.0,
                obj_coeff=-22.0,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="BAL_KUZBASS",
                name="Баланс парка по ст. Кузбасс (своих 120 + аренда + порожняк)",
                operator=">=",
                rhs=-120.0,
                unit="ваг.",
                coefficients={
                    "EMPTY_PU": 1.0,
                    "LEASE_WAG": 1.0,
                    "LOAD_UP": -1.0,
                    "LOAD_UM": -1.0,
                },
            ),
            BusinessConstraint(
                id="BAL_URAL",
                name="Баланс парка по ст. Урал (подсыл >= погрузки)",
                operator=">=",
                rhs=0.0,
                unit="ваг.",
                coefficients={"LOAD_UM": 1.0, "EMPTY_PM": 1.0, "LOAD_MP": -1.0},
            ),
            BusinessConstraint(
                id="BAL_PORT",
                name="Баланс парка в Порту (выгрузка >= порожнего отправления)",
                operator=">=",
                rhs=0.0,
                unit="ваг.",
                coefficients={
                    "LOAD_UP": 1.0,
                    "LOAD_MP": 1.0,
                    "EMPTY_PU": -1.0,
                    "EMPTY_PM": -1.0,
                },
            ),
            BusinessConstraint(
                id="DEPO_PTO",
                name="Пропускная способность ПТО / ТОР депо Кузбасс (<= 185 ваг.)",
                operator="<=",
                rhs=185.0,
                unit="ваг.",
                coefficients={"LOAD_UP": 1.0, "LOAD_UM": 1.0},
            ),
            BusinessConstraint(
                id="PORT_SLA",
                name="Экспортный контракт на вывоз в Порт (>= 140 ваг.)",
                operator=">=",
                rhs=140.0,
                unit="ваг.",
                coefficients={"LOAD_UP": 1.0, "LOAD_MP": 1.0},
            ),
            BusinessConstraint(
                id="EMPTY_RATIO",
                name="KPI доли порожнего пробега (<= 45% от общего оборота)",
                operator="<=",
                rhs=0.0,
                unit="доля",
                coefficients={
                    "EMPTY_PU": 0.55,
                    "EMPTY_PM": 0.55,
                    "LOAD_UP": -0.45,
                    "LOAD_UM": -0.45,
                    "LOAD_MP": -0.45,
                },
            ),
        ],
    )

    hr_model = UniversalModel(
        id="univ-hr-wfm",
        domain_category="hr_wfm",
        version_tag="План",
        name="Персонал (HR / WFM): Оптимизация смен, ФОТ и допусков",
        description=(
            "Минимизация недельного ФОТ (тыс. ₽) при закрытии дневных и ночных постов, "
            "соблюдении соотношения старших специалистов и линейных операторов и лимита переработок по ТК РФ."
        ),
        sense="minimize",
        variables=[
            DecisionVariable(
                id="SHIFT_SR",
                name="Смены старших операторов / наладчиков",
                var_type="integer",
                unit="смен",
                lower_bound=4.0,
                upper_bound=40.0,
                obj_coeff=14.5,
            ),
            DecisionVariable(
                id="SHIFT_OP",
                name="Смены линейных операторов",
                var_type="integer",
                unit="смен",
                lower_bound=0.0,
                upper_bound=80.0,
                obj_coeff=9.2,
            ),
            DecisionVariable(
                id="SHIFT_NGT",
                name="Ночные смены (надбавка +40%)",
                var_type="integer",
                unit="смен",
                lower_bound=2.0,
                upper_bound=30.0,
                obj_coeff=13.8,
            ),
            DecisionVariable(
                id="SHIFT_OVT",
                name="Сверхурочные / аутстафф-смены",
                var_type="integer",
                unit="смен",
                lower_bound=0.0,
                upper_bound=20.0,
                obj_coeff=18.0,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="DAY_PEAK",
                name="Потребность дневных постов (>= 52 смен)",
                operator=">=",
                rhs=52.0,
                unit="смен",
                coefficients={"SHIFT_SR": 1.0, "SHIFT_OP": 1.0, "SHIFT_OVT": 0.5},
            ),
            BusinessConstraint(
                id="NIGHT_POSTS",
                name="Потребность ночных постов (>= 14 смен)",
                operator=">=",
                rhs=14.0,
                unit="смен",
                coefficients={"SHIFT_NGT": 1.0, "SHIFT_OVT": 0.5},
            ),
            BusinessConstraint(
                id="SUPERVISION",
                name="Допуск промбезопасности: >= 1 старший на 4 линейных",
                operator=">=",
                rhs=0.0,
                unit="чел.",
                coefficients={"SHIFT_SR": 4.0, "SHIFT_OP": -1.0},
            ),
            BusinessConstraint(
                id="TK_OVERTIME",
                name="Ограничение ТК РФ: переработки <= 15% от штатных смен",
                operator="<=",
                rhs=0.0,
                unit="смен",
                coefficients={
                    "SHIFT_OVT": 1.0,
                    "SHIFT_SR": -0.15,
                    "SHIFT_OP": -0.15,
                    "SHIFT_NGT": -0.15,
                },
            ),
        ],
    )

    sales_sop_model = UniversalModel(
        id="univ-sales-sop",
        domain_category="sales_sop",
        version_tag="План",
        name="Продажи и S&OP: Сбытовой микс каналов и эластичность (SLSQP)",
        description=(
            "Нелинейная оптимизация портфеля продаж по 4 каналам сбыта (Опт, Федеральные сети, "
            "Маркетплейсы, Экспорт) с учётом убывающей маржи/ДРР и мощностей производства."
        ),
        sense="maximize",
        variables=[
            DecisionVariable(
                id="CH_OPT",
                name="Оптовые дистрибьюторы",
                unit="млн ₽",
                lower_bound=20.0,
                upper_bound=90.0,
                obj_coeff=0.18,
                quad_coeff=-0.0005,
            ),
            DecisionVariable(
                id="CH_RETAIL",
                name="Федеральные торговые сети",
                unit="млн ₽",
                lower_bound=25.0,
                upper_bound=110.0,
                obj_coeff=0.29,
                quad_coeff=-0.0009,
            ),
            DecisionVariable(
                id="CH_MP",
                name="Маркетплейсы (учёт комиссии и ДРР)",
                unit="млн ₽",
                lower_bound=10.0,
                upper_bound=75.0,
                obj_coeff=0.36,
                quad_coeff=-0.0022,
            ),
            DecisionVariable(
                id="CH_EXP",
                name="Экспортные контракты",
                unit="млн ₽",
                lower_bound=5.0,
                upper_bound=50.0,
                obj_coeff=0.26,
                quad_coeff=-0.0010,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="PLANT_CAP",
                name="Предел производственной мощности S&OP (<= 210 млн ₽)",
                operator="<=",
                rhs=210.0,
                unit="млн ₽",
                coefficients={"CH_OPT": 1.0, "CH_RETAIL": 1.0, "CH_MP": 1.0, "CH_EXP": 1.0},
            ),
            BusinessConstraint(
                id="SLA_CORE",
                name="Контрактный минимум Опт + Сети (>= 90 млн ₽)",
                operator=">=",
                rhs=90.0,
                unit="млн ₽",
                coefficients={"CH_OPT": 1.0, "CH_RETAIL": 1.0},
            ),
            BusinessConstraint(
                id="MP_FULFILL",
                name="Пропускная способность фулфилмента МП (<= 55 млн ₽)",
                operator="<=",
                rhs=55.0,
                unit="млн ₽",
                coefficients={"CH_MP": 1.0},
            ),
            BusinessConstraint(
                id="FX_FLOOR",
                name="Доля экспортной валютной выручки (>= 15% микса)",
                operator=">=",
                rhs=0.0,
                unit="доля",
                coefficients={
                    "CH_EXP": 0.85,
                    "CH_OPT": -0.15,
                    "CH_RETAIL": -0.15,
                    "CH_MP": -0.15,
                },
            ),
        ],
    )

    bank_model = UniversalModel(
        id="univ-bank-portfolio",
        domain_category="banking",
        version_tag="План",
        name="Финансы и Банк: Оптимальный портфель активов 100 млн ₽ (LP)",
        description=(
            "Распределение капитала банка по 5 кредитно-инвестиционным продуктам с максимизацией "
            "чистой доходности (NII) при жёстких лимитах ЦБ (RWA <= 72, ликвидность ОФЗ >= 20%)."
        ),
        sense="maximize",
        variables=[
            DecisionVariable(
                id="CORP",
                name="Корпоративные кредиты (16.5% чист.)",
                unit="млн ₽",
                lower_bound=10.0,
                upper_bound=50.0,
                obj_coeff=0.165,
            ),
            DecisionVariable(
                id="MORT",
                name="Ипотечный портфель (13.2% чист.)",
                unit="млн ₽",
                lower_bound=15.0,
                upper_bound=60.0,
                obj_coeff=0.132,
            ),
            DecisionVariable(
                id="SME",
                name="Кредиты МСБ (21.0% чист.)",
                unit="млн ₽",
                lower_bound=5.0,
                upper_bound=30.0,
                obj_coeff=0.210,
            ),
            DecisionVariable(
                id="FACT",
                name="Факторинг цепей поставок (24.5% чист.)",
                unit="млн ₽",
                lower_bound=0.0,
                upper_bound=20.0,
                obj_coeff=0.245,
            ),
            DecisionVariable(
                id="OFZ",
                name="Ликвидные ОФЗ / РЕПО (14.8% чист.)",
                unit="млн ₽",
                lower_bound=10.0,
                upper_bound=40.0,
                obj_coeff=0.148,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="C_CAP",
                name="Совокупный капитал к размещению (<= 100 млн ₽)",
                operator="<=",
                rhs=100.0,
                unit="млн ₽",
                coefficients={"CORP": 1, "MORT": 1, "SME": 1, "FACT": 1, "OFZ": 1},
            ),
            BusinessConstraint(
                id="C_RWA",
                name="Лимит взвешенного риска RWA (<= 72)",
                operator="<=",
                rhs=72.0,
                unit="ед.",
                coefficients={"CORP": 0.85, "MORT": 0.5, "SME": 1.15, "FACT": 0.9, "OFZ": 0.0},
            ),
            BusinessConstraint(
                id="C_LIQ",
                name="Обязательная ликвидность в ОФЗ (>= 20% портфеля)",
                operator=">=",
                rhs=20.0,
                unit="млн ₽",
                coefficients={"OFZ": 1},
            ),
            BusinessConstraint(
                id="C_RISK_CAP",
                name="Доля высокодоходного МСБ + Факторинг (<= 35 млн ₽)",
                operator="<=",
                rhs=35.0,
                unit="млн ₽",
                coefficients={"SME": 1, "FACT": 1},
            ),
        ],
    )

    procurement_mix = UniversalModel(
        id="univ-logistics-mix",
        domain_category="logistics",
        version_tag="План",
        name="Агрологистика и Склад: Закупки с рейсами фур и холодильником (MILP)",
        description=(
            "Минимизация затрат на закупку сырья и доставку (включая целые рейсы фур) "
            "при жёстком спросе производства и лимите холодильного склада."
        ),
        sense="minimize",
        variables=[
            DecisionVariable(
                id="SUP_A_TON",
                name="Закупка у Поставщика А",
                var_type="continuous",
                unit="т",
                lower_bound=0,
                upper_bound=120,
                obj_coeff=42000,
            ),
            DecisionVariable(
                id="SUP_A_TRUCK",
                name="Рейсы Поставщика А (0/1)",
                var_type="binary",
                unit="рейс",
                obj_coeff=18000,
            ),
            DecisionVariable(
                id="SUP_B_TON",
                name="Закупка у Поставщика Б",
                var_type="continuous",
                unit="т",
                lower_bound=0,
                upper_bound=90,
                obj_coeff=39500,
            ),
            DecisionVariable(
                id="SUP_B_TRUCK",
                name="Рейсы Поставщика Б (0/1)",
                var_type="binary",
                unit="рейс",
                obj_coeff=32000,
            ),
            DecisionVariable(
                id="SUP_C_TON",
                name="Срочный поставщик В",
                var_type="continuous",
                unit="т",
                lower_bound=0,
                upper_bound=60,
                obj_coeff=48000,
            ),
        ],
        constraints=[
            BusinessConstraint(
                id="DEMAND",
                name="Потребность производства (>= 150 т)",
                operator=">=",
                rhs=150.0,
                unit="т",
                coefficients={"SUP_A_TON": 1, "SUP_B_TON": 1, "SUP_C_TON": 1},
            ),
            BusinessConstraint(
                id="COLD_CAP",
                name="Вместимость холодильника (<= 175 т)",
                operator="<=",
                rhs=175.0,
                unit="т",
                coefficients={"SUP_A_TON": 1, "SUP_B_TON": 1, "SUP_C_TON": 1},
            ),
            BusinessConstraint(
                id="LINK_A",
                name="Привязка объёма А к запуску фуры (<= 0)",
                operator="<=",
                rhs=0.0,
                unit="т",
                coefficients={"SUP_A_TON": 1, "SUP_A_TRUCK": -120},
            ),
            BusinessConstraint(
                id="LINK_B",
                name="Привязка объёма Б к запуску фуры (<= 0)",
                operator="<=",
                rhs=0.0,
                unit="т",
                coefficients={"SUP_B_TON": 1, "SUP_B_TRUCK": -90},
            ),
        ],
    )

    return [fpa_model, rail_model, hr_model, sales_sop_model, bank_model, procurement_mix]
