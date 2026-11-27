/* OptiForge APS — Реальные вводные, маппинг таблиц, календарный Гант и нейро-эвристики */

const PALETTE = [
  "#38bdf8",
  "#10b981",
  "#a78bfa",
  "#f472b6",
  "#22d3ee",
  "#84cc16",
  "#fb923c",
  "#e879f9",
];

const FEATURE_RU = {
  norm_proc_duration: "Длительность операции",
  norm_due_date: "Срок сдачи (дедлайн)",
  norm_slack: "Запас времени (slack)",
  log_priority_weight: "Вес / штраф срыва",
  wspt_urgency: "Срочность WSPT (вес/время)",
  machine_flexibility: "Доступность линий",
  avg_eligible_speed: "Скорость доступных линий",
  avg_incoming_setup: "Средняя длительность переналадки",
  family_cluster_share: "Размер кластера семейства",
  due_window_contention: "Конкуренция к дедлайну",
  material_tightness: "Напряжённость по сырью",
  release_delay_ratio: "Задержка поступления",
  tardiness_setup_ratio: "Баланс штраф / переналадка",
  global_load_factor: "Общая загрузка завода",
};

const OPERATOR_RU = {
  worst_cost: "Снять самые затратные заказы",
  shaw_related: "Снять похожие (Shaw-кластер)",
  bottleneck_block: "Разгрузить узкую линию",
  random_destroy: "Случайная диверсификация",
  best_insertion: "Лучшая вставка по целевой",
  regret_2: "Regret-2 (защита от потерь)",
  family_cluster: "Группировка по семействам",
  neural_guided: "Нейро-направленная вставка",
};

const JOB_TARGET_FIELDS = [
  ["__ignore__", "— пропустить колонку —"],
  ["id", "Код заказа (id)"],
  ["sku", "Продукт / Артикул (sku)"],
  ["family", "Семейство / Группа (family)"],
  ["quantity", "Количество / Объём"],
  ["base_duration_min", "Длительность в мин (обяз.)"],
  ["release_min", "Доступен с (мин или дата)"],
  ["due_min", "Срок / Дедлайн (мин или дата, обяз.)"],
  ["priority_weight", "Штраф за час опоздания / Приоритет"],
  ["allowed_machines", "Допустимые линии (через запятую)"],
  ["predecessor_ids", "Предшественники / Передел (ID через ,)"],
  ["material_id", "Код сырья (BOM)"],
  ["material_qty", "Расход сырья"],
];

const state = {
  datasets: [],
  templates: [],
  activeDataset: null,
  activeResult: null,
  liveConvergence: [],
  activeSubtab: "jobs",
  eventSource: null,
  pendingImport: null, // { file, inspection, mapping }
};

const $ = (id) => document.getElementById(id);

function toast(msg, kind = "ok") {
  const wrap = $("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 4800);
}

function fmtCost(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return Number(v).toLocaleString("ru-RU", { maximumFractionDigits: 1 });
}

function fmtTimeOffset(offsetMin, anchorIso) {
  if (offsetMin === null || offsetMin === undefined) return "—";
  if (!anchorIso) {
    return `${Math.round(offsetMin)}м`;
  }
  const dt = new Date(new Date(anchorIso).getTime() + offsetMin * 60000);
  if (Number.isNaN(dt.getTime())) return `${Math.round(offsetMin)}м`;
  const dd = String(dt.getDate()).padStart(2, "0");
  const mm = String(dt.getMonth() + 1).padStart(2, "0");
  const hh = String(dt.getHours()).padStart(2, "0");
  const mi = String(dt.getMinutes()).padStart(2, "0");
  return `${dd}.${mm} ${hh}:${mi}`;
}

function fmtDuration(m) {
  if (m === null || m === undefined) return "—";
  const hrs = (m / 60).toFixed(1);
  return `${Math.round(m)} мин (${hrs} ч)`;
}

function switchTab(tabName) {
  document
    .querySelectorAll(".tab-btn")
    .forEach((b) => b.classList.remove("active"));
  document
    .querySelectorAll(".tab-panel")
    .forEach((p) => p.classList.remove("active"));
  const btn = document.querySelector(`.tab-btn[data-tab="${tabName}"]`);
  const panel = $(`tab-${tabName}`);
  if (btn && panel) {
    btn.classList.add("active");
    panel.classList.add("active");
  }
}

function familyColorMap(operations) {
  const fams = [...new Set(operations.map((o) => o.family))];
  const map = {};
  fams.forEach((f, idx) => {
    map[f] = PALETTE[idx % PALETTE.length];
  });
  return map;
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let errText = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      errText = data.message || data.detail || errText;
    } catch {
      /* ignore */
    }
    throw new Error(errText);
  }
  return res.json();
}

async function loadTemplates() {
  state.templates = await apiFetch("/api/templates");
  const sel = $("template-select");
  sel.innerHTML = "";
  for (const t of state.templates) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = `${t.name}`;
    sel.appendChild(opt);
  }
}

async function loadDatasets(selectId = null) {
  state.datasets = await apiFetch("/api/datasets");
  const sel = $("dataset-select");
  sel.innerHTML = "";

  if (!state.datasets.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "— Нет загруженных вводных —";
    sel.appendChild(opt);
    state.activeDataset = null;
    $("btn-run").disabled = true;
    $("btn-delete-dataset").disabled = true;
    $("project-editor-area").classList.add("hidden");
    $("no-project-placeholder").classList.remove("hidden");
    return false;
  }

  for (const ds of state.datasets) {
    const opt = document.createElement("option");
    opt.value = ds.id;
    opt.textContent = `${ds.name} (${ds.job_count} зак. • ${ds.machine_count} лин.)`;
    sel.appendChild(opt);
  }
  const targetId =
    selectId && state.datasets.some((d) => d.id === selectId)
      ? selectId
      : state.datasets[0].id;
  sel.value = targetId;
  await selectDataset(targetId);
  return true;
}

