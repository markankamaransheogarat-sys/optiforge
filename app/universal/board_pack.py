"""Executive Board Pack Report Builder (Print-ready HTML & Markdown)."""

from __future__ import annotations

import html
from datetime import UTC, datetime

from app.storage.repository import OptiForgeRepository
from app.universal.copilot import build_executive_cockpit
from app.universal.driver_tree import build_holding_driver_tree


def _esc(val: object) -> str:
    return html.escape(str(val or ""), quote=True)


def _health_badge_html(status: str) -> str:
    cls = {"OK": "badge-ok", "WARN": "badge-warn", "CRIT": "badge-crit"}.get(
        status, "badge-neutral"
    )
    label = {"OK": "НОРМА", "WARN": "ВНИМАНИЕ", "CRIT": "КРИТИЧНО"}.get(status, status)
    return f'<span class="badge {cls}">{_esc(label)}</span>'


def build_board_pack_markdown(repo: OptiForgeRepository, workspace_id: str = "default") -> str:
    """Build concise Markdown executive briefing pack for holding leadership."""
    cockpit = build_executive_cockpit(repo, workspace_id=workspace_id)
    tree = build_holding_driver_tree(repo, workspace_id=workspace_id)
    audits = repo.list_audit_trail(limit=12, workspace_id=workspace_id)

    lines = [
        f"# Board Pack — OptiForge Enterprise ({workspace_id})",
        f"_Сформировано: {cockpit.generated_at}_",
        "",
        f"**Общий статус контура:** `{cockpit.overall_health}` | **Эффект:** {cockpit.total_estimated_gain_label}",
        f"**Активных бизнес-моделей:** {cockpit.active_models_count} | **APS расчётов:** {cockpit.aps_runs_count} | **EBITDA дерева драйверов:** {tree.root_ebitda:,.2f}",
        "",
        "## Светофоры доменов",
        "| Контур | Статус | Ключевая метрика | Рекомендация |",
        "|---|---|---|---|",
    ]
    for s in cockpit.signals:
        lines.append(f"| {s.title} | {s.status} | {s.primary_metric} | {s.recommended_action} |")

    lines.extend(["", "## Ключевые узкие горлышки (Shadow Prices)"])
    if not cockpit.top_bottlenecks:
        lines.append("- Связывающих ограничений по Shadow Price не выявлено.")
    else:
        for b in cockpit.top_bottlenecks:
            sp = f"{b.shadow_price:+.2f}" if b.shadow_price is not None else "MILP"
            lines.append(
                f"- **{b.source} -> {b.constraint_name}** ({b.utilization_pct:.1f}%): `{sp}` — {b.action_hint}"
            )

    lines.extend(["", "## Выводы для Совета Директоров"])
    for item in cockpit.ai_executive_brief:
        lines.append(f"- {item}")

    if audits:
        lines.extend(["", "## Последние события аудита"])
        for a in audits[:8]:
            detail_txt = f"{a.field}: {a.old_value} -> {a.new_value}"
            lines.append(f"- `{a.created_at[:19]}` **{a.actor}** [{a.action}]: {detail_txt}")

    return "\n".join(lines) + "\n"


