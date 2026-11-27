"""Multi-sheet Excel (.xlsx) import/export for Universal Business Models."""

from __future__ import annotations

import io
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from app.domain.errors import DatasetValidationError
from app.universal.hypercube import HypercubeModel, HypercubeSolveResponse
from app.universal.models import (
    BusinessConstraint,
    DecisionVariable,
    UniversalModel,
    UniversalSolveResult,
)


def _norm(val: Any) -> str:
    return str(val or "").strip().lower().replace("ё", "е")


def export_universal_model_xlsx(
    model: UniversalModel,
    result: UniversalSolveResult | None = None,
) -> bytes:
    """Export any UniversalModel (and optional solve results) to formatted multi-sheet .xlsx."""
    wb = openpyxl.Workbook()
    hdr_fill = PatternFill("solid", fgColor="1E293B")
    hdr_font = Font(color="FFFFFF", bold=True, size=10)
    ok_fill = PatternFill("solid", fgColor="ECFDF5")

    # Sheet 1: Model Meta
    ws_meta = wb.active
    ws_meta.title = "Модель"
    meta_rows = [
        ("Поле", "Значение"),
        ("ID", model.id or ""),
        ("Название", model.name),
        ("Отрасль", model.domain_category),
        ("Версия", model.version_tag),
        ("Цель (sense)", model.sense),
        ("Описание", model.description),
    ]
    for r_i, (k, v) in enumerate(meta_rows, start=1):
        c1 = ws_meta.cell(r_i, 1, k)
        c2 = ws_meta.cell(r_i, 2, v)
        if r_i == 1:
            c1.fill = hdr_fill
            c2.fill = hdr_fill
            c1.font = hdr_font
            c2.font = hdr_font
    ws_meta.column_dimensions["A"].width = 24
    ws_meta.column_dimensions["B"].width = 72

    # Sheet 2: Decision Variables
    ws_vars = wb.create_sheet("Переменные")
    var_headers = [
        "ID",
        "Название",
        "Тип (continuous/integer/binary)",
        "Ед.изм.",
        "Мин (LB)",
        "Макс (UB)",
        "Коэфф. цели (C)",
        "Квадр. эффект (Q)",
    ]
    for col_i, h in enumerate(var_headers, start=1):
        cell = ws_vars.cell(1, col_i, h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center")

    for r_i, v in enumerate(model.variables, start=2):
        row_vals = [
            v.id,
            v.name,
            v.var_type,
            v.unit,
            v.lower_bound,
            v.upper_bound,
            v.obj_coeff,
            v.quad_coeff,
        ]
        for col_i, val in enumerate(row_vals, start=1):
            ws_vars.cell(r_i, col_i, val)
    ws_vars.column_dimensions["A"].width = 16
    ws_vars.column_dimensions["B"].width = 42
    ws_vars.column_dimensions["C"].width = 28

    # Sheet 3: Constraints Matrix
    ws_cons = wb.create_sheet("Ограничения")
    var_ids = [v.id for v in model.variables]
    con_headers = ["ID", "Название", "Оператор (<=, >=, ==)", "Лимит (RHS)", "Ед.изм.", *var_ids]
    for col_i, h in enumerate(con_headers, start=1):
        cell = ws_cons.cell(1, col_i, h)
        cell.fill = hdr_fill
        cell.font = hdr_font

    for r_i, con in enumerate(model.constraints, start=2):
        ws_cons.cell(r_i, 1, con.id)
        ws_cons.cell(r_i, 2, con.name)
        ws_cons.cell(r_i, 3, con.operator)
        ws_cons.cell(r_i, 4, con.rhs)
        ws_cons.cell(r_i, 5, con.unit)
        for idx, vid in enumerate(var_ids, start=6):
            ws_cons.cell(r_i, idx, float(con.coefficients.get(vid, 0.0)))
    ws_cons.column_dimensions["A"].width = 16
    ws_cons.column_dimensions["B"].width = 46

    # Sheet 4: Optimization Results
    if result is not None:
        ws_res = wb.create_sheet("Результаты_и_ShadowPrices")
        ws_res.cell(1, 1, f"Статус: {result.status}").font = Font(bold=True)
        ws_res.cell(1, 2, f"Движок: {result.solver_engine}")
        ws_res.cell(1, 3, f"Целевая функция: {result.objective_value}")

        res_hdr = ["ID переменной", "Название", "Оптимум", "Ед.", "Вклад в цель", "Статус границы"]
        for c_i, h in enumerate(res_hdr, start=1):
            c = ws_res.cell(3, c_i, h)
            c.fill = hdr_fill
            c.font = hdr_font

        row_ptr = 4
        for vr in result.variables:
            vals = [vr.id, vr.name, vr.value, vr.unit, vr.contribution, vr.bound_status]
            for c_i, val in enumerate(vals, start=1):
                cell = ws_res.cell(row_ptr, c_i, val)
                cell.fill = ok_fill
            row_ptr += 1

        row_ptr += 1
        con_res_hdr = [
            "ID ограничения",
            "Название",
            "Факт (LHS)",
            "Лимит (RHS)",
            "Запас",
            "Загрузка %",
            "Shadow Price",
        ]
        for c_i, h in enumerate(con_res_hdr, start=1):
            c = ws_res.cell(row_ptr, c_i, h)
            c.fill = hdr_fill
            c.font = hdr_font
        row_ptr += 1
        for cr in result.constraints:
            vals = [
                cr.id,
                cr.name,
                cr.lhs,
                f"{cr.operator} {cr.rhs}",
                cr.slack,
                cr.utilization_pct,
                cr.shadow_price if cr.shadow_price is not None else "—",
            ]
            for c_i, val in enumerate(vals, start=1):
                ws_res.cell(row_ptr, c_i, val)
            row_ptr += 1
        ws_res.column_dimensions["A"].width = 18
        ws_res.column_dimensions["B"].width = 44

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_universal_model_xlsx(raw_bytes: bytes) -> UniversalModel:
    """Parse an uploaded .xlsx workbook into a validated UniversalModel."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    except Exception as exc:
        raise DatasetValidationError(f"Не удалось прочитать файл Excel: {exc}") from exc

    sheets_by_norm = {_norm(name): wb[name] for name in wb.sheetnames}

    # Meta parsing
    name = "Импортированная модель (Excel)"
    domain_category = "general"
    version_tag = "План"
    sense = "maximize"
    description = ""
    if "модель" in sheets_by_norm or "model" in sheets_by_norm:
        ws_m = sheets_by_norm.get("модель") or sheets_by_norm["model"]
        for row in ws_m.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            k = _norm(row[0])
            v = str(row[1] or "").strip() if len(row) > 1 else ""
            if "назв" in k or "name" in k:
                name = v or name
            elif "отрасл" in k or "domain" in k:
                if v in {
                    "fpa",
                    "rail_fleet",
                    "hr_wfm",
                    "sales_sop",
                    "banking",
                    "logistics",
                    "production",
                    "general",
                }:
                    domain_category = v
            elif "верс" in k or "version" in k:
                version_tag = v or version_tag
            elif "цель" in k or "sense" in k:
                sense = "minimize" if "min" in v.lower() or "мин" in v.lower() else "maximize"
            elif "опис" in k or "desc" in k:
                description = v

    ws_v = sheets_by_norm.get("переменные") or sheets_by_norm.get("variables")
    if ws_v is None:
        raise DatasetValidationError("В Excel не найден лист «Переменные» (или «Variables»)")

    variables: list[DecisionVariable] = []
    for row in ws_v.iter_rows(min_row=2, values_only=True):
        if not row or not row[0]:
            continue
        vid = str(row[0]).strip()
        vname = str(row[1] or vid).strip()
        vtype_raw = _norm(row[2] if len(row) > 2 else "continuous")
        vtype: Any = (
            "integer"
            if "int" in vtype_raw or "цел" in vtype_raw
            else (
                "binary"
                if "bin" in vtype_raw or "0/1" in vtype_raw or "да/нет" in vtype_raw
                else "continuous"
            )
        )
        unit = str(row[3] or "ед.").strip() if len(row) > 3 else "ед."
        lb = float(row[4]) if len(row) > 4 and row[4] is not None else 0.0
        ub = float(row[5]) if len(row) > 5 and row[5] is not None else 1e6
        obj = float(row[6]) if len(row) > 6 and row[6] is not None else 0.0
        quad = float(row[7]) if len(row) > 7 and row[7] is not None else 0.0
        variables.append(
            DecisionVariable(
                id=vid,
                name=vname,
                var_type=vtype,
                unit=unit,
                lower_bound=lb,
                upper_bound=ub,
                obj_coeff=obj,
                quad_coeff=quad,
            )
        )

    if not variables:
        raise DatasetValidationError("Лист «Переменные» не содержит ни одной строки")

    constraints: list[BusinessConstraint] = []
    ws_c = sheets_by_norm.get("ограничения") or sheets_by_norm.get("constraints")
    if ws_c is not None:
        hdr = [
            str(c or "").strip()
            for c in next(ws_c.iter_rows(min_row=1, max_row=1, values_only=True))
        ]
        var_cols: list[tuple[int, str]] = []
        valid_ids = {v.id for v in variables}
        for idx, col_h in enumerate(hdr):
            if idx >= 5 and col_h in valid_ids:
                var_cols.append((idx, col_h))

        for row in ws_c.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            cid = str(row[0]).strip()
            cname = str(row[1] or cid).strip()
            op_raw = str(row[2] or "<=").strip()
            op: Any = (
                ">=" if ">=" in op_raw else ("==" if "==" in op_raw or op_raw == "=" else "<=")
            )
            rhs = float(row[3]) if len(row) > 3 and row[3] is not None else 0.0
            cunit = str(row[4] or "").strip() if len(row) > 4 else ""
            coefs: dict[str, float] = {}
            for col_i, vid in var_cols:
                if col_i < len(row) and row[col_i] is not None:
                    val = float(row[col_i])
                    if abs(val) > 1e-12:
                        coefs[vid] = val
            constraints.append(
                BusinessConstraint(
                    id=cid,
                    name=cname,
                    operator=op,
                    rhs=rhs,
                    unit=cunit,
                    coefficients=coefs,
                )
            )

    return UniversalModel(
        domain_category=domain_category,  # type: ignore[arg-type]
        version_tag=version_tag,
        name=name,
        description=description,
        sense=sense,  # type: ignore[arg-type]
        variables=variables,
        constraints=constraints,
    )


def export_hypercube_xlsx(
    cube: HypercubeModel,
    result: HypercubeSolveResponse,
) -> bytes:
    """Export an N-D Hypercube (Summary, Period Rollups, Hierarchy Rollups & Slice Grid) to .xlsx."""
    wb = openpyxl.Workbook()
    hdr_fill = PatternFill("solid", fgColor="1E293B")
    hdr_font = Font(color="FFFFFF", bold=True, size=10)

    def _style_hdr(ws: Any, row_idx: int = 1) -> None:
        for cell in ws[row_idx]:
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

    # Sheet 1: Summary & Binding Constraints
    ws1 = wb.active
    ws1.title = "Сводка и KPI"
    ws1.append(["Параметр", "Значение"])
    _style_hdr(ws1)
    for k, v in [
        ("Гиперкуб", cube.name),
        ("Статус", result.status),
        ("Движок", result.solver_engine),
        ("Цель (Objective)", result.objective_value),
        ("Размерность", f"{len(result.slices)} срезов × {len(result.periods)} периодов"),
        ("Матрица (Перем × Огр)", f"{result.total_variables} × {result.total_constraints}"),
        ("Связи между кубами", "; ".join(result.applied_cube_links) or "Нет"),
    ]:
        ws1.append([k, v])
    ws1.append([])
    ws1.append(["Узкие ограничения", "Использование", "Лимит (RHS)", "Теневая цена (Shadow Price)"])
    _style_hdr(ws1, ws1.max_row)
    for b in result.binding_bottlenecks:
        ws1.append([b.name, round(b.lhs, 4), round(b.rhs, 4), b.shadow_price])
    ws1.column_dimensions["A"].width = 44
    ws1.column_dimensions["B"].width = 22
    ws1.column_dimensions["C"].width = 18
    ws1.column_dimensions["D"].width = 24

    # Sheet 2: Period Totals
    ws2 = wb.create_sheet("Итоги по периодам")
    m_ids = [m.id for m in cube.measures]
    ws2.append(["Показатель", "Код", "Тип", *result.periods])
    _style_hdr(ws2)
    for m in cube.measures:
        ws2.append(
            [
                m.name,
                m.id,
                m.kind,
                *[pt.get(m.id, 0.0) for pt in result.period_totals],
            ]
        )
    ws2.column_dimensions["A"].width = 34

    # Sheet 3: Hierarchical Group Rollups
    ws3 = wb.create_sheet("Иерархии")
    ws3.append(["Измерение", "Родительская группа", *m_ids])
    _style_hdr(ws3)
    for hr in result.hierarchy_rollups:
        ws3.append(
            [
                hr.get("dimension", ""),
                hr.get("parent_group", ""),
                *[hr.get(mid, 0.0) for mid in m_ids],
            ]
        )
    ws3.column_dimensions["A"].width = 24
    ws3.column_dimensions["B"].width = 28

    # Sheet 4: Full N-D Slice × Period Matrix
    ws4 = wb.create_sheet("Срезы N-D")
    ws4.append(["Срез (Dimensions)", "Период", *m_ids])
    _style_hdr(ws4)
    for cell in result.cells:
        ws4.append(
            [
                cell.slice_key,
                cell.period,
                *[cell.values.get(mid, 0.0) for mid in m_ids],
            ]
        )
    ws4.column_dimensions["A"].width = 32

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