async function selectDataset(datasetId) {
  if (!datasetId) return;
  state.activeDataset = await apiFetch(
    `/api/datasets/${encodeURIComponent(datasetId)}`,
  );
  $("btn-run").disabled = false;
  $("btn-delete-dataset").disabled = false;
  $("project-editor-area").classList.remove("hidden");
  $("no-project-placeholder").classList.add("hidden");
  syncProjectInputs();
  renderEditorTable();
}

function syncProjectInputs() {
  const ds = state.activeDataset;
  if (!ds) return;
  $("ds-name-input").value = ds.name || "";
  $("ds-start-iso").value = ds.schedule_start_iso || "";
  const w = ds.weights;
  if (w) {
    $("w-makespan").value = w.makespan_per_hour;
    $("w-tardiness").value = w.tardiness_multiplier;
    $("w-setup").value = w.setup_multiplier;
    $("w-run").value = w.run_cost_multiplier;
    $("w-overtime").value = w.overtime_multiplier;
    $("w-stockout").value = w.stockout_penalty_per_unit;
  }
}

async function loadNeuralStatus() {
  const info = await apiFetch("/api/neural/status");
  $("neural-arch-label").textContent =
    `${info.architecture} • ${info.optimizer}`;
  $("nn-epochs").textContent = String(info.trained_epochs);
  $("nn-samples").textContent = Number(info.trained_samples).toLocaleString(
    "ru-RU",
  );
  $("nn-valloss").textContent = Number(info.last_val_loss).toFixed(4);
  const up = Number(info.last_uplift_vs_edd_pct || 0);
  $("nn-uplift").textContent = `${up >= 0 ? "+" : ""}${up.toFixed(2)}%`;
  renderFeatureImportance(info.feature_importance || {});
}

function renderFeatureImportance(impMap) {
  const container = $("feature-importance-bars");
  container.innerHTML = "";
  const entries = Object.entries(impMap);
  const maxVal = Math.max(...entries.map((e) => e[1]), 1);
  for (const [name, pct] of entries) {
    const label = FEATURE_RU[name] || name;
    const row = document.createElement("div");
    row.className = "op-row";
    row.innerHTML = `
      <div class="op-meta">
        <span>${label}</span>
        <span class="mono text-emerald">${pct.toFixed(1)}%</span>
      </div>
      <div class="bar-track">
        <div class="bar-fill" style="width:${(pct / maxVal) * 100}%"></div>
      </div>
    `;
    container.appendChild(row);
  }
}

function renderKPIs(res) {
  const k = res.kpis;
  $("kpi-total-cost").textContent = fmtCost(k.total_cost);
  const imp = res.improvement_vs_edd_pct;
  const impEl = $("kpi-improvement");
  impEl.textContent =
    imp >= 0
      ? `-${imp.toFixed(1)}% экономии vs EDD`
      : `+${Math.abs(imp).toFixed(1)}% к EDD`;
  impEl.className = `pill ${imp >= 0 ? "pill-emerald" : "pill-amber"}`;

  $("kpi-ontime").textContent = `${k.on_time_pct.toFixed(1)}%`;
  $("kpi-late-jobs").textContent =
    `Опоздавших: ${k.late_jobs_count} из ${res.operations.length}`;

  $("kpi-setup").textContent = fmtDuration(k.total_setup_min);
  $("kpi-setup-cost").textContent = `Штраф/стоимость: ${fmtCost(k.setup_cost)}`;

  $("kpi-makespan").textContent = fmtDuration(k.makespan_min);
  $("kpi-util").textContent =
    `Загрузка линий: ${k.utilization_pct.toFixed(1)}%`;

  const v = res.validation;
  $("kpi-audit").textContent = v.is_valid ? "100% ВАЛИДНО" : "ЕСТЬ ОШИБКИ";
  $("kpi-audit").style.color = v.is_valid ? "var(--emerald)" : "var(--rose)";
  $("kpi-audit-detail").textContent =
    `Проверено ${v.checked_operations} опер. • ${v.issues.length} замеч.`;

  $("kpi-runtime").textContent = `${res.runtime_sec.toFixed(2)} сек`;
  $("kpi-iters").textContent =
    `${res.iterations.toLocaleString("ru-RU")} итер. • ${res.workers_used} ядр.`;
}