def build_board_pack_html(repo: OptiForgeRepository, workspace_id: str = "default") -> str:
    """Build XSS-safe, self-contained print-ready HTML Board Pack report (saveable to PDF)."""
    cockpit = build_executive_cockpit(repo, workspace_id=workspace_id)
    tree = build_holding_driver_tree(repo, workspace_id=workspace_id)
    audits = repo.list_audit_trail(limit=12, workspace_id=workspace_id)
    ts_human = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")

    sig_rows = (
        "".join(
            f"""
        <tr>
          <td><strong>{_esc(s.title)}</strong><div class="sub">{_esc(s.subtext)}</div></td>
          <td>{_health_badge_html(s.status)}</td>
          <td class="mono">{_esc(s.primary_metric)}</td>
          <td>{_esc(s.recommended_action)}</td>
        </tr>
        """
            for s in cockpit.signals
        )
        or '<tr><td colspan="4" class="sub">Модели ещё не сохранены.</td></tr>'
    )

    bn_rows = (
        "".join(
            f"""
        <tr>
          <td><strong>{_esc(b.source)}</strong></td>
          <td>{_esc(b.constraint_name)}</td>
          <td class="mono">{b.utilization_pct:.1f}%</td>
          <td class="mono">{_esc(f"{b.shadow_price:+.2f}" if b.shadow_price is not None else "MILP")}</td>
          <td>{_esc(b.action_hint)}</td>
        </tr>
        """
            for b in cockpit.top_bottlenecks
        )
        or '<tr><td colspan="5" class="sub">Критических узких горлышек не выявлено.</td></tr>'
    )

    model_rows = (
        "".join(
            f"""
        <tr>
          <td><strong>{_esc(m.name)}</strong></td>
          <td class="mono">{_esc(m.domain_category)}</td>
          <td class="mono">{_esc(m.version_tag)} (v{m.version_num})</td>
          <td class="mono">{_esc(m.workflow_status)}</td>
          <td class="mono">{_esc(m.last_status)}</td>
          <td class="mono">{_esc(f"{m.last_objective:,.2f}" if m.last_objective is not None else "—")}</td>
        </tr>
        """
            for m in cockpit.saved_models
        )
        or '<tr><td colspan="6" class="sub">Нет сохранённых моделей.</td></tr>'
    )

    brief_items = "".join(f"<li>{_esc(line)}</li>" for line in cockpit.ai_executive_brief)

    audit_rows = (
        "".join(
            f"""
        <tr>
          <td class="mono">{_esc((a.created_at or "")[:19].replace("T", " "))}</td>
          <td><strong>{_esc(a.actor)}</strong></td>
          <td class="mono">{_esc(a.action)}</td>
          <td>{_esc(f"{a.field}: {a.old_value} -> {a.new_value}")}</td>
        </tr>
        """
            for a in audits
        )
        or '<tr><td colspan="4" class="sub">Журнал аудита пуст.</td></tr>'
    )

    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <title>Board Pack — OptiForge Enterprise ({_esc(workspace_id)})</title>
  <style>
    :root {{ --ink:#0f172a; --muted:#475569; --border:#e2e8f0; --bg:#ffffff; --accent:#1d4ed8; }}
    * {{ box-sizing: border-box; }}
    body {{ font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: var(--ink); background: #f8fafc; margin: 0; padding: 24px; line-height: 1.45; }}
    .page {{ max-width: 1080px; margin: 0 auto; background: var(--bg); padding: 32px; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 4px 20px rgba(15,23,42,.06); }}
    .hdr {{ display:flex; justify-content:space-between; align-items:flex-start; border-bottom:2px solid #0f172a; padding-bottom:14px; margin-bottom:20px; }}
    h1 {{ font-size:22px; margin:0 0 4px 0; }}
    h2 {{ font-size:15px; text-transform:uppercase; letter-spacing:.04em; color:#1e293b; margin:24px 0 10px 0; border-bottom:1px solid var(--border); padding-bottom:6px; }}
    .sub {{ font-size:12px; color:var(--muted); }}
    .mono {{ font-family: "JetBrains Mono", monospace; font-size:12px; }}
    .kpi-grid {{ display:grid; grid-template-columns: repeat(4, 1fr); gap:12px; margin-bottom:18px; }}
    .kpi {{ border:1px solid var(--border); border-radius:8px; padding:12px; background:#f8fafc; }}
    .kpi-lbl {{ font-size:11px; color:var(--muted); text-transform:uppercase; }}
    .kpi-val {{ font-size:20px; font-weight:700; margin-top:4px; }}
    table {{ width:100%; border-collapse:collapse; font-size:12.5px; margin-bottom:12px; }}
    th, td {{ border:1px solid var(--border); padding:8px 10px; text-align:left; vertical-align:top; }}
    th {{ background:#f1f5f9; font-weight:600; }}
    .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }}
    .badge-ok {{ background:#dcfce7; color:#166534; }}
    .badge-warn {{ background:#fef3c7; color:#92400e; }}
    .badge-crit {{ background:#fee2e2; color:#991b1b; }}
    .badge-neutral {{ background:#e2e8f0; color:#334155; }}
    .brief-box {{ background:#eff6ff; border-left:4px solid var(--accent); padding:12px 16px; border-radius:6px; }}
    .brief-box ul {{ margin:0; padding-left:18px; }}
    .btn-print {{ background:#0f172a; color:#fff; border:none; padding:8px 14px; border-radius:6px; font-weight:600; cursor:pointer; }}
    @media print {{
      body {{ background:#fff; padding:0; }}
      .page {{ border:none; box-shadow:none; padding:0; max-width:none; }}
      .no-print {{ display:none !important; }}
    }}
  </style>
</head>
<body>
  <div class="page">
    <div class="hdr">
      <div>
        <h1>OPTIFORGE ENTERPRISE — EXECUTIVE BOARD PACK</h1>
        <div class="sub">Контур управления (Workspace): <strong>{_esc(workspace_id)}</strong> • Дата: {_esc(ts_human)}</div>
      </div>
      <div style="display:flex;gap:10px;align-items:center">
        {_health_badge_html(cockpit.overall_health)}
        <button class="btn-print no-print" onclick="window.print()">🖨 Печать / Сохранить PDF</button>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-lbl">Консолид. эффект / KPI</div><div class="kpi-val">{_esc(cockpit.total_estimated_gain_label)}</div></div>
      <div class="kpi"><div class="kpi-lbl">EBITDA (Value Driver Tree)</div><div class="kpi-val mono">{tree.root_ebitda:,.2f}</div></div>
      <div class="kpi"><div class="kpi-lbl">Активных моделей MILP/LP</div><div class="kpi-val mono">{cockpit.active_models_count}</div></div>
      <div class="kpi"><div class="kpi-lbl">Оптимизаций APS</div><div class="kpi-val mono">{cockpit.aps_runs_count}</div></div>
    </div>

    <h2>1. Сводное резюме для Совета Директоров</h2>
    <div class="brief-box"><ul>{brief_items}</ul></div>

    <h2>2. Светофоры состояния по направлениям бизнеса</h2>
    <table>
      <thead><tr><th>Направление</th><th>Статус</th><th>Целевая метрика</th><th>Управленческое действие</th></tr></thead>
      <tbody>{sig_rows}</tbody>
    </table>

    <h2>3. Узкие горлышки и маржинальный эффект (Shadow Prices)</h2>
    <table>
      <thead><tr><th>Модель</th><th>Ограничение</th><th>Загрузка</th><th>Shadow Price</th><th>Экономический эффект</th></tr></thead>
      <tbody>{bn_rows}</tbody>
    </table>

    <h2>4. Реестр корпоративных моделей и версий (OCC & Workflow)</h2>
    <table>
      <thead><tr><th>Модель</th><th>Отрасль</th><th>Сценарий / Версия</th><th>Workflow</th><th>Статус</th><th>Цель</th></tr></thead>
      <tbody>{model_rows}</tbody>
    </table>

    <h2>5. Журнал корпоративного аудита (Последние события)</h2>
    <table>
      <thead><tr><th>Время</th><th>Автор</th><th>Действие</th><th>Детали</th></tr></thead>
      <tbody>{audit_rows}</tbody>
    </table>
  </div>
</body>
</html>"""
