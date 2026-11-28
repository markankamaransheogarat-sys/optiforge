"""Cross-Domain Control Tower Exception Alerts Engine with Deep-Jump Targets."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.engine.dq_firewall import audit_dataset_quality
from app.storage.repository import OptiForgeRepository
from app.universal.copilot import build_executive_cockpit


class ControlTowerAlert(BaseModel):
    """Prioritized business or operational exception with direct UI navigation."""

    id: str
    severity: Literal["critical", "warning", "info"]
    category: Literal["production", "dq", "model", "bottleneck", "warehouse"]
    title: str
    detail: str
    target_sheet: str
    entity_id: str | None = None
    action_label: str


class ControlTowerAlertsResponse(BaseModel):
    """Aggregated active exceptions sorted by business severity."""

    generated_at: str
    critical_count: int
    warning_count: int
    total_count: int
    alerts: list[ControlTowerAlert] = Field(default_factory=list)


def build_control_tower_alerts(
    repo: OptiForgeRepository, workspace_id: str = "default"
) -> ControlTowerAlertsResponse:
    """Scan active APS runs, datasets, and business models for prioritized exceptions."""
    alerts: list[ControlTowerAlert] = []
    cockpit = build_executive_cockpit(repo, workspace_id=workspace_id)
    datasets = repo.list_datasets(workspace_id=workspace_id)

    # 1. Business Model Infeasibility & Bottleneck Saturation
    for sig in cockpit.signals:
        if sig.status == "CRIT":
            alerts.append(
                ControlTowerAlert(
                    id=f"sig-{sig.domain}",
                    severity="critical",
                    category="model",
                    title=f"Конфликт правил в контуре «{sig.title}»",
                    detail=f"{sig.subtext} — {sig.recommended_action}",
                    target_sheet="universal" if sig.domain != "production" else "gantt",
                    entity_id=sig.model_id,
                    action_label="Открыть модель",
                )
            )

    for idx, bn in enumerate(cockpit.top_bottlenecks[:4]):
        if bn.utilization_pct >= 98.5:
            sp_txt = (
                f" (Shadow Price {bn.shadow_price:+.2f})" if bn.shadow_price is not None else ""
            )
            alerts.append(
                ControlTowerAlert(
                    id=f"bn-{idx}",
                    severity="warning",
                    category="bottleneck",
                    title=f"Узкое горлышко {bn.utilization_pct:.0f}%: {bn.constraint_name}",
                    detail=f"{bn.source}{sp_txt} — {bn.action_hint}",
                    target_sheet="universal",
                    action_label="Снять лимит в MILP",
                )
            )

    # 2. Live APS Schedule Delays, Spoilage & Data Quality Firewall
    for ds_sum in datasets[:5]:
        ds = repo.get_dataset(ds_sum.id)
        dq = audit_dataset_quality(ds)
        if dq.critical_count > 0:
            alerts.append(
                ControlTowerAlert(
                    id=f"dq-{ds.id}",
                    severity="critical",
                    category="dq",
                    title=f"Data Quality FAIL ({dq.score_pct}%): «{ds.name}»",
                    detail=f"Критических аномалий: {dq.critical_count} (автоисправимых: {dq.fixable_count})",
                    target_sheet="dimensions",
                    entity_id=ds.id,
                    action_label="Запустить DQ Auto-Fix",
                )
            )

        runs = repo.list_runs(ds_sum.id, limit=1)
        if runs:
            res = repo.get_run(runs[0]["run_id"])
            if res and res.kpis.late_jobs_count > 0:
                alerts.append(
                    ControlTowerAlert(
                        id=f"aps-late-{ds.id}",
                        severity="warning",
                        category="production",
                        title=f"Срыв сроков на производстве: {res.kpis.late_jobs_count} заказ(ов)",
                        detail=f"План «{ds.name}»: On-Time {res.kpis.on_time_pct:.1f}%, суммарное опоздание {res.kpis.total_tardiness_min:.0f} мин.",
                        target_sheet="gantt",
                        entity_id=ds.id,
                        action_label="Сдвинуть в Ганте",
                    )
                )
            if res and res.kpis.material_spoilage_units > 0:
                alerts.append(
                    ControlTowerAlert(
                        id=f"aps-spoil-{ds.id}",
                        severity="critical",
                        category="warehouse",
                        title=f"Порча сырья на складе: {res.kpis.material_spoilage_units:.1f} ед.",
                        detail=f"План «{ds.name}»: потери {res.kpis.spoilage_cost:,.0f} ₽ — требуется корректировка закупок.",
                        target_sheet="gantt",
                        entity_id=ds.id,
                        action_label="Открыть склад/Гант",
                    )
                )

    sev_rank = {"critical": 0, "warning": 1, "info": 2}
    alerts.sort(key=lambda a: sev_rank.get(a.severity, 9))
    crit = sum(1 for a in alerts if a.severity == "critical")
    warn = sum(1 for a in alerts if a.severity == "warning")
    return ControlTowerAlertsResponse(
        generated_at=datetime.now(UTC).isoformat(),
        critical_count=crit,
        warning_count=warn,
        total_count=len(alerts),
        alerts=alerts,
    )