function renderGantt(res) {
  const viewport = $("gantt-viewport");
  const ops = res.operations;
  if (!ops.length) {
    viewport.innerHTML = `<div class="empty-state">Нет операций для отображения.</div>`;
    return;
  }

  const anchor = res.schedule_start_iso || null;
  const fMap = familyColorMap(ops);
  const famSel = $("gantt-family-filter");
  const prevFam = famSel.value || "ALL";
  famSel.innerHTML = `<option value="ALL">Все семейства</option>`;
  for (const fam of Object.keys(fMap)) {
    const opt = document.createElement("option");
    opt.value = fam;
    opt.textContent = fam;
    famSel.appendChild(opt);
  }
  famSel.value = fMap[prevFam] ? prevFam : "ALL";
  const activeFam = famSel.value;

  const legend = $("gantt-legend");
  legend.innerHTML =
    Object.entries(fMap)
      .map(
        ([fam, col]) =>
          `<span class="legend-item"><span class="legend-swatch" style="background:${col}"></span>${fam}</span>`,
      )
      .join("") +
    `<span class="legend-item"><span class="legend-swatch" style="background:#f59e0b"></span>Переналадка / Мойка</span>` +
    `<span class="legend-item"><span class="legend-swatch" style="background:transparent;border:2px solid #f43f5e"></span>Опоздание к сроку</span>`;

  const zoom = parseFloat($("gantt-zoom").value || "1.25");
  const horizon = Math.max(res.kpis.makespan_min, 60);
  const pxWidth = Math.max(760, Math.round(820 * zoom));

  const grid = document.createElement("div");
  grid.className = "gantt-grid";
  grid.style.width = `${pxWidth + 172}px`;

  const axis = document.createElement("div");
  axis.className = "gantt-axis";
  const stepCount = 8;
  for (let i = 0; i <= stepCount; i++) {
    const t = (horizon / stepCount) * i;
    const tick = document.createElement("div");
    tick.className = "gantt-tick";
    tick.style.left = `${(i / stepCount) * 100}%`;
    tick.textContent = fmtTimeOffset(t, anchor);
    axis.appendChild(tick);
  }
  grid.appendChild(axis);

  const opsByMachine = {};
  for (const op of ops) {
    (opsByMachine[op.machine_id] ||= []).push(op);
  }

  const dsMachines = state.activeDataset ? state.activeDataset.machines : [];
  const machLookup = Object.fromEntries(dsMachines.map((m) => [m.id, m]));

  for (const ms of res.machine_summaries) {
    const row = document.createElement("div");
    row.className = "gantt-row";

    const label = document.createElement("div");
    label.className = "gantt-row-label";
    label.innerHTML = `<strong>${ms.machine_id}</strong><span class="muted mono">${ms.utilization_pct.toFixed(0)}% загр. • ${ms.job_count} зак.</span>`;
    row.appendChild(label);

    const track = document.createElement("div");
    track.className = "gantt-track";

    const mSpec = machLookup[ms.machine_id];
    if (
      mSpec &&
      mSpec.maintenance_start_min !== null &&
      mSpec.maintenance_end_min !== null
    ) {
      const mEl = document.createElement("div");
      mEl.className = "gantt-maint";
      mEl.style.left = `${(mSpec.maintenance_start_min / horizon) * 100}%`;
      mEl.style.width = `${((mSpec.maintenance_end_min - mSpec.maintenance_start_min) / horizon) * 100}%`;
      mEl.title = `Плановое ТО: ${fmtTimeOffset(mSpec.maintenance_start_min, anchor)} — ${fmtTimeOffset(mSpec.maintenance_end_min, anchor)}`;
      track.appendChild(mEl);
    }

    for (const op of opsByMachine[ms.machine_id] || []) {
      const dimmed = activeFam !== "ALL" && op.family !== activeFam;
      if (op.setup_min > 0) {
        const sEl = document.createElement("div");
        sEl.className = "gantt-setup";
        sEl.style.left = `${(op.setup_start_min / horizon) * 100}%`;
        sEl.style.width = `${Math.max((op.setup_min / horizon) * 100, 0.35)}%`;
        if (dimmed) sEl.style.opacity = "0.2";
        track.appendChild(sEl);
      }

      const jEl = document.createElement("div");
      jEl.className = `gantt-job${op.tardiness_min > 0 ? " late" : ""}${dimmed ? " dimmed" : ""}`;
      jEl.style.left = `${(op.start_min / horizon) * 100}%`;
      jEl.style.width = `${Math.max((op.duration_min / horizon) * 100, 0.7)}%`;
      jEl.style.background = fMap[op.family] || "#38bdf8";
      jEl.textContent = op.job_id;
      jEl.addEventListener("mouseenter", (e) =>
        showGanttTooltip(e, op, anchor),
      );
      jEl.addEventListener("mousemove", moveGanttTooltip);
      jEl.addEventListener("mouseleave", hideGanttTooltip);
      track.appendChild(jEl);
    }

    row.appendChild(track);
    grid.appendChild(row);
  }

  viewport.innerHTML = "";
  viewport.appendChild(grid);
}

function showGanttTooltip(e, op, anchor) {
  const tip = $("gantt-tooltip");
  const preds = op.predecessor_ids?.length
    ? `<br/>После: ${op.predecessor_ids.join(", ")}`
    : "";
  tip.innerHTML = `
    <div class="mono" style="font-weight:700;margin-bottom:4px;">${op.job_id} • ${op.sku}</div>
    <div class="muted">Семейство: <strong style="color:#f1f5f9">${op.family}</strong> (после ${op.prev_family})${preds}</div>
    <div class="mono" style="margin-top:6px;">
      Переналадка: ${op.setup_min} мин (${fmtCost(op.setup_cost)})<br/>
      Работа: ${fmtTimeOffset(op.start_min, anchor)} → ${fmtTimeOffset(op.end_min, anchor)} (${op.duration_min}м)<br/>
      Срок: ${fmtTimeOffset(op.due_min, anchor)} • Опозд.: <span style="color:${op.tardiness_min > 0 ? "#f43f5e" : "#10b981"}">${op.tardiness_min}м</span><br/>
      Риск ИИ: ${(op.neural_risk * 100).toFixed(1)}%
    </div>
  `;
  tip.classList.remove("hidden");
  moveGanttTooltip(e);
}

function moveGanttTooltip(e) {
  const tip = $("gantt-tooltip");
  tip.style.left = `${Math.min(e.clientX + 14, window.innerWidth - 295)}px`;
  tip.style.top = `${Math.min(e.clientY + 14, window.innerHeight - 180)}px`;
}

function hideGanttTooltip() {
  $("gantt-tooltip").classList.add("hidden");
}

function renderMachineCards(res) {
  const wrap = $("machine-cards");
  wrap.innerHTML = "";
  for (const ms of res.machine_summaries) {
    const card = document.createElement("div");
    card.className = "machine-card";
    card.innerHTML = `
      <div class="machine-card-top">
        <div>
          <strong>${ms.machine_name}</strong>
          <span class="muted mono"> (${ms.machine_id})</span>
        </div>
        <span class="pill pill-emerald">${ms.utilization_pct.toFixed(1)}% загр.</span>
      </div>
      <div class="bar-track"><div class="bar-fill" style="width:${ms.utilization_pct}%"></div></div>
      <div class="muted mono" style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;">
        <span>Заказов: ${ms.job_count}</span>
        <span>Мойки: ${ms.setup_min}м</span>
        <span>Работа: ${fmtCost(ms.run_cost)}</span>
        <span>Опозд.: ${fmtCost(ms.tardiness_cost)}</span>
      </div>
    `;
    wrap.appendChild(card);
  }
}

