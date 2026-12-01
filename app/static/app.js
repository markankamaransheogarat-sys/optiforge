/* OptiForge Enterprise EPM/APS — OLAP, OLTP Connectors, D01.01 Logs, Gantt & Neuro-ALNS */

const PALETTE = [
  "#2563eb",
  "#059669",
  "#7c3aed",
  "#db2777",
  "#0891b2",
  "#65a30d",
  "#ea580c",
  "#4f46e5",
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

const STATUS_RU = {
  OPTIMAL: "ОПТИМАЛЬНО",
  FEASIBLE: "ДОПУСТИМО",
  INFEASIBLE: "НЕСОВМЕСТИМО",
  OK: "ОК",
  ERROR: "ОШИБКА",
  WARN: "ВНИМАНИЕ",
  CRITICAL: "КРИТИЧНО",
  PASS: "ПРОЙДЕНО",
  FAIL: "ОШИБКА",
  IDLE: "ОЖИДАНИЕ",
  COMPLETED: "ЗАВЕРШЕНО",
  FAILED: "ОШИБКА",
  QUEUED: "В ОЧЕРЕДИ",
  RUNNING: "ВЫПОЛНЯЕТСЯ",
};

const VAR_TYPE_RU = {
  continuous: "Дробн.",
  integer: "Целое",
  binary: "Да/Нет (0/1)",
};

const BOUND_STATUS_RU = {
  INTERIOR: "Внутри диап.",
  AT_LOWER: "На минимуме",
  AT_UPPER: "На максимуме",
  FIXED: "Зафиксировано",
};

const WORKFLOW_RU = {
  DRAFT: "ЧЕРНОВИК",
  IN_REVIEW: "НА СОГЛАСОВАНИИ",
  APPROVED: "УТВЕРЖДЕНО",
  LOCKED: "ЗАБЛОКИРОВАНО 🔒",
};

const DOMAIN_RU = {
  fpa: "FP&A / Кэш",
  rail_fleet: "ЖД и Логистика",
  hr_wfm: "Персонал (HR)",
  sales_sop: "Продажи / S&OP",
  banking: "Казначейство / Банк",
  logistics: "Агрологистика",
  general: "Универсальная",
};

const METHOD_RU = {
  neuro_alns: "Нейро-ALNS",
  alns: "ALNS + Отжиг",
  atcs: "ATCS (приоритет)",
  min_setup: "Мин. переналадки",
  wspt: "WSPT (вес/время)",
  edd: "EDD (по сроку)",
  spt: "SPT (короткие)",
};

function ruMap(dict, key) {
  return dict[key] || dict[String(key || "").toUpperCase()] || key || "—";
}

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
  ["bom_items", "Рецептура BOM (ID:кол-во, ...)"],
];

const state = {
  datasets: [],
  templates: [],
  universalTemplates: [],
  universalLastResult: null,
  universalModel: {
    id: null,
    domain_category: "general",
    version_tag: "План",
    name: "Новая бизнес-модель",
    sense: "maximize",
    variables: [
      {
        id: "X1",
        name: "Продукт / Направление 1",
        var_type: "continuous",
        unit: "ед.",
        lower_bound: 0,
        upper_bound: 100,
        obj_coeff: 10,
        quad_coeff: 0,
      },
    ],
    constraints: [
      {
        id: "LIM_1",
        name: "Общий лимит ресурса",
        operator: "<=",
        rhs: 80,
        coefficients: { X1: 1 },
      },
    ],
  },
  activeDataset: null,
  activeResult: null,
  multicube: null,
  liveConvergence: [],
  activeSubtab: "jobs",
  eventSource: null,
  pendingImport: null,
};

const $ = (id) => document.getElementById(id);

function esc(val) {
  return String(val ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[ch],
  );
}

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
  if (!anchorIso) return `${Math.round(offsetMin)}м`;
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
  return `${Math.round(m)} мин (${(m / 60).toFixed(1)} ч)`;
}

