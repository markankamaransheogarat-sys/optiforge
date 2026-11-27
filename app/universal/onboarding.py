"""1-Click Demo Holding Bootstrapper: spins up a complete live APS + IBP + Hypercube workspace."""

from __future__ import annotations

from app.api.jobs import execute_optimization_sync
from app.domain.models import OptimizationRequest, SolverMethod
from app.engine.neural import NeuroSchedulePolicy
from app.io.presets import get_preset_dataset
from app.storage.repository import OptiForgeRepository
from app.universal.hypercube import (
    CubeLinkSpec,
    compile_and_solve_hypercube,
    compile_and_solve_hypercube_with_links,
    list_hypercube_presets,
)
from app.universal.solver import solve_universal_model
from app.universal.templates import list_universal_templates


def bootstrap_demo_holding(
    repo: OptiForgeRepository,
    policy: NeuroSchedulePolicy,
    *,
    workspace_id: str = "default",
    actor: str = "planner@optiforge.local",
) -> dict[str, object]:
    """Seed & optimize an end-to-end demo holding (APS Plant + Universal Models + Linked Hypercubes)."""
    # 1. Production APS Factory Schedule (Dairy Plant preset)
    ds_raw = get_preset_dataset("preset-dairy-plant")
    scoped_ds_id = f"demo-dairy-{workspace_id}"
    ds = repo.save_dataset(
        ds_raw.model_copy(update={"id": scoped_ds_id}),
        workspace_id=workspace_id,
    )
    aps_res = execute_optimization_sync(
        ds,
        OptimizationRequest(
            dataset_id=ds.id or scoped_ds_id,
            method=SolverMethod.ALNS,
            time_limit_sec=0.8,
            workers=1,
            compare_baselines=True,
        ),
        policy,
    )
    repo.save_run(aps_res)

    # 2. Financial & Commercial Universal Models (Sales S&OP + FP&A)
    templates = {t.domain_category: t for t in list_universal_templates()}
    saved_models: list[str] = []
    for dom in ("sales_sop", "fpa"):
        if dom in templates:
            m_id = f"demo_{dom}_{workspace_id}"
            m = templates[dom].model_copy(update={"id": m_id, "version_tag": "Демо-База"})
            res_m = solve_universal_model(m)
            repo.save_universal_model(m, last_result=res_m, actor=actor, workspace_id=workspace_id)
            saved_models.append(m_id)

    # 3. Linked N-D Multi-Period Hypercubes (S&OP Rolling -> Treasury Cash Flow)
    hc_presets = list_hypercube_presets()
    sop_cube = hc_presets[0].model_copy(
        update={"id": f"cube_sop_{workspace_id}", "workspace_id": workspace_id}
    )
    res_sop = compile_and_solve_hypercube(sop_cube)
    repo.save_hypercube(sop_cube, last_result=res_sop, actor=actor)

    tr_cube = hc_presets[1].model_copy(
        update={
            "id": f"cube_bdds_{workspace_id}",
            "workspace_id": workspace_id,
            "cube_links": [
                CubeLinkSpec(
                    source_cube_id=sop_cube.id or f"cube_sop_{workspace_id}",
                    source_measure_id="MARGIN",
                    target_measure_id="NET_OCF",
                    target_prefix="VAL",
                    aggregation="sum_per_period",
                    multiplier=0.0008,
                    offset=-1.5,
                )
            ],
        }
    )
    res_tr = compile_and_solve_hypercube_with_links(tr_cube, repo)
    repo.save_hypercube(tr_cube, last_result=res_tr, actor=actor)

    return {
        "workspace_id": workspace_id,
        "dataset_id": ds.id,
        "aps_run_id": aps_res.run_id,
        "aps_total_cost": aps_res.kpis.total_cost,
        "universal_models": saved_models,
        "hypercubes": [sop_cube.id, tr_cube.id],
    }