function renderOperationsTable(res) {
  const query = ($("ops-search").value || "").trim().toLowerCase();
  const tbody = $("ops-tbody");
  tbody.innerHTML = "";
  const anchor = res.schedule_start_iso || null;
  const filtered = res.operations.filter(
    (o) =>
      !query ||
      o.job_id.toLowerCase().includes(query) ||
      o.sku.toLowerCase().includes(query) ||
      o.machine_id.toLowerCase().includes(query) ||
      o.family.toLowerCase().includes(query),
  );
  for (const op of filtered) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="mono">${op.machine_id}</td>
      <td class="mono"><strong>${op.job_id}</strong></td>
      <td>${op.sku}</td>
      <td class="mono">${op.family}</td>
      <td class="mono">${op.setup_min > 0 ? `${op.setup_min}м` : "0"}</td>
      <td class="mono">${fmtTimeOffset(op.start_min, anchor)} → ${fmtTimeOffset(op.end_min, anchor)}</td>
      <td class="mono">${fmtTimeOffset(op.due_min, anchor)}</td>
      <td class="mono" style="color:${op.tardiness_min > 0 ? "var(--rose)" : "var(--emerald)"}">${op.tardiness_min}м</td>
      <td class="mono">${(op.neural_risk * 100).toFixed(0)}%</td>
    `;
    tbody.appendChild(tr);
  }
}

function drawLineChart(canvasId, seriesList, yLabel = "Издержки") {
  const canvas = $(canvasId);
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const pad = { l: 74, r: 20, t: 20, b: 32 };
  const plotW = w - pad.l - pad.r;
  const plotH = h - pad.t - pad.b;

  const allPts = seriesList.flatMap((s) => s.points);
  if (allPts.length < 2) {
    ctx.fillStyle = "#64748b";
    ctx.font = "12px JetBrains Mono, monospace";
    ctx.fillText(
      "Запустите оптимизацию или обучение для отрисовки графика...",
      pad.l,
      h / 2,
    );
    return;
  }

  const xs = allPts.map((p) => p.x);
  const ys = allPts.map((p) => p.y);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs, minX + 1e-6);
  const minY = Math.min(...ys) * 0.97;
  const maxY = Math.max(...ys, minY + 1e-6) * 1.02;

  ctx.strokeStyle = "rgba(148,163,184,0.12)";
  ctx.lineWidth = 1;
  ctx.fillStyle = "#94a3b8";
  ctx.font = "11px JetBrains Mono, monospace";
  for (let i = 0; i <= 4; i++) {
    const gy = pad.t + (plotH / 4) * i;
    ctx.beginPath();
    ctx.moveTo(pad.l, gy);
    ctx.lineTo(w - pad.r, gy);
    ctx.stroke();
    const val = maxY - ((maxY - minY) / 4) * i;
    ctx.fillText(
      val >= 100 ? Math.round(val).toLocaleString("ru-RU") : val.toFixed(3),
      6,
      gy + 4,
    );
  }

  for (const s of seriesList) {
    if (!s.points.length) continue;
    ctx.strokeStyle = s.color;
    ctx.lineWidth = s.width || 2.2;
    ctx.beginPath();
    s.points.forEach((pt, idx) => {
      const px = pad.l + ((pt.x - minX) / (maxX - minX)) * plotW;
      const py = pad.t + plotH - ((pt.y - minY) / (maxY - minY)) * plotH;
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.stroke();
  }

  let lx = pad.l;
  ctx.font = "11px Inter, sans-serif";
  for (const s of seriesList) {
    ctx.fillStyle = s.color;
    ctx.fillRect(lx, h - 14, 10, 3);
    ctx.fillStyle = "#cbd5e1";
    ctx.fillText(s.label, lx + 14, h - 9);
    lx += 210;
  }
  ctx.fillStyle = "#64748b";
  ctx.fillText(yLabel, 6, 13);
}

function renderConvergenceAndOperators(res) {
  const pts = res.convergence || [];
  drawLineChart(
    "convergence-canvas",
    [
      {
        label: "Текущий отжиг (SA)",
        color: "rgba(56, 189, 248, 0.5)",
        width: 1.5,
        points: pts.map((p) => ({ x: p.elapsed_sec, y: p.current_cost })),
      },
      {
        label: "Глобальный рекорд",
        color: "#10b981",
        width: 2.6,
        points: pts.map((p) => ({ x: p.elapsed_sec, y: p.best_cost })),
      },
    ],
    "Целевая",
  );

  const opWrap = $("operator-bars");
  opWrap.innerHTML = "";
  if (!res.operator_stats.length) {
    opWrap.innerHTML = `<div class="muted">Базовые эвристики (EDD/ATCS/WSPT) работают в 1 проход без адаптивных операторов ALNS.</div>`;
  } else {
    const maxW = Math.max(...res.operator_stats.map((o) => o.weight), 1);
    for (const op of res.operator_stats) {
      const kindRu = op.kind === "destroy" ? "разрушение" : "сборка";
      const labelRu = OPERATOR_RU[op.name] || op.name;
      const row = document.createElement("div");
      row.className = "op-row";
      row.innerHTML = `
        <div class="op-meta">
          <span>[${kindRu}] <strong>${labelRu}</strong></span>
          <span class="mono muted">вес=${op.weight.toFixed(2)} • вызовов=${op.uses} • рекордов=${op.improvements}</span>
        </div>
        <div class="bar-track">
          <div class="bar-fill" style="width:${(op.weight / maxW) * 100}%;background:${op.kind === "destroy" ? "var(--amber)" : "var(--emerald)"}"></div>
        </div>
      `;
      opWrap.appendChild(row);
    }
  }

  const allRows = [
    ...res.baselines,
    {
      method: res.method,
      total_cost: res.kpis.total_cost,
      tardiness_cost: res.kpis.tardiness_cost,
      setup_cost: res.kpis.setup_cost,
      makespan_min: res.kpis.makespan_min,
      late_jobs_count: res.kpis.late_jobs_count,
      on_time_pct: res.kpis.on_time_pct,
      runtime_sec: res.runtime_sec,
    },
  ];
  renderBenchmarkRows(allRows);
}

function renderBenchmarkRows(rows) {
  const tbody = $("benchmark-tbody");
  tbody.innerHTML = "";
  const minCost = Math.min(...rows.map((r) => r.total_cost));
  for (const r of rows) {
    const isWinner = Math.abs(r.total_cost - minCost) < 1e-3;
    const tr = document.createElement("tr");
    if (isWinner) tr.className = "winner";
    tr.innerHTML = `
      <td class="mono"><strong>${String(r.method).toUpperCase()}</strong> ${isWinner ? '<span class="pill pill-emerald">ЛУЧШИЙ</span>' : ""}</td>
      <td class="mono"><strong>${fmtCost(r.total_cost)}</strong></td>
      <td class="mono">${fmtCost(r.tardiness_cost)}</td>
      <td class="mono">${fmtCost(r.setup_cost)}</td>
      <td class="mono">${fmtDuration(r.makespan_min)}</td>
      <td class="mono">${r.late_jobs_count}</td>
      <td class="mono">${r.on_time_pct.toFixed(1)}%</td>
      <td class="mono">${r.runtime_sec.toFixed(3)}с</td>
    `;
    tbody.appendChild(tr);
  }
}

function renderNeuralRadar(res) {
  const tbody = $("neural-radar-tbody");
  tbody.innerHTML = "";
  const sorted = [...(res.neural_predictions || [])].sort(
    (a, b) => b.delay_risk - a.delay_risk,
  );
  for (const np of sorted.slice(0, 35)) {
    const pct = np.delay_risk * 100;
    const badge =
      pct >= 60
        ? `<span class="pill pill-rose">ВЫСОКИЙ РИСК</span>`
        : pct >= 30
          ? `<span class="pill pill-amber">СРЕДНИЙ</span>`
          : `<span class="pill pill-emerald">В ЗЕЛЁНОЙ ЗОНЕ</span>`;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="mono"><strong>${np.job_id}</strong></td>
      <td class="mono">${np.priority_score.toFixed(4)}</td>
      <td class="mono">${pct.toFixed(1)}%</td>
      <td>${badge}</td>
    `;
    tbody.appendChild(tr);
  }
}

