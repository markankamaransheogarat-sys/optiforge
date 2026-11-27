"""Smart CSV/XLSX parser with calendar datetime support, column mapping, and Russian Excel export."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.domain.errors import SchemaImportError
from app.domain.models import (
    BlackoutWindow,
    JobSpec,
    MachineSpec,
    MaterialRequirement,
    MaterialSpec,
    ObjectiveWeights,
    OptimizationResult,
    ProblemDataset,
    SetupRule,
    SupplierOffer,
)

_HEADER_ALIASES: dict[str, str] = {
    # Заказы / Операции (EN + RU)
    "id": "id",
    "job_id": "id",
    "order_id": "id",
    "код": "id",
    "код_заказа": "id",
    "номер": "id",
    "номер_заказа": "id",
    "sku": "sku",
    "product": "sku",
    "name": "sku",
    "товар": "sku",
    "продукт": "sku",
    "наименование": "sku",
    "артикул": "sku",
    "family": "family",
    "group": "family",
    "семейство": "family",
    "группа": "family",
    "тип": "family",
    "quantity": "quantity",
    "qty": "quantity",
    "количество": "quantity",
    "объем": "quantity",
    "партия": "quantity",
    "base_duration_min": "base_duration_min",
    "duration_min": "base_duration_min",
    "duration": "base_duration_min",
    "длительность": "base_duration_min",
    "длительность_мин": "base_duration_min",
    "время_мин": "base_duration_min",
    "норма_мин": "base_duration_min",
    "release_min": "release_min",
    "release": "release_min",
    "release_date": "release_min",
    "доступен_с": "release_min",
    "дата_старта": "release_min",
    "due_min": "due_min",
    "due": "due_min",
    "due_date": "due_min",
    "deadline": "due_min",
    "дедлайн": "due_min",
    "срок": "due_min",
    "дата_отгрузки": "due_min",
    "срок_сдачи": "due_min",
    "priority_weight": "priority_weight",
    "priority": "priority_weight",
    "weight": "priority_weight",
    "приоритет": "priority_weight",
    "штраф": "priority_weight",
    "штраф_час": "priority_weight",
    "allowed_machines": "allowed_machines",
    "machines": "allowed_machines",
    "линии": "allowed_machines",
    "линия": "allowed_machines",
    "станки": "allowed_machines",
    "участок": "allowed_machines",
    "predecessor_ids": "predecessor_ids",
    "predecessors": "predecessor_ids",
    "предшественник": "predecessor_ids",
    "предшественники": "predecessor_ids",
    "зависит_от": "predecessor_ids",
    "material_id": "material_id",
    "material": "material_id",
    "сырье": "material_id",
    "материал": "material_id",
    "material_qty": "material_qty",
    "расход_сырья": "material_qty",
    "bom_items": "bom_items",
    "bom": "bom_items",
    "рецептура": "bom_items",
    "состав_bom": "bom_items",
    # Линии / Станки
    "speed_factor": "speed_factor",
    "speed": "speed_factor",
    "скорость": "speed_factor",
    "производительность": "speed_factor",
    "hourly_cost": "hourly_cost",
    "cost_per_hour": "hourly_cost",
    "стоимость_часа": "hourly_cost",
    "ставка_час": "hourly_cost",
    "overtime_threshold_min": "overtime_threshold_min",
    "порог_сверхурочных": "overtime_threshold_min",
    "overtime_cost_per_hour": "overtime_cost_per_hour",
    "сверхурочные_час": "overtime_cost_per_hour",
    "available_from_min": "available_from_min",
    "доступна_с": "available_from_min",
    "initial_family": "initial_family",
    "начальное_семейство": "initial_family",
    "maintenance_start_min": "maintenance_start_min",
    "то_старт": "maintenance_start_min",
    "maintenance_end_min": "maintenance_end_min",
    "то_конец": "maintenance_end_min",
    "blackout_windows": "blackout_windows",
    "blackouts": "blackout_windows",
    "окна_то": "blackout_windows",
    "сменные_паузы": "blackout_windows",
    "сменные_окна": "blackout_windows",
    # Переналадки
    "from_family": "from_family",
    "from": "from_family",
    "от": "from_family",
    "с_семейства": "from_family",
    "to_family": "to_family",
    "to": "to_family",
    "к": "to_family",
    "на_семейство": "to_family",
    "setup_min": "setup_min",
    "переналадка_мин": "setup_min",
    "мойка_мин": "setup_min",
    "setup_cost": "setup_cost",
    "переналадка_стоимость": "setup_cost",
    "мойка_цена": "setup_cost",
    # Сырьё
    "initial_stock": "initial_stock",
    "stock": "initial_stock",
    "остаток": "initial_stock",
    "начальный_остаток": "initial_stock",
    "replenishment_min": "replenishment_min",
    "поступление_время": "replenishment_min",
    "replenishment_qty": "replenishment_qty",
    "поступление_объем": "replenishment_qty",
    "shelf_life_min": "shelf_life_min",
    "срок_годности": "shelf_life_min",
    "spoilage_cost_per_unit": "spoilage_cost_per_unit",
    "стоимость_списания": "spoilage_cost_per_unit",
    "max_storage_capacity": "max_storage_capacity",
    "вместимость_склада": "max_storage_capacity",
    "holding_cost_per_unit_hr": "holding_cost_per_unit_hr",
    "стоимость_хранения_час": "holding_cost_per_unit_hr",
    # Поставщики
    "unit_price": "unit_price",
    "цена": "unit_price",
    "min_order_qty": "min_order_qty",
    "мин_партия": "min_order_qty",
    "max_order_qty": "max_order_qty",
    "макс_партия": "max_order_qty",
    "lead_time_min": "lead_time_min",
    "срок_доставки": "lead_time_min",
    "fixed_delivery_cost": "fixed_delivery_cost",
    "стоимость_доставки": "fixed_delivery_cost",
}

_DT_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
)


def _normalize_header(raw: Any) -> str:
    clean = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ_]+", "_", str(raw or "").strip().lower()).strip("_")
    return _HEADER_ALIASES.get(clean, clean)


def _try_parse_datetime(val: Any) -> datetime | None:
    if isinstance(val, datetime):
        return val.replace(tzinfo=None)
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day)
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    # Reject plain numeric strings
    if re.fullmatch(r"[-+]?\d+(?:[.,]\d+)?", s):
        return None
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def _to_float(val: Any, default: float | None = None) -> float | None:
    if val is None or str(val).strip() == "":
        return default
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(str(val).replace("\u00a0", "").replace(" ", "").replace(",", ".").strip())
    except ValueError as exc:
        raise SchemaImportError(f"Ожидалось число, получено '{val}'") from exc


def _parse_time_value(
    val: Any,
    anchor: datetime | None,
    default: float | None = None,
) -> float | None:
    """Parse either numeric minutes or a calendar datetime relative to anchor."""
    if val is None or str(val).strip() == "":
        return default
    dt = _try_parse_datetime(val)
    if dt is not None:
        if anchor is None:
            return 0.0
        return round((dt - anchor).total_seconds() / 60.0, 2)
    return _to_float(val, default=default)


def _detect_anchor_datetime(records_list: list[list[dict[str, Any]]]) -> datetime | None:
    """Find the earliest calendar timestamp across time columns if dates are used."""
    time_keys = (
        "release_min",
        "due_min",
        "available_from_min",
        "maintenance_start_min",
        "maintenance_end_min",
        "replenishment_min",
    )
    found: list[datetime] = []
    for recs in records_list:
        for rec in recs:
            for k in time_keys:
                dt = _try_parse_datetime(rec.get(k))
                if dt is not None:
                    found.append(dt)
    return min(found) if found else None


def _split_csv_list(raw: Any) -> list[str]:
    if raw is None or str(raw).strip() == "":
        return []
    return [part.strip() for part in re.split(r"[,;|]+", str(raw)) if part.strip()]


def _extract_raw_rows_from_delimited(text: str) -> list[list[Any]]:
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
    return list(csv.reader(io.StringIO("\n".join(lines)), delimiter=sep))


def _rows_to_records(
    rows: list[list[Any]],
    custom_mapping: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    non_empty = [r for r in rows if any(cell is not None and str(cell).strip() != "" for cell in r)]
    if len(non_empty) < 2:
        return []
    raw_headers = [str(h or "").strip() for h in non_empty[0]]
    mapped_headers = [
        (custom_mapping[h] if custom_mapping and h in custom_mapping else _normalize_header(h))
        for h in raw_headers
    ]
    records: list[dict[str, Any]] = []
    for r in non_empty[1:]:
        rec: dict[str, Any] = {}
        for idx, h in enumerate(mapped_headers):
            if not h or h == "__ignore__":
                continue
            rec[h] = r[idx] if idx < len(r) else None
        if any(v is not None and str(v).strip() != "" for v in rec.values()):
            records.append(rec)
    return records


def _parse_bom_items(raw: Any) -> list[MaterialRequirement]:
    if raw is None or not str(raw).strip():
        return []
    out: list[MaterialRequirement] = []
    for part in re.split(r"[,;]+", str(raw)):
        part_s = part.strip()
        if ":" not in part_s:
            continue
        mid, q_s = part_s.split(":", 1)
        q_val = _to_float(q_s, None)
        if mid.strip() and q_val is not None and q_val > 0:
            out.append(MaterialRequirement(material_id=mid.strip(), qty=q_val))
    return out


def _parse_blackout_windows(raw: Any) -> list[BlackoutWindow]:
    if raw is None or not str(raw).strip():
        return []
    out: list[BlackoutWindow] = []
    for part in re.split(r"[,;]+", str(raw)):
        m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)(?:\s*\[([^\]]+)\])?\s*$", part)
        if m:
            s_v, e_v = float(m.group(1)), float(m.group(2))
            if e_v > s_v:
                reason = (m.group(3) or "Сменный перерыв / ППР").strip()
                out.append(BlackoutWindow(start_min=s_v, end_min=e_v, reason=reason))
    return out


def _parse_jobs(records: list[dict[str, Any]], anchor: datetime | None) -> list[JobSpec]:
    jobs: list[JobSpec] = []
    for idx, rec in enumerate(records, start=1):
        j_id = str(rec.get("id") or f"З-{idx:03d}").strip()
        sku = str(rec.get("sku") or j_id).strip()
        family = str(rec.get("family") or "ОБЩЕЕ").strip()
        qty = _to_float(rec.get("quantity"), 1.0) or 1.0
        dur = _to_float(rec.get("base_duration_min"), None)
        if dur is None or dur <= 0:
            raise SchemaImportError(
                f"Строка {idx} (заказ '{j_id}'): отсутствует положительная длительность (base_duration_min / длительность)"
            )
        rel = _parse_time_value(rec.get("release_min"), anchor, 0.0) or 0.0
        rel = max(0.0, rel)
        due = _parse_time_value(rec.get("due_min"), anchor, None)
        if due is None:
            raise SchemaImportError(
                f"Строка {idx} (заказ '{j_id}'): отсутствует срок сдачи / дедлайн (due_min / дедлайн)"
            )
        prio = _to_float(rec.get("priority_weight"), 100.0)
        assert prio is not None

        allowed = _split_csv_list(rec.get("allowed_machines"))
        preds = _split_csv_list(rec.get("predecessor_ids"))

        mat_id_raw = rec.get("material_id")
        mat_id = (
            str(mat_id_raw).strip() if mat_id_raw is not None and str(mat_id_raw).strip() else None
        )
        mat_qty = _to_float(rec.get("material_qty"), 0.0) or 0.0
        bom_items = _parse_bom_items(rec.get("bom_items"))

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
                predecessor_ids=preds,
                material_id=mat_id,
                material_qty=mat_qty,
                bom_items=bom_items,
            )
        )
    return jobs


def _parse_machines(records: list[dict[str, Any]], anchor: datetime | None) -> list[MachineSpec]:
    machines: list[MachineSpec] = []
    for idx, rec in enumerate(records, start=1):
        m_id = str(rec.get("id") or f"ЛИНИЯ-{idx}").strip()
        name = str(rec.get("sku") or rec.get("name") or m_id).strip()
        avail = max(0.0, _parse_time_value(rec.get("available_from_min"), anchor, 0.0) or 0.0)
        maint_s = _parse_time_value(rec.get("maintenance_start_min"), anchor, None)
        maint_e = _parse_time_value(rec.get("maintenance_end_min"), anchor, None)
        blackouts = _parse_blackout_windows(rec.get("blackout_windows"))
        machines.append(
            MachineSpec(
                id=m_id,
                name=name,
                speed_factor=_to_float(rec.get("speed_factor"), 1.0) or 1.0,
                hourly_cost=_to_float(rec.get("hourly_cost"), 0.0) or 0.0,
                overtime_threshold_min=_to_float(rec.get("overtime_threshold_min"), 480.0) or 480.0,
                overtime_cost_per_hour=_to_float(rec.get("overtime_cost_per_hour"), 0.0) or 0.0,
                available_from_min=avail,
                initial_family=str(rec.get("initial_family") or "IDLE").strip(),
                maintenance_start_min=maint_s,
                maintenance_end_min=maint_e,
                blackout_windows=blackouts,
            )
        )
    return machines


def _parse_setup_rules(records: list[dict[str, Any]]) -> list[SetupRule]:
    rules: list[SetupRule] = []
    for idx, rec in enumerate(records, start=1):
        fa = str(rec.get("from_family") or "").strip()
        fb = str(rec.get("to_family") or "").strip()
        if not fa or not fb:
            raise SchemaImportError(
                f"Переналадки, строка {idx}: не указано 'from_family' или 'to_family'"
            )
        rules.append(
            SetupRule(
                from_family=fa,
                to_family=fb,
                setup_min=_to_float(rec.get("setup_min"), 0.0) or 0.0,
                setup_cost=_to_float(rec.get("setup_cost"), 0.0) or 0.0,
            )
        )
    return rules


def _parse_materials(records: list[dict[str, Any]], anchor: datetime | None) -> list[MaterialSpec]:
    materials: list[MaterialSpec] = []
    for idx, rec in enumerate(records, start=1):
        mat_id = str(rec.get("id") or f"СЫРЬЁ-{idx}").strip()
        name = str(rec.get("sku") or rec.get("name") or mat_id).strip()
        rep_min = _parse_time_value(rec.get("replenishment_min"), anchor, None)
        materials.append(
            MaterialSpec(
                id=mat_id,
                name=name,
                initial_stock=_to_float(rec.get("initial_stock"), 0.0) or 0.0,
                replenishment_min=rep_min,
                replenishment_qty=_to_float(rec.get("replenishment_qty"), 0.0) or 0.0,
                shelf_life_min=_to_float(rec.get("shelf_life_min"), None),
                spoilage_cost_per_unit=_to_float(rec.get("spoilage_cost_per_unit"), 0.0) or 0.0,
                max_storage_capacity=_to_float(rec.get("max_storage_capacity"), None),
                holding_cost_per_unit_hr=_to_float(rec.get("holding_cost_per_unit_hr"), 0.0) or 0.0,
            )
        )
    return materials


def _parse_suppliers(records: list[dict[str, Any]], anchor: datetime | None) -> list[SupplierOffer]:
    suppliers: list[SupplierOffer] = []
    for idx, rec in enumerate(records, start=1):
        s_id = str(rec.get("id") or f"ПОСТ-{idx}").strip()
        name = str(rec.get("sku") or rec.get("name") or s_id).strip()
        mat_id = str(rec.get("material_id") or "").strip()
        if not mat_id:
            raise SchemaImportError(f"Поставщики, строка {idx}: не указан 'material_id'")
        lead_t = max(0.0, _parse_time_value(rec.get("lead_time_min"), anchor, 0.0) or 0.0)
        suppliers.append(
            SupplierOffer(
                id=s_id,
                name=name,
                material_id=mat_id,
                unit_price=_to_float(rec.get("unit_price"), 0.0) or 0.0,
                min_order_qty=_to_float(rec.get("min_order_qty"), 0.0) or 0.0,
                max_order_qty=_to_float(rec.get("max_order_qty"), 100_000.0) or 100_000.0,
                lead_time_min=lead_t,
                fixed_delivery_cost=_to_float(rec.get("fixed_delivery_cost"), 0.0) or 0.0,
                shelf_life_min=_to_float(rec.get("shelf_life_min"), None),
            )
        )
    return suppliers


def _default_machines_for_jobs(
    jobs: list[JobSpec],
    explicit_machine_ids: list[str] | None = None,
) -> list[MachineSpec]:
    """Build machine list strictly from explicit IDs or job allowed_machines (or 1 default line)."""
    discovered: list[str] = list(explicit_machine_ids or [])
    seen = set(discovered)
    for j in jobs:
        for mid in j.allowed_machines:
            if mid not in seen:
                seen.add(mid)
                discovered.append(mid)
    if not discovered:
        discovered = ["ЛИНИЯ-1", "ЛИНИЯ-2"]
    return [MachineSpec(id=mid, name=mid, speed_factor=1.0) for mid in discovered]


def _extract_workbook_sheets(filename: str, content: bytes) -> dict[str, list[list[Any]]]:
    lower = filename.lower()
    if lower.endswith(".xlsx"):
        try:
            wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        except Exception as exc:
            raise SchemaImportError(f"Не удалось открыть книгу XLSX: {exc}") from exc
        sheets: dict[str, list[list[Any]]] = {}
        for name in wb.sheetnames:
            ws = wb[name]
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            non_empty = [r for r in rows if any(c is not None and str(c).strip() != "" for c in r)]
            if len(non_empty) >= 2:
                sheets[name] = non_empty
        if not sheets:
            raise SchemaImportError("В книге XLSX не найдены листы с таблицами данных")
        return sheets

    if lower.endswith(".csv") or lower.endswith(".tsv") or lower.endswith(".txt"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1251", errors="replace")
        return {"Orders": _extract_raw_rows_from_delimited(text)}

    raise SchemaImportError("Неподдерживаемый формат. Загрузите .xlsx, .csv, .tsv или .json")


def inspect_spreadsheet_payload(
    filename: str,
    content: bytes,
) -> dict[str, Any]:
    """Inspect uploaded spreadsheet and return sheet schemas, auto-mappings, and row previews."""
    sheets = _extract_workbook_sheets(filename, content)
    out_sheets: dict[str, Any] = {}
    all_recs: list[list[dict[str, Any]]] = []

    for s_name, rows in sheets.items():
        headers = [str(h or "").strip() for h in rows[0] if h is not None and str(h).strip() != ""]
        auto_map = {h: _normalize_header(h) for h in headers}
        preview = [
            [
                cell.isoformat()
                if isinstance(cell, (datetime, date))
                else ("" if cell is None else str(cell))
                for cell in r[: len(headers)]
            ]
            for r in rows[1:7]
        ]
        recs = _rows_to_records(rows)
        all_recs.append(recs)
        out_sheets[s_name] = {
            "columns": headers,
            "auto_mapping": auto_map,
            "preview_rows": preview,
            "row_count": max(len(rows) - 1, 0),
        }

    anchor = _detect_anchor_datetime(all_recs)
    return {
        "filename": filename,
        "sheet_names": list(sheets.keys()),
        "sheets": out_sheets,
        "detected_start_iso": anchor.isoformat() if anchor else None,
    }


def build_dataset_from_mapping(
    *,
    filename: str,
    content: bytes,
    dataset_name: str,
    jobs_sheet: str,
    jobs_mapping: dict[str, str],
    machines_sheet: str | None = None,
    machines_mapping: dict[str, str] | None = None,
    setups_sheet: str | None = None,
    setups_mapping: dict[str, str] | None = None,
    materials_sheet: str | None = None,
    materials_mapping: dict[str, str] | None = None,
    explicit_machine_ids: list[str] | None = None,
    default_setup_min: float = 0.0,
    default_setup_cost: float = 0.0,
    makespan_per_hour: float = 0.0,
    schedule_start_iso: str | None = None,
) -> ProblemDataset:
    """Build a strict ProblemDataset using explicit user column mappings with zero invented rates."""
    sheets = _extract_workbook_sheets(filename, content)
    if jobs_sheet not in sheets:
        raise SchemaImportError(f"Лист '{jobs_sheet}' не найден")

    job_recs = _rows_to_records(sheets[jobs_sheet], custom_mapping=jobs_mapping)
    if not job_recs:
        raise SchemaImportError(f"На листе '{jobs_sheet}' нет строк заказов")

    mach_recs = (
        _rows_to_records(sheets[machines_sheet], custom_mapping=machines_mapping)
        if machines_sheet and machines_sheet in sheets
        else []
    )
    setup_recs = (
        _rows_to_records(sheets[setups_sheet], custom_mapping=setups_mapping)
        if setups_sheet and setups_sheet in sheets
        else []
    )
    mat_recs = (
        _rows_to_records(sheets[materials_sheet], custom_mapping=materials_mapping)
        if materials_sheet and materials_sheet in sheets
        else []
    )

    anchor = _try_parse_datetime(schedule_start_iso) if schedule_start_iso else None
    if anchor is None:
        anchor = _detect_anchor_datetime([job_recs, mach_recs, mat_recs])

    jobs = _parse_jobs(job_recs, anchor)
    machines = (
        _parse_machines(mach_recs, anchor)
        if mach_recs
        else _default_machines_for_jobs(jobs, explicit_machine_ids)
    )
    setups = _parse_setup_rules(setup_recs) if setup_recs else []
    materials = _parse_materials(mat_recs, anchor) if mat_recs else []

    return ProblemDataset(
        name=dataset_name.strip() or filename,
        description=f"Пользовательские вводные из {filename} ({len(jobs)} заказов, {len(machines)} линий)",
        schedule_start_iso=anchor.isoformat() if anchor else None,
        machines=machines,
        jobs=jobs,
        setup_rules=setups,
        materials=materials,
        weights=ObjectiveWeights(makespan_per_hour=makespan_per_hour),
        default_setup_min=default_setup_min,
        default_setup_cost=default_setup_cost,
    )


def parse_pasted_table(raw_text: str, dataset_name: str | None = None) -> ProblemDataset:
    """Parse raw TSV/CSV text pasted directly from Excel or Google Sheets."""
    rows = _extract_raw_rows_from_delimited(raw_text)
    recs = _rows_to_records(rows)
    if not recs:
        raise SchemaImportError("Вставленная таблица не содержит данных")
    anchor = _detect_anchor_datetime([recs])
    jobs = _parse_jobs(recs, anchor)
    machines = _default_machines_for_jobs(jobs)
    return ProblemDataset(
        name=dataset_name or f"Импорт из Excel ({len(jobs)} зак.)",
        description=f"Загружено из буфера обмена ({len(jobs)} заказов)",
        schedule_start_iso=anchor.isoformat() if anchor else None,
        machines=machines,
        jobs=jobs,
        weights=ObjectiveWeights(makespan_per_hour=0.0),
    )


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

    sheets = _extract_workbook_sheets(filename, content)
    sheet_map = {name.strip().lower(): name for name in sheets}

    def _pick_recs(candidates: tuple[str, ...]) -> list[dict[str, Any]]:
        for cand in candidates:
            if cand in sheet_map:
                return _rows_to_records(sheets[sheet_map[cand]])
        return []

    job_recs = _pick_recs(("jobs", "orders", "заказы", "операции"))
    if not job_recs:
        first_sheet = next(iter(sheets.values()))
        job_recs = _rows_to_records(first_sheet)
    if not job_recs:
        raise SchemaImportError("Не найдена таблица заказов")

    mach_recs = _pick_recs(("machines", "lines", "линии", "станки"))
    setup_recs = _pick_recs(("setuprules", "setup_rules", "setup", "changeovers", "переналадки"))
    mat_recs = _pick_recs(("materials", "inventory", "сырье", "сырьё"))
    sup_recs = _pick_recs(("suppliers", "поставщики", "закупки"))

    anchor = _detect_anchor_datetime([job_recs, mach_recs, mat_recs, sup_recs])
    jobs = _parse_jobs(job_recs, anchor)
    machines = _parse_machines(mach_recs, anchor) if mach_recs else _default_machines_for_jobs(jobs)
    setups = _parse_setup_rules(setup_recs) if setup_recs else []
    materials = _parse_materials(mat_recs, anchor) if mat_recs else []
    suppliers = _parse_suppliers(sup_recs, anchor) if sup_recs else []

    return ProblemDataset(
        name=inferred_name,
        description=f"Импортировано из {filename} ({len(jobs)} заказов)",
        schedule_start_iso=anchor.isoformat() if anchor else None,
        machines=machines,
        jobs=jobs,
        setup_rules=setups,
        materials=materials,
        suppliers=suppliers,
        weights=ObjectiveWeights(makespan_per_hour=0.0),
    )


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
            "predecessor_ids",
            "material_id",
            "material_qty",
            "bom_items",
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
                ",".join(j.predecessor_ids),
                j.material_id or "",
                j.material_qty,
                ", ".join(f"{it.material_id}:{it.qty:g}" for it in j.bom_items),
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
            "blackout_windows",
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
                ", ".join(f"{bw.start_min:g}-{bw.end_min:g}" for bw in m.blackout_windows),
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
        ws_mat,
        [
            "id",
            "name",
            "initial_stock",
            "replenishment_min",
            "replenishment_qty",
            "shelf_life_min",
            "spoilage_cost_per_unit",
            "max_storage_capacity",
            "holding_cost_per_unit_hr",
        ],
    )
    for mat in dataset.materials:
        ws_mat.append(
            [
                mat.id,
                mat.name,
                mat.initial_stock,
                mat.replenishment_min if mat.replenishment_min is not None else "",
                mat.replenishment_qty,
                mat.shelf_life_min if mat.shelf_life_min is not None else "",
                mat.spoilage_cost_per_unit,
                mat.max_storage_capacity if mat.max_storage_capacity is not None else "",
                mat.holding_cost_per_unit_hr,
            ]
        )
    _autofit_columns(ws_mat)

    ws_sup = wb.create_sheet("Suppliers")
    _style_sheet_header(
        ws_sup,
        [
            "id",
            "name",
            "material_id",
            "unit_price",
            "min_order_qty",
            "max_order_qty",
            "lead_time_min",
            "fixed_delivery_cost",
        ],
    )
    for sup in dataset.suppliers:
        ws_sup.append(
            [
                sup.id,
                sup.name,
                sup.material_id,
                sup.unit_price,
                sup.min_order_qty,
                sup.max_order_qty,
                sup.lead_time_min,
                sup.fixed_delivery_cost,
            ]
        )
    _autofit_columns(ws_sup)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_schedule_report_xlsx(result: OptimizationResult) -> bytes:
    """Generate a multi-sheet executive Excel schedule & KPI report in Russian."""
    wb = Workbook()
    anchor = (
        datetime.fromisoformat(result.schedule_start_iso).replace(tzinfo=None)
        if result.schedule_start_iso
        else None
    )

    def _fmt_dt(offset_min: float) -> str:
        if anchor is None:
            return ""
        return (anchor + timedelta(minutes=offset_min)).strftime("%d.%m.%Y %H:%M")

    # Лист 1: Сводка KPI
    ws_kpi = wb.active
    ws_kpi.title = "KPI_Сводка"
    _style_sheet_header(ws_kpi, ["Показатель", "Значение", "Примечание"], fill_hex="0D9488")
    k = result.kpis
    rows = [
        ("Сценарий / Датасет", result.dataset_name, f"ID запуска: {result.run_id}"),
        ("Календарный старт", result.schedule_start_iso or "Относительные минуты", ""),
        (
            "Алгоритм расчёта",
            result.method.value.upper(),
            f"Ядер CPU: {result.workers_used}, Итераций: {result.iterations}",
        ),
        ("Время расчёта (сек)", result.runtime_sec, f"Seed: {result.seed}"),
        (
            "Суммарные издержки",
            k.total_cost,
            f"Экономия vs EDD: {result.improvement_vs_edd_pct:+.2f}%",
        ),
        (
            "Штраф за опоздания",
            k.tardiness_cost,
            f"Опоздание суммарно: {k.total_tardiness_min} мин",
        ),
        (
            "Затраты на переналадки/мойки",
            k.setup_cost,
            f"Время переналадок: {k.total_setup_min} мин",
        ),
        ("Операционная работа линий", k.run_cost, f"Чистое время работы: {k.total_proc_min} мин"),
        ("Сверхурочные", k.overtime_cost, ""),
        ("Горизонт плана / Makespan (мин)", k.makespan_min, f"{k.makespan_min / 60.0:.2f} ч"),
        ("Выполнение в срок / OTIF (%)", k.on_time_pct, f"Опоздавших заказов: {k.late_jobs_count}"),
        ("Средняя загрузка линий (%)", k.utilization_pct, ""),
        ("Дефицит сырья (ед.)", k.material_shortage_units, "0 = 100% обеспеченность сырьём"),
        (
            "Просрочка / Списание (ед.)",
            k.material_spoilage_units,
            f"Потери от списания: {k.spoilage_cost}",
        ),
        (
            "Хранение на складе",
            k.holding_cost,
            f"Переполнение склада (ед.): {k.storage_overflow_units}",
        ),
        ("План закупок (MILP)", k.procurement_cost, f"Поставок: {len(result.procurement_plan)}"),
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
    headers = [
        "Линия",
        "№ в очереди",
        "Код заказа",
        "Продукт / SKU",
        "Семейство",
        "Объём",
        "Предшественники",
        "Предыдущее семейство",
        "Старт переналадки (мин)",
        "Переналадка (мин)",
        "Стоимость переналадки",
        "Старт (мин)",
        "Окончание (мин)",
    ]
    if anchor is not None:
        headers.extend(["Дата старта", "Дата окончания"])
    headers.extend(
        [
            "Длительность (мин)",
            "Дедлайн (мин)",
            "Опоздание (мин)",
            "Штраф опоздания",
            "Риск нейросети",
        ]
    )
    _style_sheet_header(ws_sched, headers)

    for op in sorted(result.operations, key=lambda o: (o.machine_id, o.position)):
        row_vals: list[Any] = [
            op.machine_id,
            op.position + 1,
            op.job_id,
            op.sku,
            op.family,
            op.quantity,
            ",".join(op.predecessor_ids),
            op.prev_family,
            op.setup_start_min,
            op.setup_min,
            op.setup_cost,
            op.start_min,
            op.end_min,
        ]
        if anchor is not None:
            row_vals.extend([_fmt_dt(op.start_min), _fmt_dt(op.end_min)])
        row_vals.extend(
            [op.duration_min, op.due_min, op.tardiness_min, op.tardiness_cost, op.neural_risk]
        )
        ws_sched.append(row_vals)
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
            "Работа",
            "Переналадки",
            "Сверхурочные",
            "Опоздания",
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
            "Итого издержки",
            "Опоздания",
            "Переналадки",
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

    if result.procurement_plan:
        ws_proc = wb.create_sheet("План_Закупок")
        _style_sheet_header(
            ws_proc,
            [
                "Поставщик (ID)",
                "Название поставщика",
                "Сырьё",
                "Доставка (мин)",
                "Объём закупки",
                "Цена за ед.",
                "Доставка (фикс.)",
                "Итого стоимость",
            ],
        )
        for po in result.procurement_plan:
            ws_proc.append(
                [
                    po.supplier_id,
                    po.supplier_name,
                    po.material_id,
                    po.delivery_min,
                    po.quantity,
                    po.unit_price,
                    po.fixed_cost,
                    po.total_cost,
                ]
            )
        _autofit_columns(ws_proc)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _unused_utc_ref() -> datetime:
    return datetime.now(UTC)