function switchSheet(sheetName) {
  document
    .querySelectorAll(".wb-tab")
    .forEach((b) => b.classList.remove("active"));
  document
    .querySelectorAll(".sheet-panel")
    .forEach((p) => p.classList.remove("active"));
  const btn = document.querySelector(`.wb-tab[data-sheet="${sheetName}"]`);
  const panel = $(`sheet-${sheetName}`);
  if (btn && panel) {
    btn.classList.add("active");
    panel.classList.add("active");
  }
  if (sheetName === "cockpit") {
    loadCockpit();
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
  const token = localStorage.getItem("optiforge_api_token") || "";
  const ws = localStorage.getItem("optiforge_workspace_id") || "default";
  const mergedHeaders = { ...(options.headers || {}) };
  if (token && !mergedHeaders.Authorization) {
    mergedHeaders.Authorization = `Bearer ${token}`;
  }
  if (!mergedHeaders["X-Workspace-Id"]) {
    mergedHeaders["X-Workspace-Id"] = ws;
  }
  const res = await fetch(url, { ...options, headers: mergedHeaders });
  if (!res.ok) {
    let errText = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (Array.isArray(data.detail)) {
        errText = data.detail
          .map((d) => {
            const field = Array.isArray(d.loc) ? d.loc[d.loc.length - 1] : "";
            return field ? `${field}: ${d.msg}` : d.msg;
          })
          .join("; ");
      } else {
        errText = data.message || data.detail || errText;
      }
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
    opt.textContent = t.name;
    sel.appendChild(opt);
  }
}

async function loadScriptLogs() {
  const logs = await apiFetch("/api/scripts/logs?limit=50");
  const tbody = $("script-logs-tbody");
  tbody.innerHTML = "";
  if (!logs.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:18px;">Журнал пока пуст — импортируйте таблицу или запустите расчёт.</td></tr>`;
    return;
  }
  for (const log of logs) {
    const tr = document.createElement("tr");
    tr.className = "log-row-clickable";
    const dtStr = new Date(log.created_at).toLocaleString("ru-RU");
    const statusBadge =
      log.status === "OK"
        ? `<span class="tag tag-ok">ОК</span>`
        : `<span class="tag tag-err">ОШИБКА</span>`;
    const errCell =
      log.error_count > 0
        ? `<span class="tag tag-err">${log.error_count}</span>`
        : `<span class="mono muted">0</span>`;
    tr.innerHTML = `
      <td><strong>${esc(log.script_name)}</strong><div class="muted">${esc(log.summary || "")}</div></td>
      <td class="mono">${dtStr}</td>
      <td class="mono">${esc(log.username)}</td>
      <td>${statusBadge}</td>
      <td class="mono">${Number(log.duration_sec).toFixed(2)}</td>
      <td class="mono">${log.rows_processed}</td>
      <td>${errCell}</td>
    `;
    tr.addEventListener("click", () =>
      loadLogErrors(log.log_id, log.script_name),
    );
    tbody.appendChild(tr);
  }
}

async function loadLogErrors(logId, scriptName) {
  const box = $("import-errors-box");
  try {
    const errs = await apiFetch(
      `/api/scripts/logs/${encodeURIComponent(logId)}/errors`,
    );
    if (!errs.length) {
      box.innerHTML = `<div class="muted" style="padding:12px;">Скрипт <strong>${esc(scriptName)}</strong> выполнен без ошибок.</div>`;
      return;
    }
    box.innerHTML = errs
      .map(
        (e) => `
      <div class="error-item">
        <div><strong>${esc(e.source_name || "Импорт")}</strong> ${e.row_num ? `(строка ${e.row_num})` : ""}</div>
        <div style="color:var(--err-text);margin-top:2px;">${esc(e.message)}</div>
        ${e.raw_value ? `<div class="mono muted" style="font-size:11px;margin-top:2px;white-space:normal;">${esc(e.raw_value)}</div>` : ""}
      </div>
    `,
      )
      .join("");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadDatasets(selectId = null) {
  state.datasets = await apiFetch("/api/datasets");
  const sel = $("dataset-select");
  sel.innerHTML = "";

  if (!state.datasets.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "— Нет загруженных моделей —";
    sel.appendChild(opt);
    state.activeDataset = null;
    $("active-model-title").textContent =
      "Рабочее пространство (модель не выбрана)";
    $("active-model-sub").textContent =
      "Загрузите таблицы вашего производства или создайте модель с нуля";
    $("btn-run").disabled = true;
    $("btn-delete-dataset").disabled = true;
    $("project-editor-area").classList.add("hidden");
    $("no-project-placeholder").classList.remove("hidden");
    $("flowchart-canvas").innerHTML =
      `<div class="empty-msg">Загрузите таблицы или выберите модель для построения блок-схемы.</div>`;
    return false;
  }

  for (const ds of state.datasets) {
    const opt = document.createElement("option");
    opt.value = ds.id;
    opt.textContent = `${ds.name} (${ds.job_count} оп. • ${ds.machine_count} лин.)`;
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
  $("active-model-title").textContent = state.activeDataset.name;
  $("active-model-sub").textContent =
    state.activeDataset.description || "Пользовательская модель планирования";
  $("btn-run").disabled = false;
  $("btn-delete-dataset").disabled = false;
  $("project-editor-area").classList.remove("hidden");
  $("no-project-placeholder").classList.add("hidden");
  syncProjectInputs();
  renderEditorTable();
  await loadMultiCube();
}

async function loadMultiCube(runId = null, compareRunId = null) {
  if (!state.activeDataset) return;
  const params = new URLSearchParams();
  if (runId) params.set("run_id", runId);
  if (compareRunId) params.set("compare_run_id", compareRunId);
  const qs = params.toString() ? `?${params.toString()}` : "";
  const mc = await apiFetch(
    `/api/olap/${encodeURIComponent(state.activeDataset.id)}/multicube${qs}`,
  );
  state.multicube = mc;
  renderFlowchart(mc.flowchart);
  renderMaterialLedger(mc.material_balance || []);
  populateVersionSelectors(mc.dimensions?.DIM_VERSIONS?.items || []);
  renderVersionDelta(mc.version_delta);
  if (typeof window.renderOlapFormulas === "function") {
    window.renderOlapFormulas(mc.calculated_metrics || []);
  }
}

function renderFlowchart(fc) {
  const wrap = $("flowchart-canvas");
  if (!fc) {
    wrap.innerHTML = `<div class="empty-msg">Нет данных для блок-схемы.</div>`;
    return;
  }
  const blocks = [];
  blocks.push(`
    <div class="flow-node">
      <strong>1. Вводные таблицы (OLAP/OLTP)</strong>
      <div class="mono muted">Заказов: ${fc.inputs.jobs_count}</div>
      <div class="mono muted">Линий: ${fc.inputs.machines_count}</div>
      <div class="mono muted">Правил моек: ${fc.inputs.setup_rules_count}</div>
      <div class="mono muted">Материалов BOM: ${fc.inputs.materials_count}</div>
    </div>
  `);

  for (const st of fc.stages) {
    blocks.push(`<div class="flow-arrow">→</div>`);
    const lateBadge =
      st.late_count > 0
        ? `<span class="tag tag-err">Опозданий: ${st.late_count}</span>`
        : fc.has_run
          ? `<span class="tag tag-ok">В срок</span>`
          : `<span class="tag tag-neutral">Ожидание расчёта</span>`;
    blocks.push(`
      <div class="flow-node">
        <strong>${esc(st.label)}</strong>
        <div class="mono muted">Операций: ${st.job_count}</div>
        <div class="mono muted" style="white-space:normal;">Линии: ${st.machines.slice(0, 4).map(esc).join(", ")}${st.machines.length > 4 ? ` +${st.machines.length - 4}` : ""}</div>
        <div>${lateBadge}</div>
      </div>
    `);
  }

  blocks.push(`<div class="flow-arrow">→</div>`);
  blocks.push(`
    <div class="flow-node engine">
      <strong>Ядро оптимизации</strong>
      <div class="muted">ATCS + ALNS + SA + NeuroSchedule</div>
      <div class="mono">${fc.run_summary ? fc.run_summary.method : "Готово к запуску"}</div>
    </div>
  `);

  blocks.push(`<div class="flow-arrow">→</div>`);
  blocks.push(`
    <div class="flow-node output">
      <strong>Результат и Аудит</strong>
      ${
        fc.run_summary
          ? `<div class="mono">Издержки: <strong>${fmtCost(fc.run_summary.total_cost)}</strong></div>
             <div class="mono">OTIF: ${fc.run_summary.on_time_pct}% • Загр: ${fc.run_summary.utilization_pct}%</div>
             <div>${fc.run_summary.is_valid ? '<span class="tag tag-ok">АУДИТ OK</span>' : '<span class="tag tag-err">ОШИБКИ</span>'}</div>`
          : `<div class="muted">Нажмите «Упаковать план»</div>`
      }
    </div>
  `);
  wrap.innerHTML = blocks.join("");
}

function renderMaterialLedger(ledger) {
  const tbody = $("mat-ledger-tbody");
  tbody.innerHTML = "";
  const anchor = state.activeDataset?.schedule_start_iso || null;
  const hideEmpty = Boolean($("mc-hide-empty")?.checked);
  const rows = hideEmpty
    ? ledger.filter((ev) => Math.abs(ev.delta) > 1e-6 || ev.shortage > 1e-6)
    : ledger;
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center;padding:18px;">Нет активных движений сырья (BOM).</td></tr>`;
    return;
  }
  for (const ev of rows) {
    const kindTag =
      ev.event_type === "REPLENISH"
        ? `<span class="tag tag-ok">ПРИХОД</span>`
        : ev.event_type === "CONSUME"
          ? `<span class="tag tag-neutral">РАСХОД</span>`
          : `<span class="tag tag-warn">ОСТАТОК</span>`;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="mono">${fmtTimeOffset(ev.time_min, anchor)}</td>
      <td class="mono"><strong>${esc(ev.material_id)}</strong></td>
      <td>${esc(ev.material_name)}</td>
      <td>${kindTag}</td>
      <td class="mono">${esc(ev.source)}</td>
      <td class="mono" style="color:${ev.delta > 0 ? "var(--ok-text)" : ev.delta < 0 ? "#b91c1c" : "var(--text-muted)"}">${ev.delta > 0 ? "+" : ""}${ev.delta}</td>
      <td class="mono"><strong>${ev.balance_after}</strong></td>
      <td>${ev.shortage > 0 ? `<span class="tag tag-err">-${ev.shortage}</span>` : '<span class="mono muted">0</span>'}</td>
    `;
    tbody.appendChild(tr);
  }
}

function populateVersionSelectors(versions) {
  const selA = $("ver-a-select");
  const selB = $("ver-b-select");
  selA.innerHTML = "";
  selB.innerHTML = "";
  for (const v of versions) {
    const lbl = `${v.method} • ${fmtCost(v.total_cost)} (${v.on_time_pct}% в срок)`;
    selA.add(new Option(lbl, v.id));
    selB.add(new Option(lbl, v.id));
  }
  if (versions.length >= 2) {
    selA.selectedIndex = 0;
    selB.selectedIndex = 1;
  }
}

function renderVersionDelta(deltaCube) {
  const kBody = $("delta-kpi-tbody");
  const jBody = $("delta-jobs-tbody");
  if (!deltaCube) {
    kBody.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center;padding:18px;">Выполните хотя бы 2 расчёта разными методами (например EDD и ALNS), чтобы увидеть сравнение Δ.</td></tr>`;
    jBody.innerHTML = "";
    return;
  }
  kBody.innerHTML = "";
  for (const r of deltaCube.kpi_deltas) {
    const tr = document.createElement("tr");
    const isGood =
      r.metric.includes("OTIF") || r.metric.includes("Загрузка")
        ? r.delta > 0
        : r.delta < 0;
    const color =
      Math.abs(r.delta) < 1e-3
        ? "var(--text-muted)"
        : isGood
          ? "var(--ok-text)"
          : "#b91c1c";
    tr.innerHTML = `
      <td><strong>${esc(r.metric)}</strong> ${r.unit ? `(${esc(r.unit)})` : ""}</td>
      <td class="mono">${fmtCost(r.version_a)}</td>
      <td class="mono">${fmtCost(r.version_b)}</td>
      <td class="mono" style="color:${color};font-weight:600;">${r.delta > 0 ? "+" : ""}${fmtCost(r.delta)}</td>
      <td class="mono" style="color:${color};">${r.delta_pct > 0 ? "+" : ""}${r.delta_pct}%</td>
    `;
    kBody.appendChild(tr);
  }

  jBody.innerHTML = "";
  for (const j of deltaCube.job_deltas.slice(0, 80)) {
    const tr = document.createElement("tr");
    const col =
      j.delta_tard_min < 0
        ? "var(--ok-text)"
        : j.delta_tard_min > 0
          ? "#b91c1c"
          : "var(--text-muted)";
    tr.innerHTML = `
      <td class="mono"><strong>${esc(j.job_id)}</strong></td>
      <td class="mono">${esc(j.machine_a)} / ${esc(j.machine_b)}</td>
      <td class="mono">${Math.round(j.end_a)} / ${Math.round(j.end_b)}м</td>
      <td class="mono">${j.delta_end_min > 0 ? "+" : ""}${j.delta_end_min}м</td>
      <td class="mono" style="color:${col};font-weight:600;">${j.delta_tard_min > 0 ? "+" : ""}${j.delta_tard_min}м</td>
    `;
    jBody.appendChild(tr);
  }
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
  for (const [name, pct] of entries.slice(0, 8)) {
    const label = FEATURE_RU[name] || name;
    const row = document.createElement("div");
    row.className = "op-row";
    row.innerHTML = `
      <div class="op-meta">
        <span>${label}</span>
        <span class="mono text-ok">${pct.toFixed(1)}%</span>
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
  impEl.className = `tag ${imp >= 0 ? "tag-ok" : "tag-warn"}`;

  $("kpi-ontime").textContent = `${k.on_time_pct.toFixed(1)}%`;
  $("kpi-late-jobs").textContent =
    `Опоздавших: ${k.late_jobs_count} из ${res.operations.length}`;

  $("kpi-setup").textContent = fmtDuration(k.total_setup_min);
  $("kpi-setup-cost").textContent = `Затраты: ${fmtCost(k.setup_cost)}`;

  $("kpi-makespan").textContent = fmtDuration(k.makespan_min);
  $("kpi-util").textContent =
    `Загрузка линий: ${k.utilization_pct.toFixed(1)}%`;

  const v = res.validation;
  $("kpi-audit").textContent = v.is_valid ? "100% ВАЛИДНО" : "ОШИБКИ";
  $("kpi-audit").style.color = v.is_valid
    ? "var(--ok-text)"
    : "var(--err-text)";
  $("kpi-audit-detail").textContent =
    `Проверено ${v.checked_operations} опер. • ${v.issues.length} замеч.`;

  $("kpi-runtime").textContent = `${res.runtime_sec.toFixed(2)} сек`;
  $("kpi-iters").textContent =
    `${res.iterations.toLocaleString("ru-RU")} итер. • ${res.workers_used} ядр.`;
}

function renderGantt(res) {
  const viewport = $("gantt-viewport");
  const ops = res.operations;
  const mvBar = $("gantt-move-bar");
  if (!ops.length) {
    if (mvBar) mvBar.classList.add("hidden");
    viewport.innerHTML = `<div class="empty-msg">Нет операций для отображения.</div>`;
    return;
  }

  if (mvBar) {
    mvBar.classList.remove("hidden");
    const jSel = $("gantt-mv-job");
    const mSel = $("gantt-mv-mach");
    if (jSel && mSel) {
      const prevJ = jSel.value;
      const prevM = mSel.value;
      jSel.innerHTML = ops
        .map(
          (o) =>
            `<option value="${esc(o.job_id)}">${esc(o.job_id)} (${esc(o.machine_id)})</option>`,
        )
        .join("");
      mSel.innerHTML = res.machine_summaries
        .map(
          (ms) =>
            `<option value="${esc(ms.machine_id)}">${esc(ms.machine_id)}</option>`,
        )
        .join("");
      if (prevJ && ops.some((o) => o.job_id === prevJ)) jSel.value = prevJ;
      if (prevM && res.machine_summaries.some((m) => m.machine_id === prevM))
        mSel.value = prevM;
    }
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

  $("gantt-legend").innerHTML =
    Object.entries(fMap)
      .map(
        ([fam, col]) =>
          `<span class="legend-item"><span class="legend-swatch" style="background:${col}"></span>${esc(fam)}</span>`,
      )
      .join("") +
    `<span class="legend-item"><span class="legend-swatch" style="background:#f59e0b"></span>Переналадка / Мойка</span>` +
    `<span class="legend-item"><span class="legend-swatch" style="background:#cbd5e1"></span>Плановое ТО</span>` +
    `<span class="legend-item"><span class="legend-swatch" style="background:transparent;border:2px solid #dc2626"></span>Опоздание к сроку</span>`;

  const zoom = parseFloat($("gantt-zoom").value || "1.25");
  const horizon = Math.max(res.kpis.makespan_min, 60);
  const pxWidth = Math.max(760, Math.round(820 * zoom));

  const grid = document.createElement("div");
  grid.className = "gantt-grid";
  grid.style.width = `${pxWidth + 175}px`;

  const axis = document.createElement("div");
  axis.className = "gantt-axis";
  for (let i = 0; i <= 8; i++) {
    const t = (horizon / 8) * i;
    const tick = document.createElement("div");
    tick.className = "gantt-tick";
    tick.style.left = `${(i / 8) * 100}%`;
    tick.textContent = fmtTimeOffset(t, anchor);
    axis.appendChild(tick);
  }
  grid.appendChild(axis);

  const opsByMachine = {};
  for (const op of ops) {
    (opsByMachine[op.machine_id] ||= []).push(op);
  }
  const machLookup = Object.fromEntries(
    (state.activeDataset?.machines || []).map((m) => [m.id, m]),
  );

  for (const ms of res.machine_summaries) {
    const row = document.createElement("div");
    row.className = "gantt-row";

    const label = document.createElement("div");
    label.className = "gantt-row-label";
    label.innerHTML = `<strong>${esc(ms.machine_id)}</strong><span class="muted mono">${ms.utilization_pct.toFixed(0)}% загр. • ${ms.job_count} оп.</span>`;
    row.appendChild(label);

    const track = document.createElement("div");
    track.className = "gantt-track";

    const mSpec = machLookup[ms.machine_id];
    const blackoutsToDraw = [];
    if (
      mSpec &&
      mSpec.maintenance_start_min !== null &&
      mSpec.maintenance_end_min !== null
    ) {
      blackoutsToDraw.push({
        start_min: mSpec.maintenance_start_min,
        end_min: mSpec.maintenance_end_min,
        reason: "Плановое ТО",
      });
    }
    for (const bw of mSpec?.blackout_windows || []) {
      blackoutsToDraw.push(bw);
    }
    for (const bw of blackoutsToDraw) {
      const mEl = document.createElement("div");
      mEl.className = "gantt-maint";
      mEl.style.left = `${(bw.start_min / horizon) * 100}%`;
      mEl.style.width = `${((bw.end_min - bw.start_min) / horizon) * 100}%`;
      mEl.title = `${bw.reason || "Окно простоя"}: ${fmtTimeOffset(bw.start_min, anchor)} — ${fmtTimeOffset(bw.end_min, anchor)}`;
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
      jEl.draggable = true;
      jEl.style.left = `${(op.start_min / horizon) * 100}%`;
      jEl.style.width = `${Math.max((op.duration_min / horizon) * 100, 0.7)}%`;
      jEl.style.background = fMap[op.family] || "#2563eb";
      jEl.textContent = op.job_id;
      jEl.addEventListener("click", () => {
        if ($("gantt-mv-job")) $("gantt-mv-job").value = op.job_id;
        if ($("gantt-mv-mach")) $("gantt-mv-mach").value = ms.machine_id;
        if ($("gantt-mv-pos"))
          $("gantt-mv-pos").value = String(op.position || 0);
      });
      jEl.addEventListener("dragstart", (e) => {
        e.dataTransfer?.setData("text/plain", op.job_id);
      });
      jEl.addEventListener("mouseenter", (e) =>
        showGanttTooltip(e, op, anchor),
      );
      jEl.addEventListener("mousemove", moveGanttTooltip);
      jEl.addEventListener("mouseleave", hideGanttTooltip);
      track.appendChild(jEl);
    }

    track.addEventListener("dragover", (e) => {
      e.preventDefault();
      track.style.background = "#e0f2fe";
    });
    track.addEventListener("dragleave", () => {
      track.style.background = "";
    });
    track.addEventListener("drop", async (e) => {
      e.preventDefault();
      track.style.background = "";
      const jobId = e.dataTransfer?.getData("text/plain");
      if (jobId) {
        await applyManualGanttMove(jobId, ms.machine_id, 0);
      }
    });

    row.appendChild(track);
    grid.appendChild(row);
  }

  viewport.innerHTML = "";
  viewport.appendChild(grid);
}

async function applyManualGanttMove(jobId, targetMachineId, targetPos) {
  if (!state.activeDataset?.id || !jobId || !targetMachineId) return;
  try {
    const out = await apiFetch(
      `/api/schedule/${encodeURIComponent(state.activeDataset.id)}/manual-adjust`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          run_id: state.activeResult?.run_id || null,
          moves: [
            {
              job_id: jobId,
              target_machine_id: targetMachineId,
              target_position: Math.max(0, Number(targetPos) || 0),
            },
          ],
        }),
      },
    );
    applyResult(out.result);
    await loadMultiCube();
    await loadScriptLogs();
    toast(
      `Заказ ${jobId} → ${targetMachineId} • Δ Издержек: ${out.cost_delta >= 0 ? "+" : ""}${fmtCost(out.cost_delta)}`,
    );
  } catch (err) {
    toast(err.message, "err");
  }
}

function showGanttTooltip(e, op, anchor) {
  const tip = $("gantt-tooltip");
  const preds = op.predecessor_ids?.length
    ? `<br/>После: ${op.predecessor_ids.join(", ")}`
    : "";
  tip.innerHTML = `
    <div class="mono" style="font-weight:700;margin-bottom:4px;">${esc(op.job_id)} • ${esc(op.sku)}</div>
    <div style="color:#cbd5e1;">Семейство: <strong>${esc(op.family)}</strong> (после ${esc(op.prev_family)})${preds}</div>
    <div class="mono" style="margin-top:6px;">
      Переналадка: ${op.setup_min} мин (${fmtCost(op.setup_cost)})<br/>
      Работа: ${fmtTimeOffset(op.start_min, anchor)} → ${fmtTimeOffset(op.end_min, anchor)} (${op.duration_min}м)<br/>
      Срок: ${fmtTimeOffset(op.due_min, anchor)} • Опозд.: <span style="color:${op.tardiness_min > 0 ? "#fca5a5" : "#6ee7b7"}">${op.tardiness_min}м</span><br/>
      Причина: ${esc(op.bottleneck_reason)}<br/>
      Риск ИИ: ${(op.neural_risk * 100).toFixed(1)}%
    </div>
  `;
  tip.classList.remove("hidden");
  moveGanttTooltip(e);
}

function moveGanttTooltip(e) {
  const tip = $("gantt-tooltip");
  tip.style.left = `${Math.min(e.clientX + 14, window.innerWidth - 310)}px`;
  tip.style.top = `${Math.min(e.clientY + 14, window.innerHeight - 190)}px`;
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
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <div><strong>${esc(ms.machine_id)}</strong> <span class="muted">${esc(ms.machine_name)}</span></div>
        <span class="tag tag-ok">${ms.utilization_pct.toFixed(1)}%</span>
      </div>
      <div class="bar-track"><div class="bar-fill" style="width:${ms.utilization_pct}%"></div></div>
      <div class="muted mono" style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;">
        <span>Операций: ${ms.job_count}</span>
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
  const pivotMode = Boolean($("mc-pivot-mode")?.checked);
  const hideEmpty = Boolean($("mc-hide-empty")?.checked);
  const tbody = $("ops-tbody");
  tbody.innerHTML = "";
  const anchor = res.schedule_start_iso || null;
  const filtered = res.operations.filter(
    (o) =>
      (!hideEmpty || o.tardiness_min > 0 || o.setup_min > 0) &&
      (!query ||
        o.job_id.toLowerCase().includes(query) ||
        o.sku.toLowerCase().includes(query) ||
        o.machine_id.toLowerCase().includes(query) ||
        o.family.toLowerCase().includes(query) ||
        o.bottleneck_reason.toLowerCase().includes(query)),
  );

  const mkRow = (op) => {
    const tr = document.createElement("tr");
    const reasonTag =
      op.tardiness_min > 0
        ? `<span class="tag tag-err">${esc(op.bottleneck_reason)}</span>`
        : `<span class="tag tag-ok">${esc(op.bottleneck_reason)}</span>`;
    tr.innerHTML = `
      <td class="mono">${esc(op.machine_id)}</td>
      <td class="mono">${op.position + 1}</td>
      <td class="mono"><strong>${esc(op.job_id)}</strong></td>
      <td>${esc(op.sku)}</td>
      <td class="mono">${esc(op.family)}</td>
      <td class="mono">${op.setup_min > 0 ? `${op.setup_min}м` : "0"}</td>
      <td class="mono">${fmtTimeOffset(op.start_min, anchor)} → ${fmtTimeOffset(op.end_min, anchor)}</td>
      <td class="mono">${fmtTimeOffset(op.due_min, anchor)}</td>
      <td class="mono" style="color:${op.tardiness_min > 0 ? "#b91c1c" : "var(--ok-text)"}">${op.tardiness_min}м</td>
      <td>${reasonTag}</td>
      <td class="mono">${(op.neural_risk * 100).toFixed(0)}%</td>
    `;
    return tr;
  };

  if (!pivotMode) {
    for (const op of filtered) tbody.appendChild(mkRow(op));
    return;
  }

  // Hierarchical Pivot Grouping (Machine -> Family -> Operations) with collapsible groups
  const groups = new Map();
  for (const op of filtered) {
    const gKey = `${op.machine_id}|||${op.family}`;
    if (!groups.has(gKey))
      groups.set(gKey, { machine: op.machine_id, family: op.family, ops: [] });
    groups.get(gKey).ops.push(op);
  }
  for (const grp of groups.values()) {
    const sumSetup = grp.ops.reduce((s, o) => s + o.setup_min, 0);
    const sumTard = grp.ops.reduce((s, o) => s + o.tardiness_min, 0);
    const gTr = document.createElement("tr");
    gTr.className = "pivot-group-row";
    gTr.innerHTML = `
      <td colspan="5">▾ <strong>${esc(grp.machine)}</strong> → <span class="mono">${esc(grp.family)}</span> (${grp.ops.length} опер.)</td>
      <td class="mono">${Math.round(sumSetup)}м</td>
      <td colspan="2" class="muted">Агрегат группы</td>
      <td class="mono" style="color:${sumTard > 0 ? "#b91c1c" : "var(--ok-text)"}">${Math.round(sumTard)}м</td>
      <td colspan="2"></td>
    `;
    const childRows = grp.ops.map(mkRow);
    gTr.onclick = () => {
      const hidden = childRows[0]?.classList.toggle("hidden");
      for (let i = 1; i < childRows.length; i++) {
        childRows[i].classList.toggle("hidden", hidden);
      }
    };
    tbody.appendChild(gTr);
    for (const cr of childRows) tbody.appendChild(cr);
  }
}

function drawLineChart(canvasId, seriesList, yLabel = "Издержки") {
  const canvas = $(canvasId);
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const pad = { l: 76, r: 20, t: 20, b: 32 };
  const plotW = w - pad.l - pad.r;
  const plotH = h - pad.t - pad.b;

  const allPts = seriesList.flatMap((s) => s.points);
  if (allPts.length < 2) {
    ctx.fillStyle = "#64748b";
    ctx.font = "12px JetBrains Mono, monospace";
    ctx.fillText(
      "Запустите оптимизацию или обучение для отрисовки кривой...",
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

  ctx.strokeStyle = "#e2e8f0";
  ctx.lineWidth = 1;
  ctx.fillStyle = "#475569";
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
    ctx.fillStyle = "#1e293b";
    ctx.fillText(s.label, lx + 14, h - 9);
    lx += 200;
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
        label: "Траектория отжига (SA)",
        color: "#3b82f6",
        width: 1.5,
        points: pts.map((p) => ({ x: p.elapsed_sec, y: p.current_cost })),
      },
      {
        label: "Глобальный минимум",
        color: "#059669",
        width: 2.5,
        points: pts.map((p) => ({ x: p.elapsed_sec, y: p.best_cost })),
      },
    ],
    "Целевая",
  );

  const opWrap = $("operator-bars");
  opWrap.innerHTML = "";
  if (!res.operator_stats.length) {
    opWrap.innerHTML = `<div class="muted">Базовые правила работают в 1 проход без адаптивных операторов ALNS.</div>`;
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
          <div class="bar-fill" style="width:${(op.weight / maxW) * 100}%;background:${op.kind === "destroy" ? "#d97706" : "#059669"}"></div>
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
    const mKey = String(r.method).toLowerCase();
    const mName = METHOD_RU[mKey] || String(r.method).toUpperCase();
    tr.innerHTML = `
      <td><strong>${esc(mName)}</strong> ${isWinner ? '<span class="tag tag-ok">ЛУЧШИЙ</span>' : ""}</td>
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
        ? `<span class="tag tag-err">ВЫСОКИЙ РИСК</span>`
        : pct >= 30
          ? `<span class="tag tag-warn">СРЕДНИЙ</span>`
          : `<span class="tag tag-ok">НОРМА</span>`;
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
        ["material_id", "Сырьё", "nullable_text"],
        ["material_qty", "Расход", "number"],
        ["bom_items", "Рецептура BOM (ID:кол-во)", "bom"],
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
        ["blackout_windows", "Смены/ППР (мин-мин)", "blackouts"],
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
        ["shelf_life_min", "Срок годн. (мин)", "nullable_number"],
        ["spoilage_cost_per_unit", "Штраф просрочки", "number"],
        ["max_storage_capacity", "Макс. склад", "nullable_number"],
        ["holding_cost_per_unit_hr", "Хранение/час", "number"],
      ],
    },
    suppliers: {
      rows: ds.suppliers || (ds.suppliers = []),
      cols: [
        ["id", "ID поставщ.", "text"],
        ["name", "Поставщик", "text"],
        ["material_id", "Сырьё (ID)", "text"],
        ["unit_price", "Цена за ед.", "number"],
        ["min_order_qty", "Мин. партия", "number"],
        ["max_order_qty", "Макс. партия", "number"],
        ["lead_time_min", "Срок дост. (мин)", "number"],
        ["fixed_delivery_cost", "Фикс. доставка", "number"],
      ],
    },
  };

  const cfg = schemas[state.activeSubtab];
  const tbl = document.createElement("table");
  tbl.className = "grid-table";
  tbl.innerHTML = `<thead><tr>${cfg.cols.map((c) => `<th>${c[1]}</th>`).join("")}<th></th></tr></thead>`;

  const tbody = document.createElement("tbody");
  cfg.rows.forEach((rowObj, rIdx) => {
    const tr = document.createElement("tr");
    for (const [key, , kind] of cfg.cols) {
      const td = document.createElement("td");
      const inp = document.createElement("input");
      inp.className = "cell-edit";
      const raw = rowObj[key];
      if (kind === "csv") inp.value = (raw || []).join(",");
      else if (kind === "bom")
        inp.value = (raw || [])
          .map((x) => `${x.material_id}:${x.qty}`)
          .join(", ");
      else if (kind === "blackouts")
        inp.value = (raw || [])
          .map((w) => `${w.start_min}-${w.end_min}`)
          .join(", ");
      else inp.value = raw ?? "";
      inp.addEventListener("change", () => {
        if (kind === "number") rowObj[key] = parseFloat(inp.value) || 0;
        else if (kind === "nullable_number")
          rowObj[key] = inp.value.trim() === "" ? null : parseFloat(inp.value);
        else if (kind === "nullable_text")
          rowObj[key] = inp.value.trim() === "" ? null : inp.value.trim();
        else if (kind === "csv")
          rowObj[key] = inp.value
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean);
        else if (kind === "bom") {
          rowObj[key] = inp.value
            .split(/[,;]+/)
            .map((s) => s.trim())
            .filter((s) => s.includes(":"))
            .map((s) => {
              const [mid, q] = s.split(":");
              return { material_id: mid.trim(), qty: parseFloat(q) || 0 };
            })
            .filter((x) => x.material_id && x.qty > 0);
        } else if (kind === "blackouts") {
          rowObj[key] = inp.value
            .split(/[,;]+/)
            .map((s) =>
              s.trim().match(/^(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)/),
            )
            .filter(Boolean)
            .map((m) => ({
              start_min: parseFloat(m[1]),
              end_min: parseFloat(m[2]),
              reason: "Сменный перерыв / ППР",
            }))
            .filter((w) => w.end_min > w.start_min);
        } else rowObj[key] = inp.value.trim();
      });
      td.appendChild(inp);
      tr.appendChild(td);
    }
    const tdDel = document.createElement("td");
    const delBtn = document.createElement("button");
    delBtn.className = "btn btn-outline small";
    delBtn.textContent = "×";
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

function renderProcurementPlan(res) {
  const tbody = $("proc-plan-tbody");
  if (!tbody) return;
  tbody.innerHTML = "";
  const plan = res.procurement_plan || [];
  if (!plan.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center;padding:18px;">Поставщики (DIM_SUPPLIERS) в модели не заданы или закупка не требуется.</td></tr>`;
    return;
  }
  const anchor = res.schedule_start_iso || null;
  for (const po of plan) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="mono">${fmtTimeOffset(po.delivery_min, anchor)}</td>
      <td class="mono"><strong>${esc(po.supplier_id)}</strong></td>
      <td>${esc(po.supplier_name)}</td>
      <td class="mono">${esc(po.material_id)}</td>
      <td class="mono"><strong>${po.quantity}</strong></td>
      <td class="mono">${fmtCost(po.unit_price)}</td>
      <td class="mono">${fmtCost(po.fixed_cost)}</td>
      <td class="mono"><strong>${fmtCost(po.total_cost)}</strong></td>
    `;
    tbody.appendChild(tr);
  }
}

function applyResult(res) {
  state.activeResult = res;
  $("btn-export-xlsx").disabled = false;
  renderKPIs(res);
  renderGantt(res);
  renderMachineCards(res);
  renderOperationsTable(res);
  renderProcurementPlan(res);
  renderConvergenceAndOperators(res);
  renderNeuralRadar(res);
}

async function runOptimization({ targetSheet = null } = {}) {
  if (!state.activeDataset) return;
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }

  const btn = $("btn-run");
  btn.disabled = true;
  btn.textContent = "Расчёт...";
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
            label: "Траектория отжига (SA)",
            color: "#3b82f6",
            width: 1.5,
            points: state.liveConvergence.map((p) => ({
              x: p.elapsed_sec,
              y: p.current_cost,
            })),
          },
          {
            label: "Глобальный минимум",
            color: "#059669",
            width: 2.5,
            points: state.liveConvergence.map((p) => ({
              x: p.elapsed_sec,
              y: p.best_cost,
            })),
          },
        ],
        "Целевая",
      );
    });

    es.addEventListener("completed", async (ev) => {
      const res = JSON.parse(ev.data);
      es.close();
      state.eventSource = null;
      btn.disabled = false;
      btn.textContent = "Упаковать план";
      $("status-strip").classList.add("hidden");
      applyResult(res);
      await loadMultiCube(res.run_id);
      await loadScriptLogs();
      if (targetSheet) switchSheet(targetSheet);
      toast(
        `Упаковано ${res.operations.length} опер. за ${res.runtime_sec}с (${
          res.improvement_vs_edd_pct >= 0 ? "-" : "+"
        }${Math.abs(res.improvement_vs_edd_pct)}% vs EDD)`,
      );
    });

    es.addEventListener("error", async (ev) => {
      let msg = "Ошибка потока оптимизации";
      try {
        if (ev.data) msg = JSON.parse(ev.data).message || msg;
      } catch {
        /* ignore */
      }
      es.close();
      state.eventSource = null;
      btn.disabled = false;
      btn.textContent = "Упаковать план";
      $("status-strip").classList.add("hidden");
      await loadScriptLogs();
      toast(msg, "err");
    });
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Упаковать план";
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
      await loadScriptLogs();
      toast(`Загружен JSON «${saved.name}»`);
      await runOptimization({ targetSheet: "gantt" });
    } catch (err) {
      await loadScriptLogs();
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
      sel.add(new Option(label, val));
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

  const wrap = $("map-preview-wrap");
  const tbl = document.createElement("table");
  tbl.className = "grid-table";
  tbl.innerHTML = `<thead><tr>${sheet.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>`;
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
    await loadScriptLogs();
    toast(`Импортировано ${saved.jobs.length} операций`);
    await runOptimization({ targetSheet: "gantt" });
  } catch (err) {
    await loadScriptLogs();
    toast(err.message, "err");
  }
}

function renderPreviewBox(wrapId, data) {
  const wrap = $(wrapId);
  if (!data || !data.columns || !data.columns.length) {
    wrap.innerHTML = `<div class="muted" style="padding:10px;">Нет данных для предпросмотра.</div>`;
    return;
  }
  const tbl = document.createElement("table");
  tbl.className = "grid-table";
  tbl.innerHTML = `<thead><tr>${data.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>`;
  const tb = document.createElement("tbody");
  for (const r of data.preview_rows || []) {
    const tr = document.createElement("tr");
    tr.innerHTML = data.columns
      .map((c) => `<td class="mono">${esc(r[c] ?? "")}</td>`)
      .join("");
    tb.appendChild(tr);
  }
  tbl.appendChild(tb);
  wrap.innerHTML = "";
  wrap.appendChild(tbl);
}

async function runBenchmark() {
  if (!state.activeDataset) return;
  const btn = $("btn-run-benchmark");
  btn.disabled = true;
  btn.textContent = "Прогоняю 7 методов...";
  try {
    const data = await apiFetch(
      `/api/benchmark/${encodeURIComponent(state.activeDataset.id)}?time_limit_sec=1.5`,
      { method: "POST" },
    );
    renderBenchmarkRows(data.results);
    await loadScriptLogs();
    toast("Бенчмарк всех 7 алгоритмов завершён");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Прогнать все 7 методов";
  }
}

async function trainNeural() {
  const btn = $("btn-train-neural");
  btn.disabled = true;
  btn.textContent = "Обучение...";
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
    await loadScriptLogs();
    drawLineChart(
      "neural-loss-canvas",
      [
        {
          label: "Потери AdamW (MSE + BCE)",
          color: "#7c3aed",
          width: 2.2,
          points: res.loss_history.map((l, idx) => ({ x: idx + 1, y: l })),
        },
      ],
      "Loss",
    );
    toast(
      `Нейросеть обучена: val_loss=${res.val_loss}, прирост vs EDD=${res.uplift_vs_edd_pct}%`,
    );
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Дообучить нейросеть";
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
    await apiFetch(
      `/api/datasets/${encodeURIComponent(state.activeDataset.id)}`,
      { method: "DELETE" },
    );
    toast("Модель удалена");
    const hasAny = await loadDatasets();
    if (hasAny) await runOptimization();
  });

  $("btn-run").addEventListener("click", () =>
    runOptimization({ targetSheet: "gantt" }),
  );
  $("btn-export-xlsx").addEventListener("click", () => {
    if (state.activeResult)
      window.location.href = `/api/runs/${encodeURIComponent(state.activeResult.run_id)}/export.xlsx`;
  });
  $("btn-download-blank").addEventListener(
    "click",
    () => (window.location.href = "/api/templates/blank.xlsx"),
  );
  $("btn-download-template").addEventListener("click", () => {
    if (state.activeDataset)
      window.location.href = `/api/datasets/${encodeURIComponent(state.activeDataset.id)}/template.xlsx`;
  });

  $("btn-load-template").addEventListener("click", async () => {
    const tid = $("template-select").value;
    if (!tid) return;
    const saved = await apiFetch(
      `/api/templates/${encodeURIComponent(tid)}/load`,
      { method: "POST" },
    );
    await loadDatasets(saved.id);
    await loadScriptLogs();
    toast(`Загружен эталон «${saved.name}»`);
    await runOptimization({ targetSheet: "gantt" });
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
    const saved = await apiFetch("/api/datasets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(blank),
    });
    await loadDatasets(saved.id);
    switchSheet("dimensions");
    toast("Создана чистая модель — введите свои данные");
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
      toast("Справочники сохранены, запускаю упаковку");
      await runOptimization({ targetSheet: "gantt" });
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
    } else if (state.activeSubtab === "materials") {
      ds.materials.push({
        id: `СЫРЬЁ-${ds.materials.length + 1}`,
        name: "Материал",
        initial_stock: 100,
        replenishment_min: null,
        replenishment_qty: 0,
        shelf_life_min: null,
        spoilage_cost_per_unit: 0,
        max_storage_capacity: null,
        holding_cost_per_unit_hr: 0,
      });
    } else {
      ds.suppliers ||= [];
      ds.suppliers.push({
        id: `ПОСТ-${ds.suppliers.length + 1}`,
        name: `Поставщик ${ds.suppliers.length + 1}`,
        material_id: ds.materials[0]?.id || "СЫРЬЁ-1",
        unit_price: 100,
        min_order_qty: 0,
        max_order_qty: 1000,
        lead_time_min: 0,
        fixed_delivery_cost: 0,
      });
    }
    renderEditorTable();
  });

  // Файловые инпуты
  for (const id of ["menu-file-input", "home-file-input", "d01-file-input"]) {
    $(id).addEventListener("change", (e) => {
      openImportMapper(e.target.files[0]);
      e.target.value = "";
    });
  }
  $("map-jobs-sheet").addEventListener("change", renderMapperJobsColumns);
  $("btn-close-mapper").addEventListener("click", () =>
    $("mapper-modal").classList.add("hidden"),
  );
  $("btn-commit-map").addEventListener("click", commitMappedImport);

  // Буфер Excel
  for (const id of ["menu-paste-open", "btn-home-paste", "d01-btn-paste"]) {
    $(id).addEventListener("click", () =>
      $("paste-modal").classList.remove("hidden"),
    );
  }
  $("btn-close-paste").addEventListener("click", () =>
    $("paste-modal").classList.add("hidden"),
  );
  $("btn-paste-submit").addEventListener("click", async () => {
    const raw = $("paste-textarea").value.trim();
    const name = $("paste-name").value.trim() || null;
    if (!raw) return toast("Вставьте строки с заголовками", "err");
    try {
      const saved = await apiFetch("/api/datasets/paste", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ raw_text: raw, name }),
      });
      $("paste-modal").classList.add("hidden");
      await loadDatasets(saved.id);
      await loadScriptLogs();
      toast(`Импортировано ${saved.jobs.length} операций`);
      await runOptimization({ targetSheet: "gantt" });
    } catch (err) {
      await loadScriptLogs();
      toast(err.message, "err");
    }
  });

  // SQL Коннектор
  for (const id of ["menu-sql-open", "btn-home-sql", "d01-btn-sql"]) {
    $(id).addEventListener("click", () =>
      $("sql-modal").classList.remove("hidden"),
    );
  }
  $("btn-close-sql").addEventListener("click", () =>
    $("sql-modal").classList.add("hidden"),
  );
  $("btn-sql-preview").addEventListener("click", async () => {
    try {
      const data = await apiFetch("/api/integrations/sql/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          engine: $("sql-engine").value,
          dsn: $("sql-dsn").value,
          query: $("sql-query").value,
        }),
      });
      renderPreviewBox("sql-preview-wrap", data);
      toast(`Получено ${data.row_count} строк (предпросмотр)`);
    } catch (err) {
      toast(err.message, "err");
    }
  });
  $("btn-sql-import").addEventListener("click", async () => {
    try {
      const saved = await apiFetch("/api/integrations/sql/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          engine: $("sql-engine").value,
          dsn: $("sql-dsn").value,
          query: $("sql-query").value,
          dataset_name: $("sql-name").value,
        }),
      });
      $("sql-modal").classList.add("hidden");
      await loadDatasets(saved.id);
      await loadScriptLogs();
      toast(`Загружено ${saved.jobs.length} строк из SQL`);
      await runOptimization({ targetSheet: "gantt" });
    } catch (err) {
      await loadScriptLogs();
      toast(err.message, "err");
    }
  });

  // HTTP REST Коннектор
  for (const id of ["menu-http-open", "d01-btn-http"]) {
    $(id).addEventListener("click", () =>
      $("http-modal").classList.remove("hidden"),
    );
  }
  $("btn-close-http").addEventListener("click", () =>
    $("http-modal").classList.add("hidden"),
  );
  $("btn-http-preview").addEventListener("click", async () => {
    try {
      const data = await apiFetch("/api/integrations/http/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: $("http-url").value }),
      });
      renderPreviewBox("http-preview-wrap", data);
      toast(`Получено ${data.row_count} объектов JSON`);
    } catch (err) {
      toast(err.message, "err");
    }
  });
  $("btn-http-import").addEventListener("click", async () => {
    try {
      const saved = await apiFetch("/api/integrations/http/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: $("http-url").value,
          dataset_name: $("http-name").value,
        }),
      });
      $("http-modal").classList.add("hidden");
      await loadDatasets(saved.id);
      await loadScriptLogs();
      toast(`Загружено ${saved.jobs.length} записей из REST API`);
      await runOptimization({ targetSheet: "gantt" });
    } catch (err) {
      await loadScriptLogs();
      toast(err.message, "err");
    }
  });

  // D01.01 кнопки скриптов и меню
  $("d01-btn-opt").addEventListener("click", () =>
    runOptimization({ targetSheet: "gantt" }),
  );
  $("menu-run-opt").addEventListener("click", () =>
    runOptimization({ targetSheet: "gantt" }),
  );
  $("d01-btn-bench").addEventListener("click", () => {
    switchSheet("ai");
    runBenchmark();
  });
  $("menu-run-bench").addEventListener("click", () => {
    switchSheet("ai");
    runBenchmark();
  });
  $("d01-btn-nn").addEventListener("click", () => {
    switchSheet("ai");
    trainNeural();
  });
  $("menu-train-nn").addEventListener("click", () => {
    switchSheet("ai");
    trainNeural();
  });
  $("d01-exp-plan").addEventListener("click", () =>
    $("btn-export-xlsx").click(),
  );
  $("menu-export-xlsx").addEventListener("click", () =>
    $("btn-export-xlsx").click(),
  );
  $("d01-exp-inputs").addEventListener("click", () =>
    $("btn-download-template").click(),
  );
  $("d01-exp-blank").addEventListener("click", () =>
    $("btn-download-blank").click(),
  );
  $("btn-refresh-logs").addEventListener("click", loadScriptLogs);
  $("menu-goto-weights").addEventListener("click", () =>
    switchSheet("dimensions"),
  );

  // Правая панель Данные на D01.01 -> прыжок к справочнику
  document.querySelectorAll(".data-jump-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeSubtab = btn.dataset.dimjump;
      document
        .querySelectorAll(".seg-btn")
        .forEach((b) => b.classList.remove("active"));
      document
        .querySelector(`.seg-btn[data-subtab="${state.activeSubtab}"]`)
        ?.classList.add("active");
      renderEditorTable();
      switchSheet("dimensions");
    });
  });

  // Нижние вкладки рабочей книги и верхние ссылки
  document.querySelectorAll(".wb-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchSheet(btn.dataset.sheet));
  });
  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchSheet(btn.dataset.jump));
  });

  // Подвкладки Измерений
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document
        .querySelectorAll(".seg-btn")
        .forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.activeSubtab = btn.dataset.subtab;
      renderEditorTable();
    });
  });

  // Подвкладки Мультикуба
  document.querySelectorAll(".mc-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document
        .querySelectorAll(".mc-btn")
        .forEach((b) => b.classList.remove("active"));
      document
        .querySelectorAll(".mc-panel")
        .forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`mc-${btn.dataset.mc}`).classList.add("active");
    });
  });

  $("btn-compare-versions").addEventListener("click", async () => {
    const a = $("ver-a-select").value;
    const b = $("ver-b-select").value;
    if (!a || !b) return;
    await loadMultiCube(a, b);
    toast("Дельта (Δ) между версиями обновлена");
  });

  $("gantt-zoom").addEventListener(
    "input",
    () => state.activeResult && renderGantt(state.activeResult),
  );
  $("btn-gantt-mv-apply")?.addEventListener("click", () => {
    const j = $("gantt-mv-job")?.value;
    const m = $("gantt-mv-mach")?.value;
    const p = $("gantt-mv-pos")?.value || "0";
    applyManualGanttMove(j, m, p);
  });
  $("gantt-family-filter").addEventListener(
    "change",
    () => state.activeResult && renderGantt(state.activeResult),
  );
  $("ops-search").addEventListener(
    "input",
    () => state.activeResult && renderOperationsTable(state.activeResult),
  );
  $("mc-pivot-mode")?.addEventListener(
    "change",
    () => state.activeResult && renderOperationsTable(state.activeResult),
  );
  $("mc-hide-empty")?.addEventListener("change", () => {
    if (state.activeResult) renderOperationsTable(state.activeResult);
    if (state.multicube?.material_balance)
      renderMaterialLedger(state.multicube.material_balance);
  });
  $("btn-run-benchmark").addEventListener("click", runBenchmark);
  $("btn-train-neural").addEventListener("click", trainNeural);

  // --- Универсальный конструктор бизнеса (HiGHS MILP / Nonlinear) ---
  $("btn-univ-load-tmpl").addEventListener("click", () => {
    const tid = $("univ-tmpl-select").value;
    const found = state.universalTemplates.find((t) => t.id === tid);
    if (!found) return;
    state.universalModel = JSON.parse(JSON.stringify(found));
    state.universalModel.id = null; // Create editable copy cleanly until saved
    $("univ-result-card").classList.add("hidden");
    $("univ-copilot-memo").classList.add("hidden");
    $("univ-scenarios-wrap").classList.add("hidden");
    renderUniversalEditor();
    toast(`Загружен шаблон «${found.name}»`);
  });

  $("btn-univ-new").addEventListener("click", () => {
    state.universalModel = {
      id: null,
      domain_category: "general",
      version_tag: "План",
      name: "Пользовательская модель",
      sense: "maximize",
      variables: [
        {
          id: "X1",
          name: "Переменная 1",
          var_type: "continuous",
          unit: "ед.",
          lower_bound: 0,
          upper_bound: 100,
          obj_coeff: 1,
          quad_coeff: 0,
        },
      ],
      constraints: [
        {
          id: "C1",
          name: "Ограничение 1",
          operator: "<=",
          rhs: 50,
          coefficients: { X1: 1 },
        },
      ],
    };
    state.universalLastResult = null;
    $("univ-result-card").classList.add("hidden");
    $("univ-copilot-memo").classList.add("hidden");
    $("univ-scenarios-wrap").classList.add("hidden");
    renderUniversalEditor();
  });

  $("btn-univ-add-var").addEventListener("click", () => {
    const n = state.universalModel.variables.length + 1;
    state.universalModel.variables.push({
      id: `X${n}`,
      name: `Переменная ${n}`,
      var_type: "continuous",
      unit: "ед.",
      lower_bound: 0,
      upper_bound: 100,
      obj_coeff: 1,
      quad_coeff: 0,
    });
    renderUniversalEditor();
  });

  $("btn-univ-add-con").addEventListener("click", () => {
    const n = state.universalModel.constraints.length + 1;
    state.universalModel.constraints.push({
      id: `C${n}`,
      name: `Ограничение ${n}`,
      operator: "<=",
      rhs: 100,
      coefficients: {},
    });
    renderUniversalEditor();
  });

  $("btn-univ-solve").addEventListener("click", solveUniversal);
  $("btn-univ-save").addEventListener("click", saveUniversalModel);
  $("btn-univ-exp-xlsx").addEventListener("click", exportUniversalXlsx);
  $("univ-imp-xlsx").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) importUniversalXlsx(f);
    e.target.value = "";
  });
  $("btn-univ-copilot").addEventListener("click", runUniversalCopilot);
  $("btn-univ-compare").addEventListener("click", compareUniversalScenarios);

  // --- Кабинет Директора и Гибридный ИИ-Копилот ---
  $("btn-cockpit-refresh").addEventListener("click", loadCockpit);
  $("btn-run-cascade").addEventListener("click", runIBPCascade);
  $("btn-toggle-llm-cfg").addEventListener("click", () =>
    $("llm-cfg-panel").classList.toggle("hidden"),
  );
  for (const id of [
    "llm-enabled",
    "llm-base-url",
    "llm-model",
    "llm-api-key",
  ]) {
    $(id).addEventListener("change", persistLlmConfigUI);
  }
  $("btn-ai-build-model").addEventListener("click", buildModelWithCopilot);
}

function formatCoeffString(coeffs) {
  return Object.entries(coeffs || {})
    .map(([k, v]) => `${k}:${v}`)
    .join(", ");
}

function parseCoeffString(str) {
  const out = {};
  for (const part of String(str || "").split(",")) {
    const [k, v] = part.split(":").map((s) => s.trim());
    if (k && v !== undefined && !Number.isNaN(parseFloat(v))) {
      out[k] = parseFloat(v);
    }
  }
  return out;
}

async function loadUniversalTemplates() {
  state.universalTemplates = await apiFetch("/api/universal/templates");
  const sel = $("univ-tmpl-select");
  sel.innerHTML = "";
  for (const t of state.universalTemplates) {
    sel.add(new Option(t.name, t.id));
  }
}

function renderUniversalEditor() {
  const m = state.universalModel;
  $("univ-name").value = m.name;
  $("univ-domain").value = m.domain_category || "general";
  $("univ-version").value = m.version_tag || "План";
  $("univ-sense").value = m.sense;
  const wf = m.workflow_status || "DRAFT";
  if ($("univ-wf-badge")) {
    $("univ-wf-badge").textContent = ruMap(WORKFLOW_RU, wf);
    $("univ-wf-badge").className = `tag mono ${
      wf === "APPROVED"
        ? "tag-ok"
        : wf === "LOCKED"
          ? "tag-err"
          : wf === "IN_REVIEW"
            ? "tag-warn"
            : "tag-neutral"
    }`;
  }
  if ($("univ-wf-select")) $("univ-wf-select").value = wf;

  // Variables table
  const vWrap = $("univ-vars-wrap");
  const vTbl = document.createElement("table");
  vTbl.className = "grid-table";
  vTbl.innerHTML = `<thead><tr><th>ID</th><th>Название</th><th>Тип</th><th>Ед.</th><th>Мин</th><th>Макс</th><th>Цена/Доход</th><th>Квадр. риск</th><th></th></tr></thead>`;
  const vTb = document.createElement("tbody");
  m.variables.forEach((v, idx) => {
    const tr = document.createElement("tr");
    const addCell = (key, kind) => {
      const td = document.createElement("td");
      if (kind === "type") {
        const s = document.createElement("select");
        s.className = "cell-edit";
        [
          ["continuous", "Дробн."],
          ["integer", "Целое"],
          ["binary", "0/1"],
        ].forEach(([val, lbl]) => s.add(new Option(lbl, val)));
        s.value = v[key];
        s.onchange = () => (v[key] = s.value);
        td.appendChild(s);
      } else {
        const inp = document.createElement("input");
        inp.className = "cell-edit";
        inp.value = v[key] ?? (kind === "number" ? 0 : "");
        inp.onchange = () =>
          (v[key] =
            kind === "number" ? parseFloat(inp.value) || 0 : inp.value.trim());
        td.appendChild(inp);
      }
      tr.appendChild(td);
    };
    addCell("id", "text");
    addCell("name", "text");
    addCell("var_type", "type");
    addCell("unit", "text");
    addCell("lower_bound", "number");
    addCell("upper_bound", "number");
    addCell("obj_coeff", "number");
    addCell("quad_coeff", "number");
    const tdDel = document.createElement("td");
    const b = document.createElement("button");
    b.className = "btn btn-outline small";
    b.textContent = "×";
    b.onclick = () => {
      m.variables.splice(idx, 1);
      renderUniversalEditor();
    };
    tdDel.appendChild(b);
    tr.appendChild(tdDel);
    vTb.appendChild(tr);
  });
  vTbl.appendChild(vTb);
  vWrap.innerHTML = "";
  vWrap.appendChild(vTbl);

  // Constraints table
  const cWrap = $("univ-cons-wrap");
  const cTbl = document.createElement("table");
  cTbl.className = "grid-table";
  cTbl.innerHTML = `<thead><tr><th>ID</th><th>Правило / Ограничение</th><th>Знак</th><th>Лимит</th><th>Коэффициенты (ID:вес)</th><th></th></tr></thead>`;
  const cTb = document.createElement("tbody");
  m.constraints.forEach((c, idx) => {
    const tr = document.createElement("tr");
    const addInp = (key, kind) => {
      const td = document.createElement("td");
      if (kind === "op") {
        const s = document.createElement("select");
        s.className = "cell-edit";
        ["<=", ">=", "=="].forEach((op) => s.add(new Option(op, op)));
        s.value = c[key];
        s.onchange = () => (c[key] = s.value);
        td.appendChild(s);
      } else {
        const inp = document.createElement("input");
        inp.className = "cell-edit";
        inp.value =
          kind === "coeffs" ? formatCoeffString(c[key]) : (c[key] ?? "");
        inp.onchange = () => {
          if (kind === "coeffs") c[key] = parseCoeffString(inp.value);
          else if (kind === "number") c[key] = parseFloat(inp.value) || 0;
          else c[key] = inp.value.trim();
        };
        td.appendChild(inp);
      }
      tr.appendChild(td);
    };
    addInp("id", "text");
    addInp("name", "text");
    addInp("operator", "op");
    addInp("rhs", "number");
    addInp("coefficients", "coeffs");
    const tdDel = document.createElement("td");
    const b = document.createElement("button");
    b.className = "btn btn-outline small";
    b.textContent = "×";
    b.onclick = () => {
      m.constraints.splice(idx, 1);
      renderUniversalEditor();
    };
    tdDel.appendChild(b);
    tr.appendChild(tdDel);
    cTb.appendChild(tr);
  });
  cTbl.appendChild(cTb);
  cWrap.innerHTML = "";
  cWrap.appendChild(cTbl);
}

function syncUniversalModelFromInputs() {
  state.universalModel.name = $("univ-name").value.trim() || "Бизнес-модель";
  state.universalModel.domain_category = $("univ-domain").value || "general";
  state.universalModel.version_tag = $("univ-version").value || "План";
  state.universalModel.sense = $("univ-sense").value;
}

function renderUniversalResult(res) {
  state.universalLastResult = res;
  const stRu = ruMap(STATUS_RU, res.status);
  $("univ-status-bar").textContent =
    `${stRu} • ${res.solver_engine} • Цель=${fmtCost(res.objective_value)} (${res.runtime_sec}с)`;
  $("univ-result-card").classList.remove("hidden");
  $("univ-tornado-wrap")?.classList.add("hidden");
  $("univ-mc-wrap")?.classList.add("hidden");
  $("univ-variance-wrap")?.classList.add("hidden");
  $("univ-res-sub").textContent =
    `Решатель: ${res.solver_engine} • Статус: ${stRu} • Значение цели: ${fmtCost(res.objective_value)} • Время: ${res.runtime_sec}с`;
  $("univ-insights").innerHTML = res.bottleneck_insights
    .map(
      (msg) =>
        `<div class="tag tag-warn" style="padding:6px 10px;white-space:normal;">${esc(msg)}</div>`,
    )
    .join("");

  const vTb = $("univ-res-vars-tbody");
  vTb.innerHTML = "";
  for (const v of res.variables) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${esc(v.name)}</strong> <span class="muted mono">(${esc(v.id)})</span></td>
      <td>${esc(VAR_TYPE_RU[v.var_type] || v.var_type)}</td>
      <td class="mono"><strong>${v.value}</strong> ${esc(v.unit || "")}</td>
      <td class="mono">[${v.lower_bound}; ${v.upper_bound}]</td>
      <td class="mono">${fmtCost(v.contribution)}</td>
      <td><span class="tag ${v.bound_status === "INTERIOR" ? "tag-ok" : "tag-neutral"}">${esc(ruMap(BOUND_STATUS_RU, v.bound_status))}</span></td>
    `;
    vTb.appendChild(tr);
  }

  const cTb = $("univ-res-cons-tbody");
  cTb.innerHTML = "";
  for (const c of res.constraints) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${esc(c.name)}</strong></td>
      <td class="mono">${c.lhs}</td>
      <td class="mono">${esc(c.operator)} ${c.rhs}</td>
      <td class="mono">${c.utilization_pct}% ${c.is_binding ? '<span class="tag tag-err">УЗКОЕ МЕСТО</span>' : ""}</td>
      <td class="mono">${c.shadow_price !== null ? c.shadow_price : "—"}</td>
    `;
    cTb.appendChild(tr);
  }
}

async function solveUniversal() {
  syncUniversalModelFromInputs();
  $("univ-status-bar").textContent = "Расчёт оптимума...";
  try {
    const res = await apiFetch("/api/universal/solve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(state.universalModel),
    });
    await loadScriptLogs();
    renderUniversalResult(res);
    toast(`Оптимум найден: ${fmtCost(res.objective_value)}`);
  } catch (err) {
    $("univ-status-bar").textContent = "Ошибка";
    toast(err.message, "err");
  }
}

async function saveUniversalModel() {
  syncUniversalModelFromInputs();
  $("univ-status-bar").textContent = "Сохранение и расчёт сценария...";
  const payload = { ...state.universalModel };
  if (payload.id && payload.version_num) {
    payload.expected_version = payload.version_num;
  }
  try {
    const data = await apiFetch("/api/universal/models?solve_now=true", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.universalModel = data.model;
    renderUniversalEditor();
    if (data.result) renderUniversalResult(data.result);
    await loadUniversalScenarios(data.model.id);
    await loadScriptLogs();
    await loadCockpit();
    toast(`Модель сохранена (${data.model.version_tag})`);
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadUniversalScenarios(modelId) {
  if (!modelId) {
    $("univ-scenarios-wrap").classList.add("hidden");
    return;
  }
  const list = await apiFetch(
    `/api/universal/models/${encodeURIComponent(modelId)}/scenarios`,
  );
  const wrap = $("univ-scenarios-wrap");
  const tb = $("univ-scenarios-tbody");
  const selA = $("univ-cmp-a");
  const selB = $("univ-cmp-b");
  tb.innerHTML = "";
  selA.innerHTML = "";
  selB.innerHTML = "";
  $("univ-compare-wrap").classList.add("hidden");
  if (!list.length) {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");
  for (const s of list) {
    const lbl = `${s.version_tag} (${fmtCost(s.objective_value)})`;
    selA.add(new Option(lbl, s.scenario_id));
    selB.add(new Option(lbl, s.scenario_id));
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${esc(s.version_tag)}</strong></td>
      <td><span class="tag ${s.status === "OPTIMAL" ? "tag-ok" : "tag-warn"}">${esc(ruMap(STATUS_RU, s.status))}</span></td>
      <td class="mono">${esc(s.solver_engine)}</td>
      <td class="mono"><strong>${fmtCost(s.objective_value)}</strong></td>
      <td class="mono">${s.runtime_sec}с</td>
      <td class="mono">${new Date(s.created_at).toLocaleString("ru-RU")}</td>
      <td class="mono">${s.has_snapshot ? `<button class="btn btn-outline small" data-restore-scn="${esc(s.scenario_id)}">↩ Откатить</button>` : "—"}</td>
    `;
    const rBtn = tr.querySelector("[data-restore-scn]");
    if (rBtn) {
      rBtn.onclick = async () => {
        try {
          const out = await apiFetch(
            `/api/universal/models/${encodeURIComponent(modelId)}/scenarios/${encodeURIComponent(s.scenario_id)}/restore`,
            { method: "POST" },
          );
          state.universalModel = out.model;
          renderUniversalEditor();
          if (out.result) renderUniversalResult(out.result);
          await loadUniversalScenarios(modelId);
          await loadScriptLogs();
          toast(
            `Модель откачена к снимку «${s.version_tag}» (теперь v${out.model.version_num})`,
          );
        } catch (err) {
          toast(err.message, "err");
        }
      };
    }
    tb.appendChild(tr);
  }
  if (list.length >= 2) {
    selA.selectedIndex = 1;
    selB.selectedIndex = 0;
  }
}

async function compareUniversalScenarios() {
  const modelId = state.universalModel?.id;
  const scA = $("univ-cmp-a").value;
  const scB = $("univ-cmp-b").value;
  if (!modelId || !scA || !scB) return;
  try {
    const cmp = await apiFetch(
      `/api/universal/models/${encodeURIComponent(modelId)}/compare?scenario_a=${encodeURIComponent(scA)}&scenario_b=${encodeURIComponent(scB)}`,
    );
    $("univ-compare-wrap").classList.remove("hidden");
    $("univ-cmp-hdr-a").textContent =
      `${cmp.version_a} (${fmtCost(cmp.objective_a)})`;
    $("univ-cmp-hdr-b").textContent =
      `${cmp.version_b} (${fmtCost(cmp.objective_b)})`;
    const tb = $("univ-compare-tbody");
    tb.innerHTML = "";
    for (const row of cmp.variables_delta) {
      const cls =
        row.delta > 0 ? "text-ok" : row.delta < 0 ? "tag-err" : "muted";
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><strong>${esc(row.name)}</strong> <span class="muted mono">(${esc(row.var_id)})</span></td>
        <td class="mono">${row.val_a} ${esc(row.unit)}</td>
        <td class="mono">${row.val_b} ${esc(row.unit)}</td>
        <td class="mono ${cls}"><strong>${row.delta > 0 ? "+" : ""}${row.delta}</strong></td>
        <td class="mono">${row.delta_pct !== null ? `${row.delta_pct > 0 ? "+" : ""}${row.delta_pct}%` : "—"}</td>
      `;
      tb.appendChild(tr);
    }
    toast(
      `Дельта цели: ${cmp.objective_delta > 0 ? "+" : ""}${fmtCost(cmp.objective_delta)}`,
    );
  } catch (err) {
    toast(err.message, "err");
  }
}

async function exportUniversalXlsx() {
  syncUniversalModelFromInputs();
  try {
    const token = localStorage.getItem("optiforge_api_token") || "";
    const hdrs = { "Content-Type": "application/json" };
    if (token) hdrs.Authorization = `Bearer ${token}`;
    const res = await fetch("/api/universal/export-xlsx", {
      method: "POST",
      headers: hdrs,
      body: JSON.stringify(state.universalModel),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${state.universalModel.name || "optiforge_model"}.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
    toast("Книга модели выгружена в .XLSX");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function importUniversalXlsx(file) {
  try {
    const fd = new FormData();
    fd.append("file", file);
    const model = await apiFetch("/api/universal/import-xlsx", {
      method: "POST",
      body: fd,
    });
    state.universalModel = model;
    renderUniversalEditor();
    await loadScriptLogs();
    toast(`Модель «${model.name}» импортирована из Excel`);
  } catch (err) {
    toast(err.message, "err");
  }
}

function getLlmConfig() {
  return {
    enabled: Boolean($("llm-enabled").checked),
    base_url: $("llm-base-url").value.trim() || "http://127.0.0.1:11434/v1",
    model_name: $("llm-model").value.trim() || "qwen2.5:14b",
    api_key: $("llm-api-key").value.trim(),
  };
}

function persistLlmConfigUI() {
  localStorage.setItem("optiforge_llm_cfg", JSON.stringify(getLlmConfig()));
}

function loadLlmConfigUI() {
  try {
    const raw = localStorage.getItem("optiforge_llm_cfg");
    if (!raw) return;
    const cfg = JSON.parse(raw);
    $("llm-enabled").checked = Boolean(cfg.enabled);
    if (cfg.base_url) $("llm-base-url").value = cfg.base_url;
    if (cfg.model_name) $("llm-model").value = cfg.model_name;
    if (cfg.api_key) $("llm-api-key").value = cfg.api_key;
  } catch {
    /* ignore */
  }
}

async function runUniversalCopilot() {
  if (!state.universalLastResult) {
    return toast("Сначала запустите расчёт оптимума", "err");
  }
  try {
    const memo = await apiFetch("/api/copilot/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model_id: state.universalModel.id || null,
        dataset_id: state.activeDataset?.id || null,
        solve_result: state.universalLastResult,
        llm_config: getLlmConfig(),
      }),
    });
    const box = $("univ-copilot-memo");
    box.classList.remove("hidden");
    box.innerHTML = `
      <div><strong>${esc(memo.headline)}</strong> <span class="tag tag-neutral mono">${esc(memo.mode)}</span></div>
      <div style="font-size:12.5px;">${esc(memo.narrative)}</div>
      <div><strong>Ключевые факты:</strong><ul>${memo.key_findings.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
      <div><strong>План действий директора:</strong><ul>${memo.action_plan.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
      <div><strong>Риски:</strong><ul>${memo.risk_alerts.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
    `;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function buildModelWithCopilot() {
  const prompt = $("ai-prompt-input").value.trim();
  if (prompt.length < 5) {
    return toast("Опишите бизнес-задачу хотя бы в нескольких словах", "err");
  }
  try {
    const out = await apiFetch("/api/copilot/build-model", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        domain_category: "general",
        llm_config: getLlmConfig(),
      }),
    });
    state.universalModel = out.model;
    switchSheet("universal");
    renderUniversalEditor();
    if (out.preview_result) renderUniversalResult(out.preview_result);
    await loadScriptLogs();
    toast(`ИИ-конструктор собрал модель (${out.mode})`);
  } catch (err) {
    toast(err.message, "err");
  }
}

async function openSavedUniversalModel(modelId) {
  try {
    const data = await apiFetch(
      `/api/universal/models/${encodeURIComponent(modelId)}`,
    );
    state.universalModel = data.model;
    switchSheet("universal");
    renderUniversalEditor();
    if (data.last_result) {
      renderUniversalResult(data.last_result);
    } else {
      $("univ-result-card").classList.add("hidden");
    }
    await loadUniversalScenarios(modelId);
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadCockpit() {
  try {
    const data = await apiFetch("/api/executive/cockpit");
    const hBadge = $("cockpit-health-badge");
    hBadge.className = `tag mono ${
      data.overall_health === "OK"
        ? "tag-ok"
        : data.overall_health === "WARN"
          ? "tag-warn"
          : "tag-err"
    }`;
    hBadge.textContent = `Здоровье контура: ${ruMap(STATUS_RU, data.overall_health)}`;
    $("cockpit-gain-badge").textContent = data.total_estimated_gain_label;

    const sigWrap = $("cockpit-signals");
    sigWrap.innerHTML = "";
    for (const s of data.signals) {
      const card = document.createElement("div");
      card.className = "signal-card";
      card.innerHTML = `
        <div class="signal-head">
          <span class="signal-title">${esc(s.title)}</span>
          <span class="signal-dot ${esc(s.status)}" title="${esc(s.status)}"></span>
        </div>
        <div class="signal-metric mono">${esc(s.primary_metric)}</div>
        <div class="signal-sub">${esc(s.subtext)}</div>
        <div class="signal-action">→ ${esc(s.recommended_action)}</div>
      `;
      card.onclick = () => {
        if (s.domain === "production") {
          switchSheet(data.aps_runs_count > 0 ? "gantt" : "home");
        } else if (s.model_id) {
          openSavedUniversalModel(s.model_id);
        } else {
          const tpl = state.universalTemplates.find(
            (t) => t.domain_category === s.domain,
          );
          if (tpl) {
            state.universalModel = JSON.parse(JSON.stringify(tpl));
            state.universalModel.id = null;
            switchSheet("universal");
            renderUniversalEditor();
            toast(`Открыт отраслевой шаблон «${tpl.name}»`);
          }
        }
      };
      sigWrap.appendChild(card);
    }

    $("cockpit-brief").innerHTML = `
      <strong>Вывод гибридного ИИ-директора:</strong>
      <ul style="margin:4px 0 0 16px;padding:0;">
        ${data.ai_executive_brief.map((line) => `<li>${esc(line)}</li>`).join("")}
      </ul>
    `;

    const bTb = $("cockpit-bottlenecks-tbody");
    bTb.innerHTML = "";
    if (!data.top_bottlenecks.length) {
      bTb.innerHTML = `<tr><td colspan="4" class="muted">Нет зафиксированных узких горлышек — запустите модели.</td></tr>`;
    } else {
      for (const b of data.top_bottlenecks) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td>${esc(b.source)}</td>
          <td><strong>${esc(b.constraint_name)}</strong><div class="muted">${esc(b.action_hint)}</div></td>
          <td class="mono">${b.utilization_pct}%</td>
          <td class="mono">${b.shadow_price !== null ? b.shadow_price : "—"}</td>
        `;
        bTb.appendChild(tr);
      }
    }

    const mTb = $("cockpit-models-tbody");
    mTb.innerHTML = "";
    if (!data.saved_models.length) {
      mTb.innerHTML = `<tr><td colspan="5" class="muted">Сохранённых моделей пока нет. Откройте шаблон и нажмите «💾 Сохранить в БД».</td></tr>`;
    } else {
      for (const m of data.saved_models) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><strong>${esc(m.name)}</strong></td>
          <td>${esc(DOMAIN_RU[m.domain_category] || m.domain_category)}</td>
          <td><span class="tag tag-neutral">${esc(m.version_tag)}</span></td>
          <td class="mono">${m.last_objective !== null ? fmtCost(m.last_objective) : "—"}</td>
          <td style="display:flex;gap:4px;">
            <button class="btn btn-outline small" data-open-id="${esc(m.id)}">Открыть</button>
            <button class="btn btn-outline small" data-del-id="${esc(m.id)}">×</button>
          </td>
        `;
        tr.querySelector(`[data-open-id="${esc(m.id)}"]`).onclick = () =>
          openSavedUniversalModel(m.id);
        tr.querySelector(`[data-del-id="${esc(m.id)}"]`).onclick = async () => {
          await apiFetch(`/api/universal/models/${encodeURIComponent(m.id)}`, {
            method: "DELETE",
          });
          await loadCockpit();
          toast("Модель удалена");
        };
        mTb.appendChild(tr);
      }
    }

    const wfInbox = $("cockpit-wf-inbox");
    if (wfInbox) {
      const pending = (data.saved_models || []).filter(
        (m) => m.workflow_status === "IN_REVIEW",
      );
      if (!pending.length) {
        wfInbox.classList.add("hidden");
        wfInbox.innerHTML = "";
      } else {
        wfInbox.classList.remove("hidden");
        wfInbox.innerHTML = `
          <div style="border:1px solid #fde68a;background:#fffbeb;border-radius:6px;padding:8px 10px;">
            <strong style="font-size:12px;color:#92400e;">📋 Задачи на согласование (${pending.length})</strong>
            <div style="display:flex;flex-direction:column;gap:4px;margin-top:6px;">
              ${pending
                .map(
                  (m) => `
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;background:#fff;border:1px solid #fef3c7;border-radius:4px;padding:5px 8px;font-size:12px;">
                    <span><strong>${esc(m.name)}</strong> <span class="muted">(${esc(DOMAIN_RU[m.domain_category] || m.domain_category)} • ${esc(m.version_tag)})</span></span>
                    <div style="display:flex;gap:4px;">
                      <button class="btn btn-primary small" data-wf-approve="${esc(m.id)}">✓ Утвердить</button>
                      <button class="btn btn-outline small" data-wf-open="${esc(m.id)}">Открыть</button>
                    </div>
                  </div>
                `,
                )
                .join("")}
            </div>
          </div>
        `;
        wfInbox.querySelectorAll("[data-wf-approve]").forEach((btn) =>
          btn.addEventListener("click", async () => {
            try {
              await apiFetch(
                `/api/universal/models/${encodeURIComponent(btn.dataset.wfApprove)}/workflow`,
                {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ status: "APPROVED" }),
                },
              );
              await loadCockpit();
              toast("Модель утверждена");
            } catch (err) {
              toast(err.message, "err");
            }
          }),
        );
        wfInbox
          .querySelectorAll("[data-wf-open]")
          .forEach((btn) =>
            btn.addEventListener("click", () =>
              openSavedUniversalModel(btn.dataset.wfOpen),
            ),
          );
      }
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function runIBPCascade() {
  const mult = parseFloat($("cascade-mult").value) || 1.0;
  const btn = $("btn-run-cascade");
  btn.disabled = true;
  btn.textContent = "Считаю контур...";
  try {
    const res = await apiFetch("/api/ibp/cascade/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenario_label: `Сквозной план (x${mult.toFixed(2)})`,
        sales_demand_multiplier: mult,
      }),
    });
    $("cascade-result-box").classList.remove("hidden");
    const stTag = $("cascade-status-tag");
    stTag.className = `tag mono ${res.is_all_feasible ? "tag-ok" : "tag-err"}`;
    stTag.textContent = res.is_all_feasible
      ? `БАЛАНС СОГЛАСОВАН (${res.total_runtime_sec}с)`
      : `РАЗРЫВ ЦЕПОЧКИ (${res.total_runtime_sec}с)`;
    $("cascade-ebitda").textContent = fmtCost(res.consolidated_ebitda_est);
    $("cascade-verdict").textContent = res.executive_verdict;

    const tb = $("cascade-steps-tbody");
    tb.innerHTML = "";
    for (const s of res.steps) {
      const cls =
        s.status === "OPTIMAL"
          ? "tag-ok"
          : s.status === "FEASIBLE"
            ? "tag-warn"
            : "tag-err";
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td class="mono"><strong>${s.step_order}</strong></td>
        <td><strong>${esc(s.title)}</strong><div class="muted mono">${esc(s.solver_engine)}</div></td>
        <td><div class="muted" style="white-space:normal;">${s.applied_links.map(esc).join("<br/>")}</div></td>
        <td><span class="tag ${cls}">${esc(ruMap(STATUS_RU, s.status))}</span></td>
        <td class="mono"><strong>${fmtCost(s.objective_value)}</strong><div class="muted">${esc(s.key_driver_summary)}</div></td>
        <td class="muted" style="white-space:normal;">${esc(s.bottleneck_note)}</td>
      `;
      tb.appendChild(tr);
    }
    await loadScriptLogs();
    toast(
      res.is_all_feasible
        ? `Сквозной каскад согласован: ~${fmtCost(res.consolidated_ebitda_est)} млн ₽`
        : "Внимание: выявлен разрыв цепочки каскада!",
      res.is_all_feasible ? "ok" : "err",
    );
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "▶ Запустить сквозной пересчёт компании";
  }
}

(async function init() {
  wireEvents();
  loadLlmConfigUI();
  try {
    await loadTemplates();
    await loadUniversalTemplates();
    renderUniversalEditor();
    await loadNeuralStatus();
    await loadScriptLogs();
    await loadCockpit();
    const hasDatasets = await loadDatasets();
    if (hasDatasets) {
      await runOptimization();
    }
  } catch (err) {
    toast(`Ошибка инициализации: ${err.message}`, "err");
  }
})();