function renderEditorTable() {
  const ds = state.activeDataset;
  const wrap = $("editor-table-wrap");
  if (!ds) {
    wrap.innerHTML = "";
    return;
  }

  const schemas = {
    jobs: {
      rows: ds.jobs,
      cols: [
        ["id", "Код", "text"],
        ["sku", "Продукт / SKU", "text"],
        ["family", "Семейство", "text"],
        ["quantity", "Объём", "number"],
        ["base_duration_min", "Длит. (мин)", "number"],
        ["release_min", "Доступен с (мин)", "number"],
        ["due_min", "Дедлайн (мин)", "number"],
        ["priority_weight", "Вес/штраф", "number"],
        ["allowed_machines", "Линии", "csv"],
        ["predecessor_ids", "Предшеств.", "csv"],
      ],
    },
    machines: {
      rows: ds.machines,
      cols: [
        ["id", "ID", "text"],
        ["name", "Название линии", "text"],
        ["speed_factor", "Скорость", "number"],
        ["hourly_cost", "Ставка/час", "number"],
        ["overtime_threshold_min", "Порог сверхурочн.", "number"],
        ["initial_family", "Нач. семейство", "text"],
        ["maintenance_start_min", "ТО старт (мин)", "nullable_number"],
        ["maintenance_end_min", "ТО конец (мин)", "nullable_number"],
      ],
    },
    setups: {
      rows: ds.setup_rules,
      cols: [
        ["from_family", "С семейства", "text"],
        ["to_family", "На семейство", "text"],
        ["setup_min", "Переналадка (мин)", "number"],
        ["setup_cost", "Стоимость", "number"],
      ],
    },
    materials: {
      rows: ds.materials,
      cols: [
        ["id", "ID сырья", "text"],
        ["name", "Название", "text"],
        ["initial_stock", "Нач. остаток", "number"],
        ["replenishment_min", "Приход в (мин)", "nullable_number"],
        ["replenishment_qty", "Объём прихода", "number"],
      ],
    },
  };

  const cfg = schemas[state.activeSubtab];
  const tbl = document.createElement("table");
  tbl.className = "data-table";
  const thead = document.createElement("thead");
  thead.innerHTML = `<tr>${cfg.cols.map((c) => `<th>${c[1]}</th>`).join("")}<th></th></tr>`;
  tbl.appendChild(thead);

  const tbody = document.createElement("tbody");
  cfg.rows.forEach((rowObj, rIdx) => {
    const tr = document.createElement("tr");
    for (const [key, , kind] of cfg.cols) {
      const td = document.createElement("td");
      const inp = document.createElement("input");
      inp.className = "cell-edit";
      const raw = rowObj[key];
      inp.value = kind === "csv" ? (raw || []).join(",") : (raw ?? "");
      inp.addEventListener("change", () => {
        if (kind === "number") rowObj[key] = parseFloat(inp.value) || 0;
        else if (kind === "nullable_number")
          rowObj[key] = inp.value.trim() === "" ? null : parseFloat(inp.value);
        else if (kind === "csv")
          rowObj[key] = inp.value
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean);
        else rowObj[key] = inp.value.trim();
      });
      td.appendChild(inp);
      tr.appendChild(td);
    }
    const tdDel = document.createElement("td");
    const delBtn = document.createElement("button");
    delBtn.className = "btn btn-ghost small";
    delBtn.textContent = "×";
    delBtn.title = "Удалить строку";
    delBtn.onclick = () => {
      cfg.rows.splice(rIdx, 1);
      renderEditorTable();
    };
    tdDel.appendChild(delBtn);
    tr.appendChild(tdDel);
    tbody.appendChild(tr);
  });

  tbl.appendChild(tbody);
  wrap.innerHTML = "";
  wrap.appendChild(tbl);
}

