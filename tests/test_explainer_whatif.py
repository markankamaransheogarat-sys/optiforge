"""Tests for Deterministic Schedule Explainer and What-If Stress Simulator."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.jobs import execute_optimization_sync
from app.config import Settings
from app.domain.models import OptimizationRequest, SolverMethod
from app.engine.explainer import WhatIfRequest, explain_schedule, run_what_if_stress_test
from app.engine.neural import NeuroSchedulePolicy
from app.io.presets import get_preset_dataset
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "test.db",
        neural_weights_path=tmp_path / "weights.npz",
    )
    return TestClient(create_app(settings))


def test_explainer_and_what_if_unit() -> None:
    ds = get_preset_dataset("preset-dairy-plant")
    policy = NeuroSchedulePolicy()
    res = execute_optimization_sync(
        ds,
        OptimizationRequest(
            dataset_id=ds.id,
            method=SolverMethod.NEURO_ALNS,
            time_limit_sec=0.5,
            workers=1,
        ),
        policy,
        run_id="run-test-1",
    )

    rep = explain_schedule(ds, res)
    assert rep.total_cost_rub > 0
    assert len(rep.cost_drivers) >= 1
    assert abs(sum(d.share_pct for d in rep.cost_drivers) - 100.0) <= 0.5
    assert len(rep.bottlenecks) == len(ds.machines)
    assert rep.executive_summary_ru

    wf = run_what_if_stress_test(
        ds,
        res,
        WhatIfRequest(
            scenario_name="Поломка + Сырье +25%",
            machine_down_id="__BOTTLENECK__",
            down_duration_hours=6.0,
            material_cost_pct=25.0,
            time_limit_sec=0.5,
        ),
    )
    assert wf.target_machine_id is not None
    assert len(wf.applied_shocks) == 2
    assert len(wf.metrics) == 5
    cost_row = next(m for m in wf.metrics if m.metric == "total_cost")
    assert cost_row.stressed >= cost_row.baseline * 0.9


def test_explain_and_whatif_endpoints(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        ds_resp = client.post("/api/templates/preset-dairy-plant/load")
        assert ds_resp.status_code == 200
        ds_id = ds_resp.json()["id"]

        opt = client.post(
            "/api/optimize",
            json={
                "dataset_id": ds_id,
                "method": "neuro_alns",
                "time_limit_sec": 0.5,
                "workers": 1,
            },
        )
        assert opt.status_code == 200
        assert opt.json()["run_id"]

        exp = client.get(f"/api/schedule/{ds_id}/explain")
        assert exp.status_code == 200
        exp_data = exp.json()
        assert exp_data["dataset_id"] == ds_id
        assert len(exp_data["cost_drivers"]) >= 1

        wf = client.post(
            f"/api/schedule/{ds_id}/what-if",
            json={
                "scenario_name": "Шок +15%",
                "material_cost_pct": 15.0,
                "time_limit_sec": 0.4,
            },
        )
        assert wf.status_code == 200
        wf_data = wf.json()
        assert wf_data["scenario_name"] == "Шок +15%"
        assert len(wf_data["metrics"]) == 5
