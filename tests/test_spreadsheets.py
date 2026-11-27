"""Tests for multi-sheet XLSX & CSV spreadsheet import/export."""

from __future__ import annotations

import pytest

from app.api.jobs import execute_optimization_sync
from app.domain.errors import SchemaImportError
from app.domain.models import OptimizationRequest, SolverMethod
from app.engine.neural import NeuroSchedulePolicy
from app.io.presets import get_preset_dataset
from app.io.spreadsheets import (
    export_dataset_template_xlsx,
    export_schedule_report_xlsx,
    parse_spreadsheet_upload,
)


def test_xlsx_template_roundtrip_and_executive_report() -> None:
    ds = get_preset_dataset("preset-dairy-plant")
    xlsx_bytes = export_dataset_template_xlsx(ds)
    parsed = parse_spreadsheet_upload("dairy.xlsx", xlsx_bytes, dataset_name="Dairy Imported")

    assert parsed.name == "Dairy Imported"
    assert len(parsed.jobs) == len(ds.jobs)
    assert len(parsed.machines) == len(ds.machines)
    assert len(parsed.setup_rules) == len(ds.setup_rules)
    assert len(parsed.materials) == len(ds.materials)

    # Run optimization and export executive report
    req = OptimizationRequest(
        dataset_id=ds.id or "dairy", method=SolverMethod.ALNS, time_limit_sec=0.4, workers=1
    )
    res = execute_optimization_sync(parsed, req, NeuroSchedulePolicy())
    report_bytes = export_schedule_report_xlsx(res)
    assert report_bytes[:2] == b"PK"  # valid ZIP/XLSX container
    assert len(report_bytes) > 4000


def test_russian_csv_aliases_and_bad_input_rejection() -> None:
    csv_text = (
        "код;товар;семейство;длительность;дедлайн;приоритет;линии\n"
        "Z-1;Йогурт Клубника;BERRY;45;180;300;LINE-1,LINE-2\n"
        "Z-2;Кефир 2.5%;WHITE;35;120;200;LINE-1\n"
    ).encode()
    ds = parse_spreadsheet_upload("orders.csv", csv_text)
    assert len(ds.jobs) == 2
    assert ds.jobs[0].id == "Z-1"
    assert ds.jobs[0].allowed_machines == ["LINE-1", "LINE-2"]
    assert len(ds.machines) == 2

    with pytest.raises(SchemaImportError):
        parse_spreadsheet_upload("bad.txt", b"hello")
