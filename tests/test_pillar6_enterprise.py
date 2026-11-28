"""Tests for Pillar 6: Plan-vs-Fact Variance Bridge, Hypercube Cell Variance & Business Monte Carlo VaR."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "p6.db",
        neural_weights_path=tmp_path / "nn.npz",
    )
    return TestClient(create_app(cfg))


def test_universal_variance_bridge_exact_decomposition(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        plan_model = {
            "name": "План Q1",
            "sense": "maximize",
            "variables": [
                {
                    "id": "pA",
                    "name": "Продукт A",
                    "var_type": "continuous",
                    "lower_bound": 0.0,
                    "upper_bound": 50.0,
                    "obj_coeff": 100.0,
                },
                {
                    "id": "pB",
                    "name": "Продукт B",
                    "var_type": "continuous",
                    "lower_bound": 0.0,
                    "upper_bound": 50.0,
                    "obj_coeff": 60.0,
                },
            ],
            "constraints": [
                {
                    "id": "cap",
                    "name": "Мощность",
                    "operator": "<=",
                    "rhs": 60.0,
                    "coefficients": {"pA": 1.0, "pB": 1.0},
                }
            ],
        }
        actual_model = {
            **plan_model,
            "name": "Факт Q1",
            "variables": [
                {**plan_model["variables"][0], "obj_coeff": 115.0},
                {**plan_model["variables"][1], "obj_coeff": 50.0},
            ],
            "constraints": [
                {**plan_model["constraints"][0], "rhs": 45.0},
            ],
        }

        resp = client.post(
            "/api/universal/variance",
            json={"plan_model": plan_model, "actual_model": actual_model},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["plan_status"] == "OPTIMAL"
        assert data["actual_status"] == "OPTIMAL"
        # Exact bridge decomposition check: Vol + Rate + Mix == total_delta
        decomposed = round(
            data["volume_effect_sum"] + data["rate_effect_sum"] + data["mix_effect_sum"], 3
        )
        assert abs(decomposed - data["total_delta"]) <= 1e-2
        for it in data["items"]:
            part_sum = it["volume_effect"] + it["rate_effect"] + it["mix_effect"]
            assert abs(part_sum - it["total_impact"]) <= 1e-2


def test_hypercube_variance_cells(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        base_cube = {
            "name": "План продаж",
            "sense": "maximize",
            "periods": ["M1", "M2"],
            "dimensions": [{"id": "REG", "name": "Регион", "members": ["Центр", "Урал"]}],
            "measures": [
                {
                    "id": "SALES",
                    "name": "Выручка",
                    "kind": "decision",
                    "lower_bound": 0.0,
                    "upper_bound": 100.0,
                    "obj_coeff": 10.0,
                }
            ],
            "constraints": [
                {
                    "id": "c_lim",
                    "name": "Лимит на период",
                    "scope": "sum_across_slices_per_period",
                    "operator": "<=",
                    "rhs": 120.0,
                    "coefficients": {"SALES": 1.0},
                }
            ],
        }
        actual_cube = {
            **base_cube,
            "name": "Факт продаж",
            "constraints": [{**base_cube["constraints"][0], "rhs": 90.0}],
        }
        resp = client.post(
            "/api/hypercubes/variance",
            json={"plan_cube": base_cube, "actual_cube": actual_cube, "measure_id": "SALES"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["cells"]) == 4  # 2 regions x 2 periods
        assert body["total_delta"] < 0
        assert (
            abs((body["actual_objective"] - body["plan_objective"]) - body["total_delta"]) <= 1e-3
        )


def test_universal_business_monte_carlo_var(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        model_payload = {
            "name": "Портфель стресс",
            "sense": "maximize",
            "variables": [
                {
                    "id": "x1",
                    "name": "Кредиты МСБ",
                    "var_type": "continuous",
                    "lower_bound": 0.0,
                    "upper_bound": 200.0,
                    "obj_coeff": 14.0,
                },
                {
                    "id": "x2",
                    "name": "Корпоративный",
                    "var_type": "continuous",
                    "lower_bound": 0.0,
                    "upper_bound": 200.0,
                    "obj_coeff": 9.0,
                },
            ],
            "constraints": [
                {
                    "id": "liq",
                    "name": "Лимит ликвидности",
                    "operator": "<=",
                    "rhs": 150.0,
                    "coefficients": {"x1": 1.2, "x2": 1.0},
                }
            ],
        }
        resp = client.post(
            "/api/universal/montecarlo",
            json={
                "model": model_payload,
                "simulations": 30,
                "rhs_volatility_pct": 12.0,
                "coeff_volatility_pct": 15.0,
                "seed": 7,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["simulations"] == 30
        assert data["feasible_count"] == 30
        assert data["p5_objective"] <= data["p50_median"] <= data["p95_objective"]
        assert sum(b["count"] for b in data["histogram"]) == 30


def test_import_and_template_workspace_isolation(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        tmpls = client.get("/api/templates").json()
        assert len(tmpls) >= 1
        r_tmpl = client.post(
            f"/api/templates/{tmpls[0]['id']}/load",
            headers={"X-Workspace-Id": "plant_b"},
        )
        assert r_tmpl.status_code == 200, r_tmpl.text

        ds_b = client.get("/api/datasets", headers={"X-Workspace-Id": "plant_b"}).json()
        ds_def = client.get("/api/datasets", headers={"X-Workspace-Id": "default"}).json()
        assert len(ds_b) == 1
        assert len(ds_def) == 0