function applyResult(res) {
  state.activeResult = res;
  $("btn-export-xlsx").disabled = false;
  renderKPIs(res);
  renderGantt(res);
  renderMachineCards(res);
  renderOperationsTable(res);
  renderConvergenceAndOperators(res);
  renderNeuralRadar(res);
}

async function runOptimization({ switchToGantt = false } = {}) {
  if (!state.activeDataset) return;
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }

  const btn = $("btn-run");
  btn.disabled = true;
  $("btn-run-label").textContent = "Расчёт...";
  $("status-strip").classList.remove("hidden");
  state.liveConvergence = [];

  const payload = {
    dataset_id: state.activeDataset.id,
    method: $("method-select").value,
    time_limit_sec: parseFloat($("time-limit").value),
    workers: parseInt($("workers-select").value, 10),
    seed: 42,
    compare_baselines: true,
  };

  try {
    const startInfo = await apiFetch("/api/optimize/async", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    const es = new EventSource(startInfo.stream_url);
    state.eventSource = es;

    es.addEventListener("progress", (ev) => {
      const pt = JSON.parse(ev.data);
      state.liveConvergence.push(pt);
      $("live-iter").textContent = String(pt.iteration);
      $("live-best").textContent = fmtCost(pt.best_cost);
      $("live-temp").textContent = pt.temperature.toFixed(1);
      drawLineChart(
        "convergence-canvas",
        [
          {
            label: "Текущий отжиг (SA)",
            color: "rgba(56, 189, 248, 0.5)",
            width: 1.5,
            points: state.liveConvergence.map((p) => ({
              x: p.elapsed_sec,
              y: p.current_cost,
            })),
          },
          {
            label: "Глобальный рекорд",
            color: "#10b981",
            width: 2.6,
            points: state.liveConvergence.map((p) => ({
              x: p.elapsed_sec,
              y: p.best_cost,
            })),
          },
        ],
        "Целевая",
      );
    });

    es.addEventListener("completed", (ev) => {
      const res = JSON.parse(ev.data);
      es.close();
      state.eventSource = null;
      btn.disabled = false;
      $("btn-run-label").textContent = "Упаковать план";
      $("status-strip").classList.add("hidden");
      applyResult(res);
      if (switchToGantt) switchTab("gantt");
      toast(
        `Упаковано ${res.operations.length} операций за ${res.runtime_sec}с (${
          res.improvement_vs_edd_pct >= 0 ? "-" : "+"
        }${Math.abs(res.improvement_vs_edd_pct)}% vs EDD)`,
      );
    });

    es.addEventListener("error", (ev) => {
      let msg = "Ошибка потока оптимизации";
      try {
        if (ev.data) msg = JSON.parse(ev.data).message || msg;
      } catch {
        /* ignore */
      }
      es.close();
      state.eventSource = null;
      btn.disabled = false;
      $("btn-run-label").textContent = "Упаковать план";
      $("status-strip").classList.add("hidden");
      toast(msg, "err");
    });
  } catch (err) {
    btn.disabled = false;
    $("btn-run-label").textContent = "Упаковать план";
    $("status-strip").classList.add("hidden");
    toast(err.message, "err");
  }
}

