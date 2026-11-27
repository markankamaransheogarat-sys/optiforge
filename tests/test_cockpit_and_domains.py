"""Tests for 6 multi-domain models, Executive Cockpit, SQLite persistence, Excel I/O & Copilot."""

from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.universal.copilot import build_model_from_prompt
from app.universal.excel_io import export_universal_model_xlsx, import_universal_model_xlsx
from app.universal.models import CopilotBuildRequest
from app.universal.solver import solve_universal_model
from app.universal.templates import list_universal_templates


def test_all_six_industry_templates_solve_to_optimal() -> None:
    """Every industry constructor (FP&A, Rail Fleet, HR, Sales S&OP, Banking, Logistics) solves cleanly."""
    templates = list_universal_templates()
    domains = {t.domain_category for t in templates}
    assert {"fpa", "rail_fleet", "hr_wfm", "sales_sop", "banking", "logistics"}.issubset(domains)

    for tpl in templates:
        res = solve_universal_model(tpl)
        assert res.status == "OPTIMAL", f"{tpl.id} failed with status={res.status}"
        assert len(res.variables) == len(tpl.variables)
        assert len(res.constraints) == len(tpl.constraints)
        assert len(res.bottleneck_insights) >= 1


def test_universal_excel_roundtrip_preserves_variables_and_constraints() -> None:
    """Exported .xlsx model re-imports with identical math formulation and solution."""
    rail = next(t for t in list_universal_templates() if t.domain_category == "rail_fleet")
    res = solve_universal_model(rail)
    raw = export_universal_model_xlsx(rail, result=res)

    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    assert "Результаты_и_ShadowPrices" in wb.sheetnames

    imported = import_universal_model_xlsx(raw)
    assert imported.domain_category == "rail_fleet"
    assert len(imported.variables) == len(rail.variables)
    assert len(imported.constraints) == len(rail.constraints)

    re_solved = solve_universal_model(imported)
    assert re_solved.status == "OPTIMAL"
    assert re_solved.objective_value == pytest.approx(res.objective_value, rel=1e-4)


def test_autonomous_copilot_prompt_builder() -> None:
    """Autonomous prompt parser builds runnable domain models from Russian descriptions."""
    model, mode = build_model_from_prompt(
        CopilotBuildRequest(
            prompt="Оптимизировать парк 150 грузовых вагонов на маршрутах с лимитом депо 140",
        )
    )
    assert mode == "autonomous_hybrid"
    assert model.domain_category == "rail_fleet"
    res = solve_universal_model(model)
    assert res.status == "OPTIMAL"


def test_executive_cockpit_persistence_scenarios_and_copilot_api() -> None:
    """End-to-end API flow: save model, solve scenarios, query cockpit, run Excel & Copilot."""
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    old_db = os.environ.get("OPTIFORGE_DB_PATH")
    os.environ["OPTIFORGE_DB_PATH"] = db_path
    try:
        test_app = create_app(Settings(db_path=Path(db_path)))

        with TestClient(test_app) as client:
            fpa = next(t for t in list_universal_templates() if t.domain_category == "fpa")
            r_save = client.post("/api/universal/models?solve_now=true", json=fpa.model_dump())
            assert r_save.status_code == 200
            saved_payload = r_save.json()
            model_id = saved_payload["model"]["id"]
            assert model_id
            assert saved_payload["result"]["status"] == "OPTIMAL"

            # Solve a Stress scenario on the same saved model
            r_scn = client.post(f"/api/universal/models/{model_id}/solve?version_tag=Стресс")
            assert r_scn.status_code == 200
            assert r_scn.json()["version_tag"] == "Стресс"

            r_list_scn = client.get(f"/api/universal/models/{model_id}/scenarios")
            assert r_list_scn.status_code == 200
            assert len(r_list_scn.json()) == 2

            # Executive cockpit aggregates saved FP&A model + other domains
            r_cockpit = client.get("/api/executive/cockpit")
            assert r_cockpit.status_code == 200
            cockpit = r_cockpit.json()
            assert cockpit["active_models_count"] == 1
            fpa_sig = next(s for s in cockpit["signals"] if s["domain"] == "fpa")
            assert fpa_sig["status"] == "OK"
            assert fpa_sig["model_id"] == model_id

            # Hybrid Copilot executive memo
            r_memo = client.post("/api/copilot/analyze", json={"model_id": model_id})
            assert r_memo.status_code == 200
            memo = r_memo.json()
            assert memo["mode"] == "autonomous_hybrid"
            assert len(memo["key_findings"]) >= 1
            assert len(memo["action_plan"]) >= 1

            # Copilot build-model from natural Russian text
            r_build = client.post(
                "/api/copilot/build-model",
                json={"prompt": "Составить график смен персонала ФОТ при лимите 60 смен"},
            )
            assert r_build.status_code == 200
            built = r_build.json()
            assert built["model"]["domain_category"] == "hr_wfm"
            assert built["preview_result"]["status"] == "OPTIMAL"

            # Excel export + import endpoints
            r_exp = client.post("/api/universal/export-xlsx", json=fpa.model_dump())
            assert r_exp.status_code == 200
            r_imp = client.post(
                "/api/universal/import-xlsx",
                files={
                    "file": (
                        "fpa.xlsx",
                        r_exp.content,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
            assert r_imp.status_code == 200
            assert r_imp.json()["domain_category"] == "fpa"
    finally:
        if old_db is None:
            os.environ.pop("OPTIFORGE_DB_PATH", None)
        else:
            os.environ["OPTIFORGE_DB_PATH"] = old_db
        if os.path.exists(db_path):
            os.unlink(db_path)
