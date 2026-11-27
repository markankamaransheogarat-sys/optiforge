/* OptiForge — Облачный интерфейс планирования и нейро-эвристик */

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
  avg_incoming_setup: "Средняя длительность мойки",
  family_cluster_share: "Размер кластера семейства",
  due_window_contention: "Конкуренция к дедлайну",
  material_tightness: "Напряжённость по сырью",
  release_delay_ratio: "Задержка поступления",
  tardiness_setup_ratio: "Баланс штраф / переналадка",
  global_load_factor: "Общая загрузка завода",
};

const OPERATOR_RU = {
  worst_cost: "Снять самые дорогие заказы",
  shaw_related: "Снять похожие (Shaw-кластер)",
  bottleneck_block: "Разгрузить узкую линию",
  random_destroy: "Случайная перетряска",
  best_insertion: "Лучшая вставка по цене",
  regret_2: "Regret-2 (защита от потерь)",
  family_cluster: "Склейка по семействам (без моек)",
  neural_guided: "Нейро-направленная вставка",
};

const state = {
  datasets: [],
  activeDataset: null,
  activeResult: null,
  liveConvergence: [],
  activeSubtab: "jobs",
  eventSource: null,
};

const $ = (id) => document.getElementById(id);

function toast(msg, kind = "ok") {
  const wrap = $("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

function fmtMoney(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${Math.round(Number(v)).toLocaleString("ru-RU")} ₽`;
}

function fmtMin(m) {
  if (m === null || m === undefined) return "—";
  const hrs = (m / 60).toFixed(1);
  return `${Math.round(m)} мин (${hrs} ч)`;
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
      /* ignore parse failure */
    }
    throw new Error(errText);
  }
  return res.json();
}

async function loadDatasets(selectId = null) {
  state.datasets = await apiFetch("/api/datasets");
  const sel = $("dataset-select");
  sel.innerHTML = "";
  for (const ds of state.datasets) {
    const opt = document.createElement("option");
    opt.value = ds.id;
    opt.textContent = `${ds.name} (${ds.job_count} зак. • ${ds.machine_count} лин.)`;
    sel.appendChild(opt);
  }
  const targetId = selectId || (state.datasets[0] && state.datasets[0].id);
  if (targetId) {
    sel.value = targetId;
    await selectDataset(targetId);
  }
}

async function selectDataset(datasetId) {
  state.activeDataset = await apiFetch(
    `/api/datasets/${encodeURIComponent(datasetId)}`,
  );
  syncWeightsInputs();
  renderEditorTable();
}

function syncWeightsInputs() {
  const w = state.activeDataset?.weights;
  if (!w) return;
  $("w-makespan").value = w.makespan_per_hour;
  $("w-tardiness").value = w.tardiness_multiplier;
  $("w-setup").value = w.setup_multiplier;
  $("w-run").value = w.run_cost_multiplier;
  $("w-overtime").value = w.overtime_multiplier;
  $("w-stockout").value = w.stockout_penalty_per_unit;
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
  $("kpi-total-cost").textContent = fmtMoney(k.total_cost);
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

  $("kpi-setup").textContent = fmtMin(k.total_setup_min);
  $("kpi-setup-cost").textContent = `Затраты: ${fmtMoney(k.setup_cost)}`;

  $("kpi-makespan").textContent = fmtMin(k.makespan_min);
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

  const fMap = familyColorMap(ops);
  const famSel = $("gantt-family-filter");
  const prevFam = famSel.value || "ALL";
  famSel.innerHTML = `<option value="ALL">Все семейства продукции</option>`;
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
    tick.textContent = `${Math.round(t)}м`;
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
      mEl.title = `Плановое ТО: ${mSpec.maintenance_start_min}–${mSpec.maintenance_end_min} мин`;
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
      jEl.addEventListener("mouseenter", (e) => showGanttTooltip(e, op));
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

function showGanttTooltip(e, op) {
  const tip = $("gantt-tooltip");
  tip.innerHTML = `
    <div class="mono" style="font-weight:700;margin-bottom:4px;">${op.job_id} • ${op.sku}</div>
    <div class="muted">Семейство: <strong style="color:#f1f5f9">${op.family}</strong> (после ${op.prev_family})</div>
    <div class="mono" style="margin-top:6px;">
      Переналадка: ${op.setup_min} мин (${fmtMoney(op.setup_cost)})<br/>
      Работа: ${op.start_min} → ${op.end_min} мин (${op.duration_min}м)<br/>
      Дедлайн: ${op.due_min} мин • Опозд.: <span style="color:${op.tardiness_min > 0 ? "#f43f5e" : "#10b981"}">${op.tardiness_min} мин</span><br/>
      Риск нейросети: ${(op.neural_risk * 100).toFixed(1)}%
    </div>
  `;
  tip.classList.remove("hidden");
  moveGanttTooltip(e);
}

function moveGanttTooltip(e) {
  const tip = $("gantt-tooltip");
  tip.style.left = `${Math.min(e.clientX + 14, window.innerWidth - 295)}px`;
  tip.style.top = `${Math.min(e.clientY + 14, window.innerHeight - 170)}px`;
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
        <span>Мойки: ${ms.setup_min}м (${fmtMoney(ms.setup_cost)})</span>
        <span>Работа: ${fmtMoney(ms.run_cost)}</span>
        <span>Опозд.: ${fmtMoney(ms.tardiness_cost)}</span>
      </div>
    `;
    wrap.appendChild(card);
  }
}

function renderOperationsTable(res) {
  const query = ($("ops-search").value || "").trim().toLowerCase();
  const tbody = $("ops-tbody");
  tbody.innerHTML = "";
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
      <td class="mono">${op.start_min}–${op.end_min}м</td>
      <td class="mono">${op.due_min}м</td>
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
    "₽",
  );

  const opWrap = $("operator-bars");
  opWrap.innerHTML = "";
  if (!res.operator_stats.length) {
    opWrap.innerHTML = `<div class="muted">Базовые правила диспетчеризации работают в 1 проход без адаптивных операторов.</div>`;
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
      <td class="mono"><strong>${fmtMoney(r.total_cost)}</strong></td>
      <td class="mono">${fmtMoney(r.tardiness_cost)}</td>
      <td class="mono">${fmtMoney(r.setup_cost)}</td>
      <td class="mono">${fmtMin(r.makespan_min)}</td>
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
        ["priority_weight", "Штраф ₽/ч", "number"],
        ["allowed_machines", "Допустимые линии", "csv"],
      ],
    },
    machines: {
      rows: ds.machines,
      cols: [
        ["id", "ID", "text"],
        ["name", "Название линии", "text"],
        ["speed_factor", "Скорость", "number"],
        ["hourly_cost", "₽/час", "number"],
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
        ["setup_min", "Мойка (мин)", "number"],
        ["setup_cost", "Цена мойки (₽)", "number"],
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

async function runOptimization() {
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
      $("live-best").textContent = fmtMoney(pt.best_cost);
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
        "₽",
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
      toast(
        `Упаковано ${res.operations.length} заказов за ${res.runtime_sec}с (${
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

async function handleFileUpload(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  try {
    const saved = await apiFetch("/api/datasets/upload", {
      method: "POST",
      body: form,
    });
    await loadDatasets(saved.id);
    toast(
      `Загружен файл «${saved.name}» (${saved.jobs.length} заказов, ${saved.machines.length} линий)`,
    );
    await runOptimization();
  } catch (err) {
    toast(err.message, "err");
  }
}

function wireEvents() {
  $("time-limit").addEventListener("input", (e) => {
    $("time-limit-val").textContent = `${e.target.value}с`;
  });

  $("dataset-select").addEventListener("change", async (e) => {
    await selectDataset(e.target.value);
    await runOptimization();
  });

  $("btn-run").addEventListener("click", runOptimization);

  $("btn-export-xlsx").addEventListener("click", () => {
    if (!state.activeResult) return;
    window.location.href = `/api/runs/${encodeURIComponent(state.activeResult.run_id)}/export.xlsx`;
  });

  $("btn-download-template").addEventListener("click", () => {
    if (!state.activeDataset) return;
    window.location.href = `/api/datasets/${encodeURIComponent(state.activeDataset.id)}/template.xlsx`;
  });

  $("btn-save-dataset").addEventListener("click", async () => {
    if (!state.activeDataset) return;
    state.activeDataset.weights = {
      makespan_per_hour: parseFloat($("w-makespan").value) || 0,
      tardiness_multiplier: parseFloat($("w-tardiness").value) || 0,
      setup_multiplier: parseFloat($("w-setup").value) || 0,
      run_cost_multiplier: parseFloat($("w-run").value) || 0,
      overtime_multiplier: parseFloat($("w-overtime").value) || 0,
      stockout_penalty_per_unit: parseFloat($("w-stockout").value) || 0,
    };
    try {
      const saved = await apiFetch("/api/datasets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(state.activeDataset),
      });
      await loadDatasets(saved.id);
      toast("Изменения сохранены, запускаю перерасчёт");
      await runOptimization();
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
        sku: "Новый продукт",
        family: ds.jobs[0]?.family || "ОБЩЕЕ",
        quantity: 300,
        base_duration_min: 45,
        release_min: 0,
        due_min: 300,
        priority_weight: 15000,
        allowed_machines: [],
      });
    } else if (state.activeSubtab === "machines") {
      ds.machines.push({
        id: `ЛИНИЯ-${ds.machines.length + 1}`,
        name: `Линия ${ds.machines.length + 1}`,
        speed_factor: 1.0,
        hourly_cost: 12000,
        overtime_threshold_min: 480,
        overtime_cost_per_hour: 22000,
        available_from_min: 0,
        initial_family: "IDLE",
      });
    } else if (state.activeSubtab === "setups") {
      ds.setup_rules.push({
        from_family: "А",
        to_family: "Б",
        setup_min: 30,
        setup_cost: 9000,
      });
    } else {
      ds.materials.push({
        id: `СЫРЬЁ-${ds.materials.length + 1}`,
        name: "Новое сырьё",
        initial_stock: 500,
        replenishment_min: null,
        replenishment_qty: 0,
      });
    }
    renderEditorTable();
  });

  $("file-upload-input").addEventListener("change", (e) => {
    handleFileUpload(e.target.files[0]);
    e.target.value = "";
  });

  // Модалка вставки из Excel
  $("btn-open-paste").addEventListener("click", () =>
    $("paste-modal").classList.remove("hidden"),
  );
  $("btn-close-paste").addEventListener("click", () =>
    $("paste-modal").classList.add("hidden"),
  );
  $("btn-paste-demo").addEventListener("click", () => {
    $("paste-name").value = "Мой завод (из Excel)";
    $("paste-textarea").value = [
      "код\tтовар\tсемейство\tдлительность\tдедлайн\tприоритет\tлинии",
      "З-101\tКефир 2.5%\tМОЛОКО\t45\t180\t28000\tЛИНИЯ-1,ЛИНИЯ-2",
      "З-102\tСметана 20%\tМОЛОКО\t35\t150\t22000\tЛИНИЯ-1,ЛИНИЯ-2",
      "З-103\tЙогурт Клубника\tЯГОДЫ\t60\t210\t19000\tЛИНИЯ-2,ЛИНИЯ-3",
      "З-104\tМусс Шоколадный\tШОКОЛАД\t55\t160\t35000\tЛИНИЯ-3",
      "З-105\tПудинг Ваниль\tМОЛОКО\t40\t240\t16000\t",
      "З-106\tСмузи Малина\tЯГОДЫ\t50\t190\t24000\t",
    ].join("\n");
  });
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
      toast(`Импортировано ${saved.jobs.length} заказов из буфера обмена`);
      await runOptimization();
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
    handleFileUpload(e.dataTransfer.files[0]);
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document
        .querySelectorAll(".tab-btn")
        .forEach((b) => b.classList.remove("active"));
      document
        .querySelectorAll(".tab-panel")
        .forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
    });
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
    btn.textContent = "Прогоняю 6 движков...";
    try {
      const data = await apiFetch(
        `/api/benchmark/${encodeURIComponent(state.activeDataset.id)}?time_limit_sec=1.2`,
        { method: "POST" },
      );
      renderBenchmarkRows(data.results);
      toast("Сравнение всех 6 алгоритмов завершено");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "Прогнать все 6 алгоритмов";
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
      btn.textContent = "Дообучить нейросеть";
    }
  });
}

(async function init() {
  wireEvents();
  try {
    await loadDatasets();
    await loadNeuralStatus();
    await runOptimization();
  } catch (err) {
    toast(`Ошибка запуска: ${err.message}`, "err");
  }
})();
