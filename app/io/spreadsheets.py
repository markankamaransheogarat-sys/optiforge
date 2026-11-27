"""Smart CSV / multi-sheet XLSX parser and executive Excel report exporter."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.domain.errors import SchemaImportError
from app.domain.models import (
    JobSpec,
    MachineSpec,
    MaterialSpec,
    ObjectiveWeights,
    OptimizationResult,
    ProblemDataset,
    SetupRule,
)

_HEADER_ALIASES: dict[str, str] = {
    # Job fields (EN + RU)
    "id": "id",
    "job_id": "id",
    "order_id": "id",
    "код": "id",
    "номер": "id",
    "sku": "sku",
    "product": "sku",
    "name": "sku",
    "товар": "sku",
    "наименование": "sku",
    "family": "family",
    "group": "family",
    "семейство": "family",
    "группа": "family",
    "quantity": "quantity",
    "qty": "quantity",
    "количество": "quantity",
    "объем": "quantity",
    "base_duration_min": "base_duration_min",
    "duration_min": "base_duration_min",
    "duration": "base_duration_min",
    "длительность": "base_duration_min",
    "время_мин": "base_duration_min",
    "release_min": "release_min",
    "release": "release_min",
    "доступен_с": "release_min",
    "due_min": "due_min",
    "due": "due_min",
    "deadline": "due_min",
    "дедлайн": "due_min",
    "срок": "due_min",
    "priority_weight": "priority_weight",
    "priority": "priority_weight",
    "weight": "priority_weight",
    "приоритет": "priority_weight",
    "штраф": "priority_weight",
    "allowed_machines": "allowed_machines",
    "machines": "allowed_machines",
    "линии": "allowed_machines",
    "станки": "allowed_machines",
    "material_id": "material_id",
    "material": "material_id",
    "сырье": "material_id",
    "material_qty": "material_qty",
    "расход_сырья": "material_qty",
    # Machine fields
    "speed_factor": "speed_factor",
    "speed": "speed_factor",
    "скорость": "speed_factor",
    "hourly_cost": "hourly_cost",
    "cost_per_hour": "hourly_cost",
    "стоимость_часа": "hourly_cost",
    "overtime_threshold_min": "overtime_threshold_min",
    "overtime_cost_per_hour": "overtime_cost_per_hour",
    "available_from_min": "available_from_min",
    "initial_family": "initial_family",
    "maintenance_start_min": "maintenance_start_min",
    "maintenance_end_min": "maintenance_end_min",
    # Setup fields
    "from_family": "from_family",
    "from": "from_family",
    "от": "from_family",
    "to_family": "to_family",
    "to": "to_family",
    "к": "to_family",
    "setup_min": "setup_min",
    "переналадка_мин": "setup_min",
    "setup_cost": "setup_cost",
    "переналадка_стоимость": "setup_cost",
    # Material fields
    "initial_stock": "initial_stock",
    "stock": "initial_stock",
    "остаток": "initial_stock",
    "replenishment_min": "replenishment_min",
    "replenishment_qty": "replenishment_qty",
}


def _normalize_header(raw: Any) -> str:
    clean = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ_]+", "_", str(raw or "").strip().lower()).strip("_")
    return _HEADER_ALIASES.get(clean, clean)


def _to_float(val: Any, default: float | None = None) -> float | None:
    if val is None or str(val).strip() == "":
        return default
    try:
        return float(str(val).replace(",", ".").strip())
    except ValueError as exc:
        raise SchemaImportError(f"Expected numeric value, got '{val}'") from exc


def _parse_rows_to_dicts(rows: list[list[Any]]) -> list[dict[str, Any]]:
    non_empty = [r for r in rows if any(cell is not None and str(cell).strip() != "" for cell in r)]
    if len(non_empty) < 2:
        return []
    headers = [_normalize_header(h) for h in non_empty[0]]
    records: list[dict[str, Any]] = []
    for r in non_empty[1:]:
        rec: dict[str, Any] = {}
        for idx, h in enumerate(headers):
            if not h:
                continue
            val = r[idx] if idx < len(r) else None
            rec[h] = val
        if any(v is not None and str(v).strip() != "" for v in rec.values()):
            records.append(rec)
    return records


def _parse_jobs(records: list[dict[str, Any]]) -> list[JobSpec]:
    jobs: list[JobSpec] = []
    for idx, rec in enumerate(records, start=1):
        j_id = str(rec.get("id") or f"J{idx:03d}").strip()
        sku = str(rec.get("sku") or f"SKU-{j_id}").strip()
        family = str(rec.get("family") or "GENERAL").strip()
        qty = _to_float(rec.get("quantity"), 100.0) or 100.0
        dur = _to_float(rec.get("base_duration_min"), None)
        if dur is None or dur <= 0:
            raise SchemaImportError(
                f"Row {idx}: missing valid positive 'base_duration_min' for job '{j_id}'"
            )
        rel = _to_float(rec.get("release_min"), 0.0) or 0.0
        due = _to_float(rec.get("due_min"), rel + dur * 3.0)
        assert due is not None
        prio = _to_float(rec.get("priority_weight"), 100.0) or 100.0

        raw_allowed = rec.get("allowed_machines")
        allowed: list[str] = []
        if raw_allowed is not None and str(raw_allowed).strip() != "":
            allowed = [
                part.strip() for part in re.split(r"[,;|]+", str(raw_allowed)) if part.strip()
            ]

        mat_id_raw = rec.get("material_id")
        mat_id = (
            str(mat_id_raw).strip() if mat_id_raw is not None and str(mat_id_raw).strip() else None
        )
        mat_qty = _to_float(rec.get("material_qty"), 0.0) or 0.0

        jobs.append(
            JobSpec(
                id=j_id,
                sku=sku,
                family=family,
                quantity=qty,
                base_duration_min=dur,
                release_min=rel,
                due_min=max(due, 1.0),
                priority_weight=prio,
                allowed_machines=allowed,
                material_id=mat_id,
                material_qty=mat_qty,
            )
        )
    return jobs


def _parse_machines(records: list[dict[str, Any]]) -> list[MachineSpec]:
    machines: list[MachineSpec] = []
    for idx, rec in enumerate(records, start=1):
        m_id = str(rec.get("id") or f"M{idx}").strip()
        name = str(rec.get("sku") or rec.get("name") or f"Line {m_id}").strip()
        maint_s = _to_float(rec.get("maintenance_start_min"), None)
        maint_e = _to_float(rec.get("maintenance_end_min"), None)
        machines.append(
            MachineSpec(
                id=m_id,
                name=name,
                speed_factor=_to_float(rec.get("speed_factor"), 1.0) or 1.0,
                hourly_cost=_to_float(rec.get("hourly_cost"), 120.0) or 120.0,
                overtime_threshold_min=_to_float(rec.get("overtime_threshold_min"), 480.0) or 480.0,
                overtime_cost_per_hour=_to_float(rec.get("overtime_cost_per_hour"), 220.0) or 220.0,
                available_from_min=_to_float(rec.get("available_from_min"), 0.0) or 0.0,
                initial_family=str(rec.get("initial_family") or "IDLE").strip(),
                maintenance_start_min=maint_s,
                maintenance_end_min=maint_e,
            )
        )
    return machines


def _parse_setup_rules(records: list[dict[str, Any]]) -> list[SetupRule]:
    rules: list[SetupRule] = []
    for idx, rec in enumerate(records, start=1):
        fa = str(rec.get("from_family") or "").strip()
        fb = str(rec.get("to_family") or "").strip()
        if not fa or not fb:
            raise SchemaImportError(f"SetupRules row {idx}: missing 'from_family' or 'to_family'")
        rules.append(
            SetupRule(
                from_family=fa,
                to_family=fb,
                setup_min=_to_float(rec.get("setup_min"), 0.0) or 0.0,
                setup_cost=_to_float(rec.get("setup_cost"), 0.0) or 0.0,
            )
        )
    return rules


def _parse_materials(records: list[dict[str, Any]]) -> list[MaterialSpec]:
    materials: list[MaterialSpec] = []
    for idx, rec in enumerate(records, start=1):
        mat_id = str(rec.get("id") or f"MAT{idx}").strip()
        name = str(rec.get("sku") or rec.get("name") or mat_id).strip()
        materials.append(
            MaterialSpec(
                id=mat_id,
                name=name,
                initial_stock=_to_float(rec.get("initial_stock"), 0.0) or 0.0,
                replenishment_min=_to_float(rec.get("replenishment_min"), None),
                replenishment_qty=_to_float(rec.get("replenishment_qty"), 0.0) or 0.0,
            )
        )
    return materials


def _default_machines_for_jobs(jobs: list[JobSpec]) -> list[MachineSpec]:
    """Infer machine list from allowed_machines or provision 3 balanced lines."""
    discovered: list[str] = []
    seen: set[str] = set()
    for j in jobs:
        for mid in j.allowed_machines:
            if mid not in seen:
                seen.add(mid)
                discovered.append(mid)
    if not discovered:
        discovered = ["LINE-1", "LINE-2", "LINE-3"]
    return [MachineSpec(id=mid, name=f"Production {mid}", speed_factor=1.0) for mid in discovered]


def _parse_delimited_text(
    text: str, source_label: str, dataset_name: str | None = None
) -> ProblemDataset:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise SchemaImportError(
            "Таблица должна содержать строку заголовков и хотя бы одну строку данных"
        )
    head = lines[0]
    if head.count("\t") >= max(head.count(";"), head.count(","), 1):
        sep = "\t"
    elif head.count(";") > head.count(","):
        sep = ";"
    else:
        sep = ","
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=sep))
    records = _parse_rows_to_dicts(rows)
    if not records:
        raise SchemaImportError("В таблице не найдены строки с данными")
    jobs = _parse_jobs(records)
    machines = _default_machines_for_jobs(jobs)
    return ProblemDataset(
        name=dataset_name or f"Импорт ({source_label})",
        description=f"Загружено из {source_label} ({len(jobs)} заказов)",
        machines=machines,
        jobs=jobs,
    )


def parse_pasted_table(raw_text: str, dataset_name: str | None = None) -> ProblemDataset:
    """Parse raw TSV/CSV text pasted directly from Excel or Google Sheets."""
    return _parse_delimited_text(raw_text, "буфера обмена Excel/CSV", dataset_name=dataset_name)


def parse_spreadsheet_upload(
    filename: str,
    content: bytes,
    dataset_name: str | None = None,
) -> ProblemDataset:
    """Parse uploaded .xlsx, .csv, .tsv, or .json into a validated ProblemDataset."""
    lower = filename.lower()
    inferred_name = dataset_name or re.sub(r"\.[^.]+$", "", filename) or "Импортированный план"

    if lower.endswith(".json"):
        try:
            payload = json.loads(content.decode("utf-8"))
            if "name" not in payload:
                payload["name"] = inferred_name
            return ProblemDataset.model_validate(payload)
        except Exception as exc:
            raise SchemaImportError(f"Некорректный JSON-файл: {exc}") from exc

    if lower.endswith(".csv") or lower.endswith(".tsv") or lower.endswith(".txt"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1251", errors="replace")
        return _parse_delimited_text(text, filename, dataset_name=inferred_name)

    if lower.endswith(".xlsx"):
        try:
            wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        except Exception as exc:
            raise SchemaImportError(f"Could not open XLSX workbook: {exc}") from exc

        sheet_map = {name.strip().lower(): name for name in wb.sheetnames}

        def _read_sheet(candidates: tuple[str, ...]) -> list[dict[str, Any]]:
            for cand in candidates:
                if cand in sheet_map:
                    ws = wb[sheet_map[cand]]
                    return _parse_rows_to_dicts([list(r) for r in ws.iter_rows(values_only=True)])
            return []

        job_recs = _read_sheet(("jobs", "orders", "заказы", "операции"))
        if not job_recs and wb.sheetnames:
            # Fallback to first sheet as jobs table
            ws0 = wb[wb.sheetnames[0]]
            job_recs = _parse_rows_to_dicts([list(r) for r in ws0.iter_rows(values_only=True)])
        if not job_recs:
            raise SchemaImportError("XLSX workbook does not contain a valid Jobs/Orders sheet")

        jobs = _parse_jobs(job_recs)
        mach_recs = _read_sheet(("machines", "lines", "линии", "станки"))
        machines = _parse_machines(mach_recs) if mach_recs else _default_machines_for_jobs(jobs)
        setup_recs = _read_sheet(
            ("setuprules", "setup_rules", "setup", "changeovers", "переналадки")
        )
        setups = _parse_setup_rules(setup_recs) if setup_recs else []
        mat_recs = _read_sheet(("materials", "inventory", "сырье"))
        materials = _parse_materials(mat_recs) if mat_recs else []

        return ProblemDataset(
            name=inferred_name,
            description=f"Imported from XLSX ({filename})",
            machines=machines,
            jobs=jobs,
            setup_rules=setups,
            materials=materials,
            weights=ObjectiveWeights(),
        )

    raise SchemaImportError("Unsupported file format. Please upload .xlsx, .csv, or .json")


def _style_sheet_header(ws: Any, headers: list[str], fill_hex: str = "0F172A") -> None:
    ws.append(headers)
    fill = PatternFill(start_color=fill_hex, end_color=fill_hex, fill_type="solid")
    font = Font(bold=True, color="F8FAFC", size=10)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"


def _autofit_columns(ws: Any) -> None:
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            val_len = len(str(cell.value or ""))
            if val_len > max_len:
                max_len = val_len
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 42)


def export_dataset_template_xlsx(dataset: ProblemDataset) -> bytes:
    """Export a ProblemDataset as a clean multi-sheet editable XLSX template."""
    wb = Workbook()

    ws_jobs = wb.active
    ws_jobs.title = "Jobs"
    _style_sheet_header(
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
            "material_id",
            "material_qty",
        ],
    )
    for j in dataset.jobs:
        ws_jobs.append(
            [
                j.id,
                j.sku,
                j.family,
                j.quantity,
                j.base_duration_min,
                j.release_min,
                j.due_min,
                j.priority_weight,
                ",".join(j.allowed_machines),
                j.material_id or "",
                j.material_qty,
            ]
        )
    _autofit_columns(ws_jobs)

    ws_mach = wb.create_sheet("Machines")
    _style_sheet_header(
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
    for m in dataset.machines:
        ws_mach.append(
            [
                m.id,
                m.name,
                m.speed_factor,
                m.hourly_cost,
                m.overtime_threshold_min,
                m.overtime_cost_per_hour,
                m.available_from_min,
                m.initial_family,
                m.maintenance_start_min if m.maintenance_start_min is not None else "",
                m.maintenance_end_min if m.maintenance_end_min is not None else "",
            ]
        )
    _autofit_columns(ws_mach)

    ws_setup = wb.create_sheet("SetupRules")
    _style_sheet_header(ws_setup, ["from_family", "to_family", "setup_min", "setup_cost"])
    for r in dataset.setup_rules:
        ws_setup.append([r.from_family, r.to_family, r.setup_min, r.setup_cost])
    _autofit_columns(ws_setup)

    ws_mat = wb.create_sheet("Materials")
    _style_sheet_header(
        ws_mat, ["id", "name", "initial_stock", "replenishment_min", "replenishment_qty"]
    )
    for mat in dataset.materials:
        ws_mat.append(
            [
                mat.id,
                mat.name,
                mat.initial_stock,
                mat.replenishment_min if mat.replenishment_min is not None else "",
                mat.replenishment_qty,
            ]
        )
    _autofit_columns(ws_mat)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_schedule_report_xlsx(result: OptimizationResult) -> bytes:
    """Generate a multi-sheet executive Excel schedule & KPI report in Russian."""
    wb = Workbook()

    # Лист 1: Сводка KPI
    ws_kpi = wb.active
    ws_kpi.title = "KPI_Сводка"
    _style_sheet_header(ws_kpi, ["Показатель", "Значение", "Примечание"], fill_hex="0D9488")
    k = result.kpis
    rows = [
        ("Сценарий / Датасет", result.dataset_name, f"ID запуска: {result.run_id}"),
        (
            "Алгоритм расчёта",
            result.method.value.upper(),
            f"Ядер CPU: {result.workers_used}, Итераций: {result.iterations}",
        ),
        ("Время расчёта (сек)", result.runtime_sec, f"Seed: {result.seed}"),
        (
            "Суммарные издержки (₽)",
            k.total_cost,
            f"Экономия vs EDD: {result.improvement_vs_edd_pct:+.2f}%",
        ),
        (
            "Штраф за опоздания (₽)",
            k.tardiness_cost,
            f"Опоздание суммарно: {k.total_tardiness_min} мин",
        ),
        (
            "Затраты на переналадки/мойки (₽)",
            k.setup_cost,
            f"Время переналадок: {k.total_setup_min} мин",
        ),
        (
            "Операционная работа линий (₽)",
            k.run_cost,
            f"Чистое время работы: {k.total_proc_min} мин",
        ),
        ("Сверхурочные (₽)", k.overtime_cost, ""),
        ("Горизонт плана / Makespan (мин)", k.makespan_min, f"{k.makespan_min / 60.0:.2f} ч"),
        ("Выполнение в срок / OTIF (%)", k.on_time_pct, f"Опоздавших заказов: {k.late_jobs_count}"),
        ("Средняя загрузка линий (%)", k.utilization_pct, ""),
        ("Дефицит сырья (ед.)", k.material_shortage_units, "0 = 100% обеспеченность сырьём"),
        (
            "Независимый аудит ограничений",
            "ПРОЙДЕН" if result.validation.is_valid else "ОШИБКИ",
            f"Проверено операций: {result.validation.checked_operations}",
        ),
    ]
    for r in rows:
        ws_kpi.append(list(r))
    _autofit_columns(ws_kpi)

    # Лист 2: Детальный график производства
    ws_sched = wb.create_sheet("План_Производства")
    _style_sheet_header(
        ws_sched,
        [
            "Линия",
            "№ в очереди",
            "Код заказа",
            "Продукт / SKU",
            "Семейство",
            "Объём",
            "Предыдущее семейство",
            "Старт переналадки (мин)",
            "Переналадка (мин)",
            "Стоимость переналадки (₽)",
            "Старт производства (мин)",
            "Окончание (мин)",
            "Длительность (мин)",
            "Дедлайн (мин)",
            "Опоздание (мин)",
            "Штраф опоздания (₽)",
            "Риск нейросети",
        ],
    )
    for op in sorted(result.operations, key=lambda o: (o.machine_id, o.position)):
        ws_sched.append(
            [
                op.machine_id,
                op.position + 1,
                op.job_id,
                op.sku,
                op.family,
                op.quantity,
                op.prev_family,
                op.setup_start_min,
                op.setup_min,
                op.setup_cost,
                op.start_min,
                op.end_min,
                op.duration_min,
                op.due_min,
                op.tardiness_min,
                op.tardiness_cost,
                op.neural_risk,
            ]
        )
    _autofit_columns(ws_sched)

    # Лист 3: Загрузка линий
    ws_mach = wb.create_sheet("Загрузка_Линий")
    _style_sheet_header(
        ws_mach,
        [
            "ID Линии",
            "Название",
            "Заказов",
            "Занято (мин)",
            "Переналадки (мин)",
            "Простой (мин)",
            "Финиш (мин)",
            "Загрузка %",
            "Работа (₽)",
            "Переналадки (₽)",
            "Сверхурочные (₽)",
            "Опоздания (₽)",
        ],
    )
    for ms in result.machine_summaries:
        ws_mach.append(
            [
                ms.machine_id,
                ms.machine_name,
                ms.job_count,
                ms.busy_min,
                ms.setup_min,
                ms.idle_min,
                ms.end_min,
                ms.utilization_pct,
                ms.run_cost,
                ms.setup_cost,
                ms.overtime_cost,
                ms.tardiness_cost,
            ]
        )
    _autofit_columns(ws_mach)

    # Лист 4: Сравнение бейзлайнов
    ws_audit = wb.create_sheet("Бенчмарк_и_Аудит")
    _style_sheet_header(
        ws_audit,
        [
            "Метод",
            "Итого издержки (₽)",
            "Опоздания (₽)",
            "Переналадки (₽)",
            "Makespan (мин)",
            "Опоздавших",
            "В срок %",
            "Время (сек)",
        ],
    )
    for b in result.baselines:
        ws_audit.append(
            [
                b.method.value.upper(),
                b.total_cost,
                b.tardiness_cost,
                b.setup_cost,
                b.makespan_min,
                b.late_jobs_count,
                b.on_time_pct,
                b.runtime_sec,
            ]
        )
    _autofit_columns(ws_audit)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
