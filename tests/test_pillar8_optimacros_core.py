"""Tests for Optimacros Core Constructor Blocks 1-5:
1. Multi-dimensional time/conditional/bracket formulas (PREVIOUS/OFFSET/CUMULATE/SELECT/IF/PROP)
2. Dimension Properties, Subsets & Context Filtering
3. Blueprint summary_method (SUM/AVG/MIN/MAX/NONE) & Dynamic Cell Access (DCA)
4. Multi-level Time Scale Rollup (Months -> Quarters -> Year)
5. UX Dashboard Builder & Process/Action Chains
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "p8.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    return TestClient(create_app(cfg))


def test_optimacros_formulas_subsets_blueprint_time_rollups_and_dca(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        cube = {
            "name": "Optimacros Core Test Cube",
            "sense": "maximize",
            "periods": ["M1", "M2", "M3", "M4"],
            "dimensions": [
                {
                    "id": "SKU",
                    "name": "Продукт",
                    "members": ["A", "B", "C"],
                    "subsets": {"Active": ["A", "B"]},
                    "properties": {
                        "A": {"bonus": 15.0},
                        "B": {"bonus": 5.0},
                    },
                }
            ],
            "active_subsets": {"SKU": "Active"},
            "measures": [
                {
                    "id": "SALES",
                    "name": "Продажи",
                    "kind": "decision",
                    "lower_bound": 0.0,
                    "upper_bound": 50.0,
                    "obj_coeff": 10.0,
                    "summary_method": "sum",
                    "read_only_periods": ["M1"],
                },
                {
                    "id": "PRICE",
                    "name": "Цена",
                    "kind": "parameter",
                    "default_value": 20.0,
                    "summary_method": "average",
                },
                {
                    "id": "PREV_SALES",
                    "name": "Пред. продажи",
                    "kind": "formula",
                    "formula_expr": "SALES[PREVIOUS: 1]",
                    "summary_method": "sum",
                },
                {
                    "id": "CUM_SALES",
                    "name": "Накопл. итог",
                    "kind": "formula",
                    "formula_expr": "CUMULATE('SALES')",
                    "summary_method": "max",
                },
                {
                    "id": "TIER_BONUS",
                    "name": "Бонус по свойству + Условие",
                    "kind": "formula",
                    "formula_expr": "IF SALES > 10 THEN PROP('bonus') + SALES[SELECT: M1] ELSE 0",
                    "summary_method": "sum",
                },
            ],
            "constraints": [
                {
                    "id": "c_cap",
                    "name": "Лимит на период",
                    "scope": "per_slice_period",
                    "operator": "<=",
                    "rhs": 40.0,
                    "coefficients": {"SALES": 1.0},
                }
            ],
        }
        r = client.post("/api/hypercubes/solve", json=cube)
        assert r.status_code == 200, r.text
        res = r.json()

        # Block 2: Active Subset filtered out "C", leaving only ["A", "B"]
        assert res["slices"] == ["A", "B"]
        assert len(res["cells"]) == 8  # 2 slices x 4 periods

        # Block 1: Formulas PREVIOUS, CUMULATE, SELECT, IF, PROP
        a_m2 = next(c for c in res["cells"] if c["slice_key"] == "A" and c["period"] == "M2")
        assert a_m2["values"]["SALES"] == 40.0
        assert a_m2["values"]["PREV_SALES"] == 40.0
        assert a_m2["values"]["CUM_SALES"] == 80.0
        assert a_m2["values"]["TIER_BONUS"] == 55.0  # 15 (bonus) + 40 (M1)

        # Block 3 & 4: Blueprint summary_method=average on PRICE + Multi-level Time Scale Rollups (Q1, Q2, FY)
        q_labels = [t["label"] for t in res["time_rollups"]]
        assert "Q1" in q_labels and "Q2" in q_labels
        assert any(t["level"] == "Year" for t in res["time_rollups"])
        q1_row = next(t for t in res["time_rollups"] if t["label"] == "Q1")
        assert q1_row["PRICE"] == 20.0  # average, not sum=120!

        # Block 3: DCA matrix marks M1 as READ and M2 as WRITE; explicit write override to M1 must be blocked (422)
        assert res["dca_matrix"]["SALES|A|M1"] == "READ"
        assert res["dca_matrix"]["SALES|A|M2"] == "WRITE"

        bad_cube = {**cube, "cell_overrides": {"VAL|SALES|A|M1": 12.0}}
        bad_resp = client.post("/api/hypercubes/solve", json=bad_cube)
        assert bad_resp.status_code == 422


def test_ux_dashboard_builder_and_process_chains(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # Persist a hypercube first so the solve_hypercube process step has a target
        preset = client.get("/api/hypercubes/presets").json()[0]
        save_c = client.post("/api/hypercubes", json=preset)
        assert save_c.status_code == 200
        cube_id = save_c.json()["hypercube"]["id"]

        # Create custom UX Dashboard
        d_resp = client.post(
            "/api/ux/dashboards",
            json={
                "name": "Дашборд коммерческого директора",
                "widgets": [
                    {"id": "w1", "title": "KPI куба", "kind": "kpi_card", "hypercube_id": cube_id},
                    {"id": "w2", "title": "Таблица куба", "kind": "hypercube_table"},
                ],
            },
        )
        assert d_resp.status_code == 200, d_resp.text
        dashes = client.get("/api/ux/dashboards").json()
        assert any(d["name"] == "Дашборд коммерческого директора" for d in dashes)

        # Create and execute multi-step Process Chain
        p_resp = client.post(
            "/api/ux/processes",
            json={
                "name": "Закрытие недели",
                "steps": [
                    {"step_type": "run_ibp_cascade", "label": "IBP Каскад"},
                    {
                        "step_type": "solve_hypercube",
                        "target_id": cube_id,
                        "label": "Пересчёт куба",
                    },
                ],
            },
        )
        assert p_resp.status_code == 200, p_resp.text
        proc_id = p_resp.json()["id"]

        run_resp = client.post(f"/api/ux/processes/{proc_id}/run")
        assert run_resp.status_code == 200, run_resp.text
        rep = run_resp.json()
        assert rep["status"] == "OK"
        assert len(rep["steps"]) == 2
        assert all(s["status"] == "OK" for s in rep["steps"])