async function openImportMapper(file) {
  if (!file) return;
  if (file.name.toLowerCase().endsWith(".json")) {
    const form = new FormData();
    form.append("file", file);
    try {
      const saved = await apiFetch("/api/datasets/upload", {
        method: "POST",
        body: form,
      });
      await loadDatasets(saved.id);
      toast(`Загружен JSON «${saved.name}»`);
      await runOptimization({ switchToGantt: true });
    } catch (err) {
      toast(err.message, "err");
    }
    return;
  }

  const form = new FormData();
  form.append("file", file);
  try {
    const insp = await apiFetch("/api/import/inspect", {
      method: "POST",
      body: form,
    });
    state.pendingImport = { file, inspection: insp, mapping: {} };

    $("map-filename").textContent = insp.filename;
    $("map-ds-name").value = insp.filename.replace(/\.[^.]+$/, "");
    $("map-start-iso").value = insp.detected_start_iso || "";

    const fillSheetSelect = (selId, preferredKeywords, allowEmpty) => {
      const sel = $(selId);
      sel.innerHTML = allowEmpty
        ? `<option value="">— нет листа —</option>`
        : "";
      let matched = allowEmpty ? "" : insp.sheet_names[0];
      for (const name of insp.sheet_names) {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = `${name} (${insp.sheets[name].row_count} строк)`;
        sel.appendChild(opt);
        const low = name.toLowerCase();
        if (preferredKeywords.some((kw) => low.includes(kw))) matched = name;
      }
      sel.value = matched;
    };

    fillSheetSelect(
      "map-jobs-sheet",
      ["job", "order", "заказ", "операц"],
      false,
    );
    fillSheetSelect("map-mach-sheet", ["mach", "line", "лини", "станк"], true);
    fillSheetSelect(
      "map-setup-sheet",
      ["setup", "change", "перенал", "мойк"],
      true,
    );
    fillSheetSelect(
      "map-mat-sheet",
      ["mat", "invent", "сырь", "бом", "bom"],
      true,
    );

    renderMapperJobsColumns();
    $("mapper-modal").classList.remove("hidden");
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderMapperJobsColumns() {
  const ctx = state.pendingImport;
  if (!ctx) return;
  const sheetName = $("map-jobs-sheet").value;
  const sheet = ctx.inspection.sheets[sheetName];
  if (!sheet) return;

  const grid = $("map-columns-grid");
  grid.innerHTML = "";
  const mapping = { ...sheet.auto_mapping };
  ctx.mapping = mapping;

  for (const col of sheet.columns) {
    const row = document.createElement("div");
    row.className = "map-row";
    const lbl = document.createElement("label");
    lbl.className = "muted mono";
    lbl.textContent = col;
    const sel = document.createElement("select");
    sel.className = "ctrl-select small";
    for (const [val, label] of JOB_TARGET_FIELDS) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = label;
      sel.appendChild(opt);
    }
    const guessed = mapping[col];
    sel.value = JOB_TARGET_FIELDS.some(([v]) => v === guessed)
      ? guessed
      : "__ignore__";
    mapping[col] = sel.value;
    sel.addEventListener("change", () => {
      ctx.mapping[col] = sel.value;
    });
    row.appendChild(lbl);
    row.appendChild(sel);
    grid.appendChild(row);
  }

  // Render preview table
  const wrap = $("map-preview-wrap");
  const tbl = document.createElement("table");
  tbl.className = "data-table";
  tbl.innerHTML = `<thead><tr>${sheet.columns.map((c) => `<th>${c}</th>`).join("")}</tr></thead>`;
  const tb = document.createElement("tbody");
  for (const r of sheet.preview_rows) {
    const tr = document.createElement("tr");
    tr.innerHTML = r.map((cell) => `<td class="mono">${cell}</td>`).join("");
    tb.appendChild(tr);
  }
  tbl.appendChild(tb);
  wrap.innerHTML = "";
  wrap.appendChild(tbl);
}

async function commitMappedImport() {
  const ctx = state.pendingImport;
  if (!ctx) return;

  const extraMachRaw = $("map-fallback-machines").value.trim();
  const explicitMachines = extraMachRaw
    ? extraMachRaw
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
    : null;

  const spec = {
    dataset_name: $("map-ds-name").value.trim() || ctx.inspection.filename,
    jobs_sheet: $("map-jobs-sheet").value,
    jobs_mapping: ctx.mapping,
    machines_sheet: $("map-mach-sheet").value || null,
    setups_sheet: $("map-setup-sheet").value || null,
    materials_sheet: $("map-mat-sheet").value || null,
    explicit_machine_ids: explicitMachines,
    default_setup_min: parseFloat($("map-def-setup-min").value) || 0,
    default_setup_cost: 0,
    makespan_per_hour: parseFloat($("map-def-makespan").value) || 0,
    schedule_start_iso: $("map-start-iso").value.trim() || null,
  };

  const form = new FormData();
  form.append("file", ctx.file);
  form.append("spec_json", JSON.stringify(spec));

  try {
    const saved = await apiFetch("/api/import/commit", {
      method: "POST",
      body: form,
    });
    $("mapper-modal").classList.add("hidden");
    state.pendingImport = null;
    await loadDatasets(saved.id);
    toast(
      `Импортировано ${saved.jobs.length} заказов и ${saved.machines.length} линий`,
    );
    await runOptimization({ switchToGantt: true });
  } catch (err) {
    toast(err.message, "err");
  }
}

function wireEvents() {
  $("time-limit").addEventListener("input", (e) => {
    $("time-limit-val").textContent = `${e.target.value}с`;
  });

  $("dataset-select").addEventListener("change", async (e) => {
    if (!e.target.value) return;
    await selectDataset(e.target.value);
    await runOptimization();
  });

  $("btn-delete-dataset").addEventListener("click", async () => {
    if (!state.activeDataset) return;
    try {
      await apiFetch(
        `/api/datasets/${encodeURIComponent(state.activeDataset.id)}`,
        {
          method: "DELETE",
        },
      );
      toast("Проект удалён");
      const hasAny = await loadDatasets();
      if (hasAny) await runOptimization();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-run").addEventListener("click", () =>
    runOptimization({ switchToGantt: true }),
  );

  $("btn-export-xlsx").addEventListener("click", () => {
    if (!state.activeResult) return;
    window.location.href = `/api/runs/${encodeURIComponent(state.activeResult.run_id)}/export.xlsx`;
  });

  $("btn-download-blank").addEventListener("click", () => {
    window.location.href = "/api/templates/blank.xlsx";
  });

  $("btn-download-template").addEventListener("click", () => {
    if (!state.activeDataset) return;
    window.location.href = `/api/datasets/${encodeURIComponent(state.activeDataset.id)}/template.xlsx`;
  });

  $("btn-load-template").addEventListener("click", async () => {
    const tid = $("template-select").value;
    if (!tid) return;
    try {
      const saved = await apiFetch(
        `/api/templates/${encodeURIComponent(tid)}/load`,
        {
          method: "POST",
        },
      );
      await loadDatasets(saved.id);
      toast(`Загружен эталон «${saved.name}»`);
      await runOptimization({ switchToGantt: true });
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-new-empty").addEventListener("click", async () => {
    const blank = {
      name: `Производство ${new Date().toLocaleDateString("ru-RU")}`,
      description: "Пользовательские вводные",
      machines: [
        { id: "ЛИНИЯ-1", name: "Линия 1", speed_factor: 1.0, hourly_cost: 0 },
      ],
      jobs: [
        {
          id: "ЗАК-1",
          sku: "Изделие 1",
          family: "ГРУППА_А",
          quantity: 100,
          base_duration_min: 60,
          release_min: 0,
          due_min: 240,
          priority_weight: 100,
          allowed_machines: ["ЛИНИЯ-1"],
          predecessor_ids: [],
        },
      ],
      setup_rules: [],
      materials: [],
      weights: {
        makespan_per_hour: 0,
        tardiness_multiplier: 1,
        setup_multiplier: 1,
        run_cost_multiplier: 1,
        overtime_multiplier: 1,
        stockout_penalty_per_unit: 5000,
      },
      default_setup_min: 0,
      default_setup_cost: 0,
    };
    try {
      const saved = await apiFetch("/api/datasets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(blank),
      });
      await loadDatasets(saved.id);
      toast("Создан чистый проект — заполните свои строки ниже");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-save-dataset").addEventListener("click", async () => {
    if (!state.activeDataset) return;
    state.activeDataset.name =
      $("ds-name-input").value.trim() || state.activeDataset.name;
    state.activeDataset.schedule_start_iso =
      $("ds-start-iso").value.trim() || null;
    state.activeDataset.weights = {
      makespan_per_hour: parseFloat($("w-makespan").value) || 0,
      tardiness_multiplier: parseFloat($("w-tardiness").value) || 0,
      setup_multiplier: parseFloat($("w-setup").value) || 0,
      run_cost_multiplier: parseFloat($("w-run").value) || 1,
      overtime_multiplier: parseFloat($("w-overtime").value) || 1,
      stockout_penalty_per_unit: parseFloat($("w-stockout").value) || 0,
    };
    try {
      const saved = await apiFetch("/api/datasets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(state.activeDataset),
      });
      await loadDatasets(saved.id);
      toast("Вводные сохранены, запускаю упаковку");
      await runOptimization({ switchToGantt: true });
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-add-row").addEventListener("click", () => {
    const ds = state.activeDataset;
    if (!ds) return;
    if (state.activeSubtab === "jobs") {
      ds.jobs.push({
        id: `ЗАК-${ds.jobs.length + 1}`,
        sku: "Позиция",
        family: ds.jobs[0]?.family || "ГРУППА_А",
        quantity: 100,
        base_duration_min: 45,
        release_min: 0,
        due_min: 300,
        priority_weight: 100,
        allowed_machines: [],
        predecessor_ids: [],
      });
    } else if (state.activeSubtab === "machines") {
      ds.machines.push({
        id: `ЛИНИЯ-${ds.machines.length + 1}`,
        name: `Линия ${ds.machines.length + 1}`,
        speed_factor: 1.0,
        hourly_cost: 0,
        overtime_threshold_min: 480,
        overtime_cost_per_hour: 0,
        available_from_min: 0,
        initial_family: "IDLE",
      });
    } else if (state.activeSubtab === "setups") {
      ds.setup_rules.push({
        from_family: "А",
        to_family: "Б",
        setup_min: 30,
        setup_cost: 0,
      });
    } else {
      ds.materials.push({
        id: `СЫРЬЁ-${ds.materials.length + 1}`,
        name: "Материал",
        initial_stock: 100,
        replenishment_min: null,
        replenishment_qty: 0,
      });
    }
    renderEditorTable();
  });

  $("file-upload-input").addEventListener("change", (e) => {
    openImportMapper(e.target.files[0]);
    e.target.value = "";
  });
  $("dropzone-file-input").addEventListener("change", (e) => {
    openImportMapper(e.target.files[0]);
    e.target.value = "";
  });
  $("map-jobs-sheet").addEventListener("change", renderMapperJobsColumns);
  $("btn-close-mapper").addEventListener("click", () =>
    $("mapper-modal").classList.add("hidden"),
  );
  $("btn-commit-map").addEventListener("click", commitMappedImport);

  $("btn-open-paste").addEventListener("click", () =>
    $("paste-modal").classList.remove("hidden"),
  );
  $("btn-close-paste").addEventListener("click", () =>
    $("paste-modal").classList.add("hidden"),
  );
  $("btn-paste-submit").addEventListener("click", async () => {
    const raw = $("paste-textarea").value.trim();
    const name = $("paste-name").value.trim() || null;
    if (!raw) {
      toast("Вставьте строки таблицы с заголовками", "err");
      return;
    }
    try {
      const saved = await apiFetch("/api/datasets/paste", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ raw_text: raw, name }),
      });
      $("paste-modal").classList.add("hidden");
      await loadDatasets(saved.id);
      toast(`Импортировано ${saved.jobs.length} заказов`);
      await runOptimization({ switchToGantt: true });
    } catch (err) {
      toast(err.message, "err");
    }
  });

  const dz = $("dropzone");
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    openImportMapper(e.dataTransfer.files[0]);
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll(".subtab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document
        .querySelectorAll(".subtab-btn")
        .forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.activeSubtab = btn.dataset.subtab;
      renderEditorTable();
    });
  });

  $("gantt-zoom").addEventListener(
    "input",
    () => state.activeResult && renderGantt(state.activeResult),
  );
  $("gantt-family-filter").addEventListener(
    "change",
    () => state.activeResult && renderGantt(state.activeResult),
  );
  $("ops-search").addEventListener(
    "input",
    () => state.activeResult && renderOperationsTable(state.activeResult),
  );

  $("btn-run-benchmark").addEventListener("click", async () => {
    if (!state.activeDataset) return;
    const btn = $("btn-run-benchmark");
    btn.disabled = true;
    btn.textContent = "Прогоняю 7 движков...";
    try {
      const data = await apiFetch(
        `/api/benchmark/${encodeURIComponent(state.activeDataset.id)}?time_limit_sec=1.5`,
        { method: "POST" },
      );
      renderBenchmarkRows(data.results);
      toast("Бенчмарк всех 7 алгоритмов завершён");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "Прогнать все 7 методов";
    }
  });

  $("btn-train-neural").addEventListener("click", async () => {
    const btn = $("btn-train-neural");
    btn.disabled = true;
    btn.textContent = "Обучение нейросети...";
    try {
      const res = await apiFetch("/api/neural/train", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          num_instances: 16,
          epochs: 70,
          include_stored_datasets: true,
        }),
      });
      await loadNeuralStatus();
      drawLineChart(
        "neural-loss-canvas",
        [
          {
            label: "Потери AdamW (MSE + BCE)",
            color: "#a78bfa",
            width: 2.3,
            points: res.loss_history.map((l, idx) => ({ x: idx + 1, y: l })),
          },
        ],
        "Loss",
      );
      toast(
        `Нейросеть дообучена: val_loss=${res.val_loss}, прирост vs EDD=${res.uplift_vs_edd_pct}%`,
      );
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "Дообучить на моих данных";
    }
  });
}

(async function init() {
  wireEvents();
  try {
    await loadTemplates();
    await loadNeuralStatus();
    const hasDatasets = await loadDatasets();
    if (hasDatasets) {
      await runOptimization();
    }
  } catch (err) {
    toast(`Ошибка запуска: ${err.message}`, "err");
  }
})();
