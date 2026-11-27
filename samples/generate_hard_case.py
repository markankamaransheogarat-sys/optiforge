"""Generate a maximally complex 4-stage Cable & Wire Plant Excel workbook (.xlsx)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _style_header(ws, headers: list[str], fill_hex: str = "0F172A") -> None:
    ws.append(headers)
    fill = PatternFill(start_color=fill_hex, end_color=fill_hex, fill_type="solid")
    font = Font(bold=True, color="F8FAFC", size=10)
    for idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=idx)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"


def _autofit(ws) -> None:
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(max_len + 3, 12), 40)


def build_hard_cable_plant_xlsx(out_path: Path) -> dict[str, int]:
    """Create a 4-stage (180 ops, 14 lines, 81 setup rules, 3 BOM materials) Excel case."""
    rng = random.Random(2026)
    anchor = datetime(2026, 12, 1, 8, 0)

    def dt_str(offset_min: float) -> str:
        return (anchor + timedelta(minutes=offset_min)).strftime("%d.%m.%Y %H:%M")

    wb = Workbook()

    # 1. Лист Machines (14 линий across 4 shops)
    ws_mach = wb.active
    ws_mach.title = "Machines"
    _style_header(
        ws_mach,
        [
            "id",
            "name",
            "speed_factor",
            "hourly_cost",
            "overtime_threshold_min",
            "overtime_cost_per_hour",
            "available_from_min",
            "initial_family",
            "maintenance_start_min",
            "maintenance_end_min",
        ],
    )
    machines = [
        (
            "ВОЛОЧ-1",
            "Стан грубого волочения №1",
            1.25,
            18500,
            1440,
            29000,
            dt_str(0),
            "МЕДЬ",
            dt_str(420),
            dt_str(480),
        ),
        (
            "ВОЛОЧ-2",
            "Стан среднего волочения №2",
            1.0,
            15000,
            1440,
            24000,
            dt_str(0),
            "МЕДЬ",
            "",
            "",
        ),
        (
            "ВОЛОЧ-3",
            "Стан волочения алюминия №3",
            0.9,
            13800,
            1440,
            22000,
            dt_str(60),
            "АЛЮМИНИЙ",
            "",
            "",
        ),
        (
            "СКРУТ-1",
            "Крутильная машина сигарная №1",
            1.15,
            19500,
            1440,
            31000,
            dt_str(0),
            "СЕЧ_16",
            "",
            "",
        ),
        (
            "СКРУТ-2",
            "Крутильная машина рамочная №2",
            1.0,
            17200,
            1440,
            27500,
            dt_str(0),
            "СЕЧ_50",
            dt_str(600),
            dt_str(675),
        ),
        (
            "СКРУТ-3",
            "Тяжёлая крутильная №3 (крупн. сеч.)",
            0.95,
            21000,
            1440,
            34000,
            dt_str(0),
            "СЕЧ_120",
            "",
            "",
        ),
        (
            "ЭКСТР-1",
            "Экструзионная линия ПВХ №1 (светлая)",
            1.2,
            22000,
            1440,
            35000,
            dt_str(0),
            "ПВХ_БЕЛЫЙ",
            "",
            "",
        ),
        (
            "ЭКСТР-2",
            "Экструзионная линия ПВХ №2",
            1.0,
            19000,
            1440,
            30000,
            dt_str(0),
            "ПВХ_КРАСНЫЙ",
            dt_str(780),
            dt_str(840),
        ),
        (
            "ЭКСТР-3",
            "Экструзионная линия СПЭ №3",
            1.1,
            23500,
            1440,
            37000,
            dt_str(0),
            "ПВХ_ЧЁРНЫЙ",
            "",
            "",
        ),
        (
            "ЭКСТР-4",
            "Экструзионная линия №4",
            0.9,
            17500,
            1440,
            28000,
            dt_str(120),
            "ПВХ_БЕЛЫЙ",
            "",
            "",
        ),
        (
            "БРОНЯ-1",
            "Лентобронировочная линия №1",
            1.1,
            24000,
            1440,
            39000,
            dt_str(0),
            "БРОНЯ_СТАЛЬ",
            "",
            "",
        ),
        (
            "БРОНЯ-2",
            "Лентобронировочная линия №2",
            0.95,
            21500,
            1440,
            35000,
            dt_str(0),
            "БРОНЯ_СТАЛЬ",
            dt_str(900),
            dt_str(960),
        ),
        (
            "ОТМОТ-1",
            "Линия отмотки и испытаний ОТК №1",
            1.2,
            12000,
            1440,
            19000,
            dt_str(0),
            "ТАРА_БАРАБАН",
            "",
            "",
        ),
        (
            "ОТМОТ-2",
            "Линия отмотки и испытаний ОТК №2",
            1.0,
            11000,
            1440,
            18000,
            dt_str(0),
            "ТАРА_БАРАБАН",
            "",
            "",
        ),
    ]
    for m in machines:
        ws_mach.append(list(m))
    _autofit(ws_mach)

    # 2. Лист SetupRules (матрица переналадок и промывок экструдера)
    ws_setup = wb.create_sheet("SetupRules")
    _style_header(ws_setup, ["from_family", "to_family", "setup_min", "setup_cost"])
    all_families = [
        "МЕДЬ",
        "АЛЮМИНИЙ",
        "СЕЧ_16",
        "СЕЧ_50",
        "СЕЧ_120",
        "ПВХ_БЕЛЫЙ",
        "ПВХ_КРАСНЫЙ",
        "ПВХ_ЧЁРНЫЙ",
        "БРОНЯ_СТАЛЬ",
        "ТАРА_БАРАБАН",
    ]
    setup_pairs = {
        ("МЕДЬ", "АЛЮМИНИЙ"): (55, 18000),
        ("АЛЮМИНИЙ", "МЕДЬ"): (65, 22000),
        ("СЕЧ_16", "СЕЧ_50"): (25, 7500),
        ("СЕЧ_16", "СЕЧ_120"): (45, 14000),
        ("СЕЧ_50", "СЕЧ_16"): (25, 7500),
        ("СЕЧ_50", "СЕЧ_120"): (30, 9500),
        ("СЕЧ_120", "СЕЧ_16"): (50, 16000),
        ("СЕЧ_120", "СЕЧ_50"): (35, 11000),
        # Экструзия: переход с чёрного/красного на белый — долгая чистка шнека!
        ("ПВХ_БЕЛЫЙ", "ПВХ_КРАСНЫЙ"): (20, 6500),
        ("ПВХ_БЕЛЫЙ", "ПВХ_ЧЁРНЫЙ"): (15, 5000),
        ("ПВХ_КРАСНЫЙ", "ПВХ_БЕЛЫЙ"): (75, 29000),
        ("ПВХ_КРАСНЫЙ", "ПВХ_ЧЁРНЫЙ"): (25, 8500),
        ("ПВХ_ЧЁРНЫЙ", "ПВХ_БЕЛЫЙ"): (105, 44000),
        ("ПВХ_ЧЁРНЫЙ", "ПВХ_КРАСНЫЙ"): (65, 25000),
    }
    setup_count = 0
    for fa in all_families:
        for fb in all_families:
            if fa == fb:
                s_min, s_cost = 0, 0
            elif (fa, fb) in setup_pairs:
                s_min, s_cost = setup_pairs[(fa, fb)]
            else:
                s_min, s_cost = 15, 4000
            ws_setup.append([fa, fb, s_min, s_cost])
            setup_count += 1
    _autofit(ws_setup)

    # 3. Лист Materials (Сырьё с графиком поставок)
    ws_mat = wb.create_sheet("Materials")
    _style_header(ws_mat, ["id", "name", "initial_stock", "replenishment_min", "replenishment_qty"])
    materials = [
        ("МЕДЬ_КАТАНКА", "Медная катанка ММ 8мм (т)", 24.0, dt_str(480), 80.0),
        ("АЛ_КАТАНКА", "Алюминиевая катанка АКЛП (т)", 18.0, dt_str(540), 65.0),
        ("ПВХ_ГРАНУЛА", "ПВХ-пластикат И40-13А (т)", 28.0, dt_str(600), 90.0),
    ]
    for mat in materials:
        ws_mat.append(list(mat))
    _autofit(ws_mat)

    # 4. Лист Jobs (45 клиентских контрактов x 4 передела = 180 технологических операций)
    ws_jobs = wb.create_sheet("Jobs")
    _style_header(
        ws_jobs,
        [
            "id",
            "sku",
            "family",
            "quantity",
            "base_duration_min",
            "release_min",
            "due_min",
            "priority_weight",
            "allowed_machines",
            "predecessor_ids",
            "material_id",
            "material_qty",
        ],
    )

    clients = ["Россети", "РЖД", "Газпром-Снаб", "Мосэнерго", "ЛУКОЙЛ-Энерго", "СтройКомплект"]
    cable_types = [
        ("ВВГнг(А)-LS", "МЕДЬ", "МЕДЬ_КАТАНКА", False),
        ("КГВЭВнг", "МЕДЬ", "МЕДЬ_КАТАНКА", True),
        ("АВБШв", "АЛЮМИНИЙ", "АЛ_КАТАНКА", True),
        ("АПвПу2г", "АЛЮМИНИЙ", "АЛ_КАТАНКА", True),
        ("ВБШвнг(А)-FRLS", "МЕДЬ", "МЕДЬ_КАТАНКА", True),
    ]
    sections = ["СЕЧ_16", "СЕЧ_50", "СЕЧ_120"]
    pvc_colors = ["ПВХ_БЕЛЫЙ", "ПВХ_КРАСНЫЙ", "ПВХ_ЧЁРНЫЙ"]

    job_count = 0
    for ord_num in range(1, 46):
        client = clients[(ord_num - 1) % len(clients)]
        c_name, metal_fam, metal_mat, is_armored = rng.choice(cable_types)
        sec_fam = rng.choice(sections)
        pvc_fam = rng.choice(pvc_colors)
        km = round(rng.uniform(1.5, 8.0), 1)
        order_code = f"К-{ord_num:02d}"

        # Жёсткие дедлайны: от 7 до 22 часов от начала графика (высокая конкуренция!)
        rel_offset = float(rng.choice([0, 0, 0, 60, 120, 180]))
        contract_due_offset = round(rel_offset + rng.uniform(420.0, 1320.0), 0)
        prio = float(rng.choice([18000, 32000, 55000, 95000]))  # штраф ₽/час

        # Передел 1: Волочение
        j1_id = f"{order_code}-1_ВОЛОЧ"
        d1 = round(rng.uniform(35.0, 80.0), 0)
        m1_allowed = "ВОЛОЧ-1,ВОЛОЧ-2" if metal_fam == "МЕДЬ" else "ВОЛОЧ-2,ВОЛОЧ-3"
        metal_tons = round(km * (0.45 if metal_fam == "МЕДЬ" else 0.25), 2)
        ws_jobs.append(
            [
                j1_id,
                f"[{client}] {c_name} {km}км (Волочение)",
                metal_fam,
                km,
                d1,
                dt_str(rel_offset),
                dt_str(contract_due_offset - 240),
                round(prio * 0.4, 0),
                m1_allowed,
                "",
                metal_mat,
                metal_tons,
            ]
        )

        # Передел 2: Скрутка
        j2_id = f"{order_code}-2_СКРУТ"
        d2 = round(rng.uniform(40.0, 95.0), 0)
        m2_allowed = "СКРУТ-2,СКРУТ-3" if sec_fam == "СЕЧ_120" else "СКРУТ-1,СКРУТ-2,СКРУТ-3"
        ws_jobs.append(
            [
                j2_id,
                f"[{client}] {c_name} {km}км (Скрутка {sec_fam})",
                sec_fam,
                km,
                d2,
                dt_str(rel_offset),
                dt_str(contract_due_offset - 160),
                round(prio * 0.5, 0),
                m2_allowed,
                j1_id,
                "",
                0,
            ]
        )

        # Передел 3: Экструзия изоляции
        j3_id = f"{order_code}-3_ЭКСТР"
        d3 = round(rng.uniform(45.0, 105.0), 0)
        m3_allowed = (
            "ЭКСТР-1,ЭКСТР-2,ЭКСТР-4"
            if pvc_fam == "ПВХ_БЕЛЫЙ"
            else "ЭКСТР-1,ЭКСТР-2,ЭКСТР-3,ЭКСТР-4"
        )
        pvc_tons = round(km * 0.35, 2)
        ws_jobs.append(
            [
                j3_id,
                f"[{client}] {c_name} {km}км (Изоляция {pvc_fam})",
                pvc_fam,
                km,
                d3,
                dt_str(rel_offset),
                dt_str(contract_due_offset - 80),
                round(prio * 0.7, 0),
                m3_allowed,
                j2_id,
                "ПВХ_ГРАНУЛА",
                pvc_tons,
            ]
        )

        # Передел 4: Бронирование или отмотка/ОТК (финальная отгрузка)
        j4_id = f"{order_code}-4_ФИНИШ"
        d4 = round(rng.uniform(35.0, 85.0), 0)
        f4 = "БРОНЯ_СТАЛЬ" if is_armored else "ТАРА_БАРАБАН"
        m4_allowed = "БРОНЯ-1,БРОНЯ-2" if is_armored else "ОТМОТ-1,ОТМОТ-2"
        ws_jobs.append(
            [
                j4_id,
                f"[{client}] {c_name} {km}км ({'Броня' if is_armored else 'Отмотка ОТК'})",
                f4,
                km,
                d4,
                dt_str(rel_offset),
                dt_str(contract_due_offset),
                prio,
                m4_allowed,
                j3_id,
                "",
                0,
            ]
        )
        job_count += 4

    _autofit(ws_jobs)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return {
        "jobs": job_count,
        "machines": len(machines),
        "setups": setup_count,
        "materials": len(materials),
    }


if __name__ == "__main__":
    stats = build_hard_cable_plant_xlsx(Path(__file__).resolve().parent / "hard_cable_plant.xlsx")
    print("Generated:", stats)
