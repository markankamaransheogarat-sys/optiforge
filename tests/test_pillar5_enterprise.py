"""Tests for Pillar 5: Tornado Sensitivity, Executive Board Pack, DQ Firewall & Live WS Hub."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "p5.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    app = create_app(cfg)
    return TestClient(app)


def test_tornado_sensitivity_ranking_and_constraints(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        model_payload = {
            "name": "План микса продукции",
            "domain_category": "production",
            "sense": "maximize",
            "variables": [
                {
                    "id": "xA",
                    "name": "Продукт А",
                    "var_type": "continuous",
                    "unit": "т",
                    "lower_bound": 0.0,
                    "upper_bound": 100.0,
                    "obj_coeff": 120.0,
                },
                {
                    "id": "xB",
                    "name": "Продукт Б",
                    "var_type": "continuous",
                    "unit": "т",
                    "lower_bound": 0.0,
                    "upper_bound": 100.0,
                    "obj_coeff": 80.0,
                },
            ],
            "constraints": [
                {
                    "id": "c_cap",
                    "name": "Мощность линии",
                    "operator": "<=",
                    "rhs": 50.0,
                    "unit": "ч",
                    "coefficients": {"xA": 2.0, "xB": 1.0},
                },
                {
                    "id": "c_raw",
                    "name": "Лимит сырья",
                    "operator": "<=",
                    "rhs": 30.0,
                    "unit": "т",
                    "coefficients": {"xA": 1.0, "xB": 1.0},
                },
            ],
        }
        resp = client.post(
            "/api/universal/sensitivity",
            json={"model": model_payload, "pct_swing": 20.0, "top_n": 6},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["base_status"] == "OPTIMAL"
        assert data["base_objective"] > 0
        assert len(data["drivers"]) >= 2
        # Verify strictly descending sort by spread
        spreads = [d["spread"] for d in data["drivers"]]
        assert spreads == sorted(spreads, reverse=True)
        assert spreads[0] > 0


def test_executive_board_pack_html_and_markdown(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # Save a model with an XSS attempt in the name to verify escaping
        save_resp = client.post(
            "/api/universal/models?solve_now=true",
            json={
                "name": "БДР <script>alert(1)</script>",
                "domain_category": "fpa",
                "sense": "maximize",
                "variables": [
                    {
                        "id": "cash",
                        "name": "Резерв",
                        "var_type": "continuous",
                        "lower_bound": 0,
                        "upper_bound": 50,
                        "obj_coeff": 10.0,
                    }
                ],
                "constraints": [
                    {
                        "id": "cap",
                        "name": "Лимит кэша",
                        "operator": "<=",
                        "rhs": 40.0,
                        "coefficients": {"cash": 1.0},
                    }
                ],
            },
        )
        assert save_resp.status_code == 200

        html_resp = client.get("/api/executive/board-pack?format=html")
        assert html_resp.status_code == 200
        assert "OPTIFORGE ENTERPRISE — EXECUTIVE BOARD PACK" in html_resp.text
        assert "<script>alert(1)</script>" not in html_resp.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_resp.text

        md_resp = client.get("/api/executive/board-pack?format=md")
        assert md_resp.status_code == 200
        assert "# Board Pack — OptiForge Enterprise" in md_resp.text
        assert "Светофоры доменов" in md_resp.text


def test_data_quality_firewall_audit_and_autofix(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        bad_dataset = {
            "name": "Проблемный ERP импорт",
            "machines": [
                {"id": "M1", "name": "Линия 1", "speed_factor": 1.0},
            ],
            "jobs": [
                {
                    "id": "J1",
                    "sku": "SKU-1",
                    "family": "F1",
                    "quantity": 10,
                    "base_duration_min": 120,
                    "release_min": 200,
                    "due_min": 100,  # due <= release (CRITICAL, fixable)
                    "allowed_machines": ["M1", "M_GHOST"],  # unknown machine (CRITICAL, fixable)
                    "predecessor_ids": ["J_MISSING"],  # orphan pred (WARNING, fixable)
                    "material_id": "MAT_ABSENT",  # missing material spec (CRITICAL, fixable)
                    "material_qty": 20,
                }
            ],
        }
        # Save directly to repo (bypassing compile_problem if needed or via create_or_update? Let's check)
        client.app.state.repo.save_dataset_raw = None  # ensure clean
        from app.domain.models import ProblemDataset

        saved = client.app.state.repo.save_dataset(ProblemDataset(**bad_dataset))
        ds_id = saved.id

        audit_resp = client.get(f"/api/datasets/{ds_id}/dq-audit")
        assert audit_resp.status_code == 200
        rep = audit_resp.json()
        assert rep["status"] == "FAIL"
        assert rep["score_pct"] < 50.0
        assert rep["critical_count"] >= 3
        assert rep["fixable_count"] >= 4
        codes = {i["code"] for i in rep["issues"]}
        assert {
            "DUE_BEFORE_RELEASE",
            "UNKNOWN_ALLOWED_MACHINE",
            "ORPHAN_PREDECESSOR",
            "MISSING_MATERIAL_SPEC",
        } <= codes

        fix_resp = client.post(f"/api/datasets/{ds_id}/dq-autofix")
        assert fix_resp.status_code == 200
        fixed = fix_resp.json()
        assert len(fixed["fixes_applied"]) >= 4
        assert fixed["report"]["status"] == "PASS"
        assert fixed["report"]["score_pct"] == 100.0


def test_realtime_workspace_websocket_broadcast(tmp_path: Path) -> None:
    with (
        _make_client(tmp_path) as client,
        client.websocket_connect("/ws/workspace?workspace_id=default") as ws,
    ):
        hello = ws.receive_json()
        assert hello["type"] == "presence"
        assert hello["presence_count"] >= 1

        # Trigger comment broadcast via HTTP
        c_resp = client.post(
            "/api/comments",
            json={
                "entity_type": "hypercube",
                "entity_id": "cube_demo",
                "cell_key": "М1|Юг",
                "body": "@ops Check reserve level",
            },
        )
        assert c_resp.status_code == 200

        event = ws.receive_json()
        assert event["type"] == "comment_added"
        assert event["cell_key"] == "М1|Юг"
        assert "@ops Check reserve level" in event["body"]
