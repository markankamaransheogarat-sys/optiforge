/* OptiForge Enterprise Extension Module: IBP Link Editor, OLAP Formulas, Monte Carlo & RBAC */

(function initOptiForgeCockpitExt() {
  const byId = (id) => document.getElementById(id);
  const RU_STATUS = {
    OPTIMAL: "ОПТИМАЛЬНО",
    FEASIBLE: "ДОПУСТИМО",
    INFEASIBLE: "НЕСОВМЕСТИМО",
    OK: "ОК",
    ERROR: "ОШИБКА",
    IDLE: "ОЖИДАНИЕ",
    PASS: "ПРОЙДЕНО",
    WARN: "ВНИМАНИЕ",
    FAIL: "ОШИБКА",
    COMPLETED: "ЗАВЕРШЕНО",
    FAILED: "ОШИБКА",
  };
  const ROLE_RU = {
    director: "Директор",
    analyst: "Аналитик",
    viewer: "Наблюдатель",
  };
  const LEVEL_RU = {
    Year: "Год",
    Quarter: "Квартал",
  };
  const SEVERITY_RU = {
    critical: "КРИТИЧНО",
    warning: "ВНИМАНИЕ",
    info: "ИНФО",
  };
  const STEP_TYPE_RU = {
    run_dq_audit: "Аудит качества данных",
    run_ibp_cascade: "IBP-каскад холдинга",
    solve_hypercube: "Расчёт гиперкуба HiGHS",
    solve_active_hypercube: "Расчёт гиперкуба HiGHS",
    run_erp_pipeline: "Синхронизация и возврат в ERP",
    sync_aps_to_fpa: "Передача экономики цеха (APS) → FP&A",
  };
  const ruStatus = (s) => RU_STATUS[s] || s || "—";
  const DOMAINS = [
    ["sales_sop", "Продажи S&OP"],
    ["rail_fleet", "Вагоны ЖД"],
    ["logistics", "Склад/Закупки"],
    ["hr_wfm", "Персонал HR"],
    ["fpa", "FP&A БДДС"],
    ["banking", "Банк"],
  ];

  let ibpLinks = [];
  let olapFormulas = [];

  // ---------- 1. IBP Cross-Domain Link Editor ----------
  async function loadIbpLinksEditor() {
    try {
      ibpLinks = await apiFetch("/api/ibp/links");
      renderIbpLinksTable();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderIbpLinksTable() {
    const wrap = byId("ibp-links-table-wrap");
    if (!wrap) return;
    const tbl = document.createElement("table");
    tbl.className = "grid-table";
    tbl.innerHTML =
      "<thead><tr><th>Название связи</th><th>Источник</th><th>Метрика выхода</th><th>Приёмник</th><th>Лимит (ID)</th><th>Коэфф.</th><th>Сдвиг</th><th></th></tr></thead>";
    const tb = document.createElement("tbody");

    ibpLinks.forEach((lnk, idx) => {
      const tr = document.createElement("tr");

      const mkInput = (key, kind = "text") => {
        const td = document.createElement("td");
        const inp = document.createElement("input");
        inp.className = "cell-edit";
        inp.value = lnk[key] ?? (kind === "number" ? 0 : "");
        inp.onchange = () => {
          lnk[key] =
            kind === "number" ? parseFloat(inp.value) || 0 : inp.value.trim();
        };
        td.appendChild(inp);
        return td;
      };

      const mkDomainSel = (key) => {
        const td = document.createElement("td");
        const sel = document.createElement("select");
        sel.className = "cell-edit";
        DOMAINS.forEach(([v, lbl]) => sel.add(new Option(lbl, v)));
        sel.value = lnk[key];
        sel.onchange = () => (lnk[key] = sel.value);
        td.appendChild(sel);
        return td;
      };

      tr.appendChild(mkInput("name"));
      tr.appendChild(mkDomainSel("source_domain"));
      tr.appendChild(mkInput("source_metric"));
      tr.appendChild(mkDomainSel("target_domain"));
      tr.appendChild(mkInput("target_constraint_id"));
      tr.appendChild(mkInput("multiplier", "number"));
      tr.appendChild(mkInput("offset", "number"));

      const tdDel = document.createElement("td");
      const btn = document.createElement("button");
      btn.className = "btn btn-outline small";
      btn.textContent = "×";
      btn.onclick = () => {
        ibpLinks.splice(idx, 1);
        renderIbpLinksTable();
      };
      tdDel.appendChild(btn);
      tr.appendChild(tdDel);
      tb.appendChild(tr);
    });

    tbl.appendChild(tb);
    wrap.innerHTML = "";
    wrap.appendChild(tbl);
  }

  // ---------- 2. OLAP AST Calculated Formulas ----------
  window.renderOlapFormulas = function renderOlapFormulas(metrics) {
    const tbody = byId("olap-formulas-tbody");
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!metrics || !metrics.length) {
      tbody.innerHTML =
        '<tr><td colspan="6" class="muted" style="text-align:center;padding:10px;">Добавьте формулу по полям KPI (напр. <code>holding_cost + spoilage_cost</code>).</td></tr>';
      return;
    }
    for (const m of metrics) {
      const tr = document.createElement("tr");
      const valTxt = m.error
        ? `<span class="tag tag-err">${esc(m.error)}</span>`
        : `<strong>${fmtCost(m.value)}</strong>`;
      const cmpTxt = m.compare_value !== null ? fmtCost(m.compare_value) : "—";
      const dTxt =
        m.delta !== null
          ? `<span class="${m.delta <= 0 ? "text-ok" : "tag-err"}">${m.delta > 0 ? "+" : ""}${fmtCost(m.delta)}</span>`
          : "—";
      tr.innerHTML = `
        <td><strong>${esc(m.name)}</strong></td>
        <td class="mono">${esc(m.formula)}</td>
        <td class="mono">${valTxt}</td>
        <td class="mono">${cmpTxt}</td>
        <td class="mono">${dTxt}</td>
        <td><button class="btn btn-outline small" data-del-formula="${esc(m.name)}">×</button></td>
      `;
      tr.querySelector("[data-del-formula]").onclick = async () => {
        if (!state.activeDataset) return;
        olapFormulas = olapFormulas.filter((f) => f.name !== m.name);
        await apiFetch(
          `/api/olap/${encodeURIComponent(state.activeDataset.id)}/formulas`,
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(olapFormulas),
          },
        );
        await loadMultiCube();
      };
      tbody.appendChild(tr);
    }
  };

  async function addOlapFormula() {
    if (!state.activeDataset) {
      return toast("Сначала выберите модель производства", "err");
    }
    const name = byId("olap-formula-name").value.trim();
    const formula = byId("olap-formula-expr").value.trim();
    if (!name || !formula) {
      return toast("Укажите название и формулу", "err");
    }
    try {
      olapFormulas = await apiFetch(
        `/api/olap/${encodeURIComponent(state.activeDataset.id)}/formulas`,
      );
      olapFormulas.push({ name, formula });
      await apiFetch(
        `/api/olap/${encodeURIComponent(state.activeDataset.id)}/formulas`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(olapFormulas),
        },
      );
      byId("olap-formula-name").value = "";
      byId("olap-formula-expr").value = "";
      await loadMultiCube();
      toast(`Формула «${name}» рассчитана в Мультикубе`);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------- 3. Stochastic Monte Carlo P50/P95 Stress Test ----------
  async function runMonteCarlo() {
    if (!state.activeDataset) {
      return toast("Сначала выберите и рассчитайте модель цеха", "err");
    }
    const btn = byId("btn-run-montecarlo");
    btn.disabled = true;
    btn.textContent = "Симуляция 120 сценариев...";
    try {
      const rep = await apiFetch(
        `/api/schedule/${encodeURIComponent(state.activeDataset.id)}/montecarlo?simulations=120&duration_cv=0.15`,
        { method: "POST" },
      );
      const box = byId("montecarlo-box");
      box.classList.remove("hidden");
      const scoreCls =
        rep.resilience_score >= 80
          ? "tag-ok"
          : rep.resilience_score >= 55
            ? "tag-warn"
            : "tag-err";
      box.innerHTML = `
        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
          <strong>Стохастика Монте-Карло (${rep.simulations} прогонов, ±${Math.round(rep.duration_cv * 100)}%)</strong>
          <span class="tag ${scoreCls} mono">Индекс устойчивости: ${rep.resilience_score} / 100</span>
          <span class="mono">P50: <strong>${fmtCost(rep.p50_total_cost)} ₽</strong></span>
          <span class="mono">P95 риск: <strong>${fmtCost(rep.p95_total_cost)} ₽</strong></span>
          <span class="mono">P50 OTIF: <strong>${rep.p50_on_time_pct}%</strong></span>
        </div>
        <ul style="margin:4px 0 0 16px;padding:0;">
          ${rep.risk_notes.map((n) => `<li>${esc(n)}</li>`).join("")}
        </ul>
      `;
      toast(
        `Монте-Карло завершён: индекс устойчивости ${rep.resilience_score}/100`,
      );
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "🎲 Стресс-тест Монте-Карло (P95)";
    }
  }

  // ---------- 4. RBAC Auth & Token Manager ----------
  async function refreshAuthStatus() {
    try {
      const me = await apiFetch("/api/auth/me");
      const pill = byId("auth-role-badge");
      if (!pill) return;
      if (me.authenticated) {
        pill.textContent = `${me.username} (${ROLE_RU[me.role] || me.role})`;
      } else {
        pill.textContent = me.auth_required
          ? "Требуется вход"
          : "Роль: Локальная (Все права)";
      }
    } catch {
      /* ignore */
    }
  }

  async function doAuthAction(endpoint, includeRole = false) {
    const username = byId("auth-username").value.trim();
    const password = byId("auth-password").value;
    if (!username || !password) {
      return toast("Введите логин и пароль", "err");
    }
    if (username.length < 2) {
      return toast("Логин должен быть не короче 2 символов", "err");
    }
    if (password.length < 4) {
      return toast("Пароль должен быть не короче 4 символов", "err");
    }
    const body = { username, password };
    if (includeRole) body.role = byId("auth-role-select").value;
    try {
      const res = await apiFetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (res.token) {
        localStorage.setItem("optiforge_api_token", res.token);
        byId("auth-modal").classList.add("hidden");
        toast(`Вход выполнен: ${res.user.username} (${res.user.role})`);
      } else {
        toast(`Пользователь ${res.username} (${res.role}) сохранён`);
      }
      await refreshAuthStatus();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------- 5. Kinaxis 3-Scenario Parallel Matrix ----------
  async function runCascadeMatrix() {
    const btn = byId("btn-cascade-matrix");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Расчёт 3 сценариев...";
    }
    try {
      const mat = await apiFetch("/api/ibp/cascade/compare-matrix", {
        method: "POST",
      });
      const box = byId("cascade-matrix-box");
      const tbody = byId("cascade-matrix-tbody");
      if (!box || !tbody) return;
      box.classList.remove("hidden");

      const domainOrder = [
        "sales_sop",
        "rail_fleet",
        "logistics",
        "hr_wfm",
        "fpa",
      ];
      const byDomain = (scen, dom) =>
        (scen.steps || []).find((s) => s.domain_category === dom);

      tbody.innerHTML = domainOrder
        .map((dom) => {
          const title = (mat.domain_titles && mat.domain_titles[dom]) || dom;
          const cells = (mat.scenarios || [])
            .map((sc) => {
              const st = byDomain(sc, dom);
              if (!st) return "<td>—</td>";
              const cls = st.status === "OPTIMAL" ? "tag-ok" : "tag-warn";
              return `<td class="mono"><span class="tag ${cls}">${esc(ruStatus(st.status))}</span> <strong>${fmtCost(st.objective_value)}</strong></td>`;
            })
            .join("");
          return `<tr><td><strong>${esc(title)}</strong></td>${cells}</tr>`;
        })
        .join("");

      const footCells = (mat.scenarios || [])
        .map(
          (sc) =>
            `<td class="mono"><strong>${fmtCost(sc.consolidated_ebitda_est)} млн ₽</strong><br><span class="muted">${sc.is_all_feasible ? "Баланс ОК" : "Есть разрывы"}</span></td>`,
        )
        .join("");
      tbody.innerHTML += `<tr style="background:#f8fafc;border-top:2px solid #cbd5e1;"><td><strong>ИТОГО КОНТУРА</strong></td>${footCells}</tr>`;

      toast("Матрица 3 сценариев Kinaxis рассчитана");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Матрица 3 сценариев (Stress / Base / Upside)";
      }
    }
  }

  // ---------- 6. Value Driver Tree (o9 / Pigment) with Live What-If Sliders ----------
  let currentDriverTree = null;
  const vdtSliders = {};

  function renderVdtWaterfall(items, liveRoot) {
    const svg = byId("vdt-waterfall-svg");
    if (!svg || !items.length) return;
    const W = 820;
    const H = 175;
    const padL = 42;
    const padR = 16;
    const padT = 18;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const bars = [];
    let running = 0.0;
    for (const it of items) {
      const start = running;
      running += it.delta;
      bars.push({
        label: it.label,
        start,
        end: running,
        val: it.delta,
        total: false,
      });
    }
    bars.push({
      label: "EBITDA",
      start: 0,
      end: liveRoot,
      val: liveRoot,
      total: true,
    });

    let minV = 0;
    let maxV = 10;
    for (const b of bars) {
      minV = Math.min(minV, b.start, b.end);
      maxV = Math.max(maxV, b.start, b.end);
    }
    const span = Math.max(maxV - minV, 1.0);
    const yOf = (v) => padT + plotH - ((v - minV) / span) * plotH;
    const slotW = plotW / bars.length;
    const barW = Math.min(72, slotW * 0.62);

    const zeroY = yOf(0);
    let out = `<line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${W - padR}" y2="${zeroY.toFixed(1)}" stroke="#94a3b8" stroke-dasharray="3 3" />`;

    bars.forEach((b, idx) => {
      const x = padL + idx * slotW + (slotW - barW) / 2;
      const yTop = Math.min(yOf(b.start), yOf(b.end));
      const hRect = Math.max(3, Math.abs(yOf(b.end) - yOf(b.start)));
      const fill = b.total ? "#0f172a" : b.val >= 0 ? "#059669" : "#dc2626";
      const valTxt = `${b.total || b.val < 0 ? "" : "+"}${b.val.toFixed(1)}`;
      out += `<rect x="${x.toFixed(1)}" y="${yTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${hRect.toFixed(1)}" rx="3" fill="${fill}" />`;
      out += `<text x="${(x + barW / 2).toFixed(1)}" y="${Math.max(11, yTop - 4).toFixed(1)}" text-anchor="middle" font-size="10.5" font-family="JetBrains Mono, monospace" font-weight="600" fill="${fill}">${esc(valTxt)}</text>`;
      out += `<text x="${(x + barW / 2).toFixed(1)}" y="${H - 12}" text-anchor="middle" font-size="10" fill="#475569">${esc(b.label.slice(0, 14))}</text>`;
      if (idx < bars.length - 1) {
        const nextX = padL + (idx + 1) * slotW + (slotW - barW) / 2;
        const connY = yOf(b.end);
        out += `<line x1="${(x + barW).toFixed(1)}" y1="${connY.toFixed(1)}" x2="${nextX.toFixed(1)}" y2="${connY.toFixed(1)}" stroke="#cbd5e1" stroke-dasharray="2 2" />`;
      }
    });
    svg.innerHTML = out;
  }

  function recomputeDriverTreeLive() {
    if (!currentDriverTree) return;
    const nodes = currentDriverTree.nodes || [];
    const groups = nodes.filter((n) => n.parent_id === "ROOT_EBITDA");
    let rootDelta = 0;
    const waterfallItems = [];

    for (const g of groups) {
      const children = nodes.filter((n) => n.parent_id === g.id);
      let gLive = g.base_value;
      if (children.length > 0) {
        let childDeltaSum = 0;
        for (const c of children) {
          const pct = vdtSliders[c.id] || 0;
          const cLive = c.base_value * (1 + pct / 100);
          childDeltaSum += (cLive - c.base_value) * c.sign;
          const valEl = document.querySelector(`[data-vdt-val="${c.id}"]`);
          if (valEl) valEl.textContent = `${cLive.toFixed(2)} ${c.unit}`;
          const pctEl = document.querySelector(`[data-vdt-pct="${c.id}"]`);
          if (pctEl) pctEl.textContent = `${pct >= 0 ? "+" : ""}${pct}%`;
        }
        gLive = g.base_value + childDeltaSum;
      } else {
        const pct = vdtSliders[g.id] || 0;
        gLive = g.base_value * (1 + pct / 100);
        const pctEl = document.querySelector(`[data-vdt-pct="${g.id}"]`);
        if (pctEl) pctEl.textContent = `${pct >= 0 ? "+" : ""}${pct}%`;
      }
      rootDelta += (gLive - g.base_value) * g.sign;
      waterfallItems.push({
        label: g.label.split("(")[0].trim(),
        delta: gLive * g.sign,
      });
      const gEl = document.querySelector(`[data-vdt-grp="${g.id}"]`);
      if (gEl) {
        gEl.textContent = `${g.sign < 0 ? "−" : "+"}${gLive.toFixed(2)} ${g.unit}`;
      }
    }

    const liveRoot = currentDriverTree.root_ebitda + rootDelta;
    const rootValEl = byId("vdt-root-val");
    const rootDeltaEl = byId("vdt-root-delta");
    if (rootValEl) rootValEl.textContent = `${liveRoot.toFixed(2)} млн ₽`;
    if (rootDeltaEl) {
      rootDeltaEl.textContent = `Δ: ${rootDelta >= 0 ? "+" : ""}${rootDelta.toFixed(2)} млн ₽`;
      rootDeltaEl.className = `tag ${rootDelta > 0.01 ? "tag-ok" : rootDelta < -0.01 ? "tag-err" : ""} mono`;
    }
    renderVdtWaterfall(waterfallItems, liveRoot);
  }

  function renderDriverTree() {
    const grid = byId("vdt-grid");
    if (!grid || !currentDriverTree) return;
    const nodes = currentDriverTree.nodes || [];
    const groups = nodes.filter((n) => n.parent_id === "ROOT_EBITDA");

    grid.innerHTML = groups
      .map((g) => {
        const children = nodes.filter((n) => n.parent_id === g.id);
        const signBadge =
          g.sign > 0
            ? `<span class="tag tag-ok mono">+${g.base_value.toFixed(2)} ${esc(g.unit)}</span>`
            : `<span class="tag tag-warn mono">−${g.base_value.toFixed(2)} ${esc(g.unit)}</span>`;

        const leavesHtml =
          children.length > 0
            ? children
                .map((c) => {
                  const pct = vdtSliders[c.id] || 0;
                  return `
                <div class="vdt-leaf">
                  <div class="vdt-leaf-head">
                    <span>${esc(c.label)}</span>
                    <span class="mono" data-vdt-val="${esc(c.id)}">${c.base_value.toFixed(2)} ${esc(c.unit)}</span>
                  </div>
                  <div style="display:flex;gap:8px;align-items:center;">
                    <input type="range" min="-40" max="40" step="1" value="${pct}" data-vdt-slider="${esc(c.id)}" style="flex:1;" />
                    <span class="mono muted" style="min-width:44px;text-align:right;" data-vdt-pct="${esc(c.id)}">${pct >= 0 ? "+" : ""}${pct}%</span>
                  </div>
                </div>
              `;
                })
                .join("")
            : (() => {
                const pct = vdtSliders[g.id] || 0;
                return `
                <div class="vdt-leaf">
                  <div class="vdt-leaf-head">
                    <span>What-If драйвер: ${esc(g.formula_hint || g.label)}</span>
                    <span class="mono muted" data-vdt-pct="${esc(g.id)}">${pct >= 0 ? "+" : ""}${pct}%</span>
                  </div>
                  <input type="range" min="-40" max="40" step="1" value="${pct}" data-vdt-slider="${esc(g.id)}" style="width:100%;" />
                </div>
              `;
              })();

        return `
          <div class="vdt-branch">
            <div class="vdt-branch-head">
              <div>
                <div style="font-weight:700;font-size:13px;">${esc(g.label)}</div>
                <div class="muted" style="font-size:11px;">${esc(g.formula_hint || "")}</div>
              </div>
              <div class="mono" data-vdt-grp="${esc(g.id)}">${signBadge}</div>
            </div>
            ${leavesHtml}
          </div>
        `;
      })
      .join("");

    grid.querySelectorAll("input[data-vdt-slider]").forEach((inp) => {
      inp.addEventListener("input", () => {
        vdtSliders[inp.dataset.vdtSlider] = Number(inp.value) || 0;
        recomputeDriverTreeLive();
      });
    });

    recomputeDriverTreeLive();
  }

  async function loadDriverTree(resetSliders = false) {
    try {
      if (resetSliders) {
        Object.keys(vdtSliders).forEach((k) => delete vdtSliders[k]);
      }
      currentDriverTree = await apiFetch("/api/executive/driver-tree");
      renderDriverTree();
    } catch {
      /* optional on cold start */
    }
  }

  // ---------- 7. Immutable Audit Trail ----------
  async function loadAuditTrail() {
    const tbody = byId("audit-trail-tbody");
    if (!tbody) return;
    try {
      const rows = await apiFetch("/api/audit-trail?limit=30");
      if (!rows || !rows.length) {
        tbody.innerHTML =
          '<tr><td colspan="5" class="muted">Журнал изменений пока пуст</td></tr>';
        return;
      }
      const ACTION_RU = {
        CREATE_MODEL: "Создание модели",
        UPDATE_MODEL: "Обновление модели",
        CREATE_CUBE: "Создание куба",
        UPDATE_CUBE: "Обновление куба",
        WORKFLOW_STATUS: "Смена статуса",
        RESTORE_SNAPSHOT: "Откат снимка",
        COMMENT: "Комментарий",
        ISSUE_API_KEY: "Выпуск API-ключа",
        REVOKE_API_KEY: "Отзыв API-ключа",
      };
      const ENTITY_RU = {
        universal_model: "Бизнес-модель",
        hypercube: "Гиперкуб",
        api_key: "API-ключ",
      };
      const translateWfTags = (txt) =>
        String(txt || "")
          .replaceAll("[DRAFT]", "[ЧЕРНОВИК]")
          .replaceAll("[IN_REVIEW]", "[НА СОГЛАСОВАНИИ]")
          .replaceAll("[APPROVED]", "[УТВЕРЖДЕНО]")
          .replaceAll("[LOCKED]", "[ЗАБЛОКИРОВАНО]");
      tbody.innerHTML = rows
        .map(
          (r) => `
          <tr>
            <td class="mono muted">${esc((r.created_at || "").replace("T", " ").slice(0, 19))}</td>
            <td><strong>${esc(r.actor)}</strong></td>
            <td><span class="tag">${esc(ACTION_RU[r.action] || r.action)}</span></td>
            <td>${esc(ENTITY_RU[r.entity_type] || r.entity_type)} <span class="mono muted">(${esc(r.field || r.entity_id)})</span></td>
            <td class="mono">${esc(translateWfTags(r.old_value))} → <strong>${esc(translateWfTags(r.new_value))}</strong></td>
          </tr>
        `,
        )
        .join("");
    } catch {
      /* ignore */
    }
  }

  // ---------- 8. OptiFlow Governance Workflow & Breakback (Constructor) ----------
  async function transitionWorkflow() {
    if (!state.universalModel || !state.universalModel.id) {
      return toast("Сначала выберите или сохраните модель в реестре", "err");
    }
    const targetStatus = byId("univ-wf-select")?.value;
    if (!targetStatus) return;
    try {
      const updated = await apiFetch(
        `/api/universal/models/${encodeURIComponent(state.universalModel.id)}/workflow`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: targetStatus }),
        },
      );
      state.universalModel = updated;
      if (typeof renderUniversalEditor === "function") renderUniversalEditor();
      await loadAuditTrail();
      toast(`Статус модели: ${updated.workflow_status}`);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  let lastBreakbackRep = null;

  async function runTopDownBreakback() {
    if (!state.universalModel) {
      return toast("Откройте или выберите шаблон модели", "err");
    }
    const target = Number(byId("breakback-target")?.value);
    if (!Number.isFinite(target)) {
      return toast("Введите целевой итог (число)", "err");
    }
    const mode = byId("breakback-mode")?.value || "proportional";
    const currentValues = {};
    if (state.universalLastResult && state.universalLastResult.variables) {
      for (const vr of state.universalLastResult.variables) {
        currentValues[vr.id] = vr.value;
      }
    }

    try {
      const rep = await apiFetch("/api/universal/breakback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model: state.universalModel,
          current_values: currentValues,
          target_total: target,
          mode,
        }),
      });
      lastBreakbackRep = rep;
      const wrap = byId("breakback-wrap");
      const tbody = byId("breakback-tbody");
      if (wrap) wrap.classList.remove("hidden");
      byId("btn-breakback-apply")?.classList.remove("hidden");
      if (tbody) {
        tbody.innerHTML = (rep.allocations || [])
          .map(
            (a) => `
            <tr>
              <td><strong>${esc(a.name)}</strong> <span class="muted mono">${esc(a.id)}</span></td>
              <td class="mono">${a.old_value} ${esc(a.unit)}</td>
              <td class="mono"><strong>${a.new_value} ${esc(a.unit)}</strong></td>
              <td class="mono">${a.delta >= 0 ? "+" : ""}${a.delta}</td>
              <td>${a.clamped_by_bound ? '<span class="tag tag-warn">Ограничено границей</span>' : '<span class="tag tag-ok">OK</span>'}</td>
            </tr>
          `,
          )
          .join("");
      }
      toast(
        `Breakback распределён: ${rep.achieved_total} из ${rep.requested_total} (остаток ${rep.residual})`,
      );
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function applyBreakbackToModel() {
    if (!lastBreakbackRep || !state.universalModel) return;
    const byVarId = {};
    for (const a of lastBreakbackRep.allocations || []) {
      byVarId[a.id] = a.new_value;
    }
    for (const v of state.universalModel.variables || []) {
      if (v.id in byVarId) {
        v.lower_bound = byVarId[v.id];
        v.upper_bound = byVarId[v.id];
      }
    }
    if (typeof renderUniversalEditor === "function") renderUniversalEditor();
    toast("Значения Breakback зафиксированы в границах [LB=UB] модели");
  }

  function wireExtensions() {
    byId("btn-cascade-matrix")?.addEventListener("click", runCascadeMatrix);
    byId("btn-vdt-reload")?.addEventListener("click", () =>
      loadDriverTree(true),
    );
    byId("btn-audit-refresh")?.addEventListener("click", loadAuditTrail);
    byId("btn-univ-wf-set")?.addEventListener("click", transitionWorkflow);
    byId("btn-breakback-run")?.addEventListener("click", runTopDownBreakback);
    byId("btn-breakback-apply")?.addEventListener(
      "click",
      applyBreakbackToModel,
    );
    byId("btn-cockpit-refresh")?.addEventListener("click", () => {
      loadDriverTree(false);
      loadAuditTrail();
      loadControlTowerAlerts();
    });
    byId("btn-demo-holding")?.addEventListener("click", async () => {
      const btn = byId("btn-demo-holding");
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Разворачиваю холдинг...";
      }
      try {
        const rep = await apiFetch("/api/onboarding/demo-holding", {
          method: "POST",
        });
        if (typeof loadDatasets === "function")
          await loadDatasets(rep.dataset_id);
        if (typeof loadCockpit === "function") await loadCockpit();
        if (typeof loadUniversalModels === "function")
          await loadUniversalModels();
        await loadDriverTree(true);
        await loadAuditTrail();
        await loadSavedHypercubes();
        await loadControlTowerAlerts();
        toast(
          `Демо-холдинг запущен: ${rep.hypercubes.length} связанных N-D куба + APS цех`,
        );
      } catch (err) {
        toast(err.message, "err");
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "🚀 Демо-холдинг (1 клик)";
        }
      }
    });
    document
      .querySelectorAll(
        '.wb-tab[data-sheet="cockpit"], .menu-trigger[data-jump="cockpit"]',
      )
      .forEach((el) => {
        el.addEventListener("click", () => {
          loadDriverTree(false);
          loadAuditTrail();
        });
      });

    byId("btn-toggle-ibp-links")?.addEventListener("click", async () => {
      const panel = byId("ibp-links-panel");
      panel.classList.toggle("hidden");
      if (!panel.classList.contains("hidden")) {
        await loadIbpLinksEditor();
      }
    });

    byId("btn-ibp-add-link")?.addEventListener("click", () => {
      ibpLinks.push({
        id: `L_CUSTOM_${ibpLinks.length + 1}`,
        name: "Новая связь между моделями",
        source_domain: "sales_sop",
        source_metric: "sum_vars",
        target_domain: "fpa",
        target_constraint_id: "CAP_SUPPLY",
        multiplier: 1.0,
        offset: 0.0,
      });
      renderIbpLinksTable();
    });

    byId("btn-ibp-save-links")?.addEventListener("click", async () => {
      try {
        ibpLinks = await apiFetch("/api/ibp/links", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(ibpLinks),
        });
        toast(`Сохранено ${ibpLinks.length} связей IBP-графа`);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    byId("btn-olap-add-formula")?.addEventListener("click", addOlapFormula);
    initOnboardingTourAndCoreBadge();
    byId("btn-run-montecarlo")?.addEventListener("click", runMonteCarlo);
    byId("btn-explain-schedule")?.addEventListener("click", runExplainSchedule);
    byId("btn-toggle-whatif")?.addEventListener("click", () => {
      byId("whatif-box")?.classList.toggle("hidden");
    });
    byId("btn-run-whatif")?.addEventListener("click", () => runWhatIfStress());
    document.querySelectorAll("[data-whatif-preset]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const p = btn.dataset.whatifPreset;
        const downEl = byId("whatif-down-hrs");
        const matEl = byId("whatif-mat-pct");
        const rushEl = byId("whatif-rush-pct");
        const setupEl = byId("whatif-setup-pct");
        if (downEl) downEl.value = p === "outage" ? "8" : "0";
        if (matEl) matEl.value = p === "mat20" ? "20" : "0";
        if (rushEl) rushEl.value = p === "rush30" ? "30" : "0";
        if (setupEl) setupEl.value = p === "setup30" ? "-30" : "0";
        runWhatIfStress(btn.textContent.trim());
      }),
    );
    byId("btn-gantt-sync-fpa")?.addEventListener("click", syncApsScheduleToFpa);
    byId("btn-run-pareto")?.addEventListener("click", runParetoFrontier);

    byId("btn-auth-open")?.addEventListener("click", () => {
      byId("auth-raw-token").value =
        localStorage.getItem("optiforge_api_token") || "";
      byId("auth-modal").classList.remove("hidden");
      loadServiceApiKeys();
    });
    byId("btn-api-key-create")?.addEventListener("click", createServiceApiKey);
    byId("btn-close-auth")?.addEventListener("click", () =>
      byId("auth-modal").classList.add("hidden"),
    );
    byId("btn-auth-login")?.addEventListener("click", () =>
      doAuthAction("/api/auth/login"),
    );
    byId("btn-auth-bootstrap")?.addEventListener("click", () =>
      doAuthAction("/api/auth/register-initial"),
    );
    byId("btn-auth-create-user")?.addEventListener("click", () =>
      doAuthAction("/api/auth/users", true),
    );
    byId("btn-auth-ws-role")?.addEventListener("click", async () => {
      const username = byId("auth-username").value.trim();
      const role = byId("auth-role-select").value;
      const ws = localStorage.getItem("optiforge_workspace_id") || "default";
      if (!username) return toast("Введите логин пользователя", "err");
      try {
        const out = await apiFetch("/api/auth/workspace-roles", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, workspace_id: ws, role }),
        });
        toast(
          `Назначено право ${out.role} для ${out.username} в контуре ${out.workspace_id}`,
        );
      } catch (err) {
        toast(err.message, "err");
      }
    });
    byId("btn-auth-logout")?.addEventListener("click", async () => {
      try {
        await apiFetch("/api/auth/logout", { method: "POST" });
      } catch {
        /* ignore */
      }
      localStorage.removeItem("optiforge_api_token");
      await refreshAuthStatus();
      toast("Сессия закрыта и токен отозван");
    });
    byId("btn-auth-save-token")?.addEventListener("click", async () => {
      const tok = byId("auth-raw-token").value.trim();
      if (tok) localStorage.setItem("optiforge_api_token", tok);
      else localStorage.removeItem("optiforge_api_token");
      byId("auth-modal").classList.add("hidden");
      await refreshAuthStatus();
      toast("API-токен обновлён");
    });

    refreshAuthStatus();
    loadDriverTree(false);
    loadAuditTrail();
    loadWorkspaces();
    loadHypercubePresets();
    loadSavedHypercubes();
    loadArchCanvas();

    // ---------- 9. Multi-Tenant Workspaces & SaaS Architecture ----------
    byId("ws-select")?.addEventListener("change", async (e) => {
      const ws = e.target.value || "default";
      localStorage.setItem("optiforge_workspace_id", ws);
      toast(`Переключён воркспейс: ${ws}`);
      if (typeof loadDatasets === "function") await loadDatasets();
      if (typeof loadCockpit === "function") await loadCockpit();
      if (typeof loadUniversalModels === "function")
        await loadUniversalModels();
      await loadDriverTree(true);
      await loadAuditTrail();
      await loadSavedHypercubes();
      await loadArchCanvas();
      await loadControlTowerAlerts();
      connectWorkspaceRealtimeWs();
    });

    byId("btn-ws-new")?.addEventListener("click", async () => {
      const rawId = window.prompt(
        "ID нового контура (латиница/цифры, например factory_ural):",
        "ural_plant",
      );
      if (!rawId) return;
      const rawName = window.prompt("Название бизнес-контура:", rawId);
      try {
        const created = await apiFetch("/api/workspaces", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: rawId, name: rawName || rawId }),
        });
        localStorage.setItem("optiforge_workspace_id", created.id);
        await loadWorkspaces();
        if (typeof loadDatasets === "function") await loadDatasets();
        if (typeof loadCockpit === "function") await loadCockpit();
        if (typeof loadUniversalModels === "function")
          await loadUniversalModels();
        await loadDriverTree(true);
        await loadAuditTrail();
        await loadSavedHypercubes();
        await loadArchCanvas();
        toast(`Создан и выбран контур «${created.name}»`);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    byId("btn-saas-arch")?.addEventListener("click", async () => {
      try {
        const [info, diag, arts] = await Promise.all([
          apiFetch("/api/system/architecture"),
          apiFetch("/api/system/diagnostics"),
          apiFetch("/api/storage/artifacts").catch(() => []),
        ]);
        const pre = byId("saas-arch-info");
        if (pre) {
          const redisInfo = diag.redis_status?.configured
            ? diag.redis_status.ws_pubsub_connected
              ? "ПОДКЛЮЧЁН (Pub/Sub + Задачи)"
              : "Настроен (офлайн, локальный режим)"
            : "Не задан (локальная память)";
          const s3Info = diag.object_store?.s3_enabled
            ? `S3 (${diag.object_store.bucket})`
            : `Локальный диск (${diag.object_store?.artifact_count ?? 0} файлов)`;
          const migs = (diag.schema_migrations || [])
            .map((m) => m.version)
            .join(", ");
          pre.textContent =
            `Статус системы:   ${diag.status === "healthy" ? "Исправно" : diag.status} (HiGHS LP тест: ${diag.highs_lp_benchmark_ms} мс)\n` +
            `Стек среды:       Python ${diag.python_version} • SciPy ${diag.scipy_version}\n` +
            `Хранилище БД:     ${info.storage_active} (SQLite БД: ${diag.sqlite_db_kb} КБ | Свободно на диске: ${diag.disk_free_gb} ГБ)\n` +
            `PostgreSQL DSN:   ${info.database_url_configured ? "НАСТРОЕНО" : "Не задано (используется SQLite WAL)"}\n` +
            `Redis Pub/Sub:    ${redisInfo}\n` +
            `ObjectStore:      ${s3Info}\n` +
            `Миграции БД:      [${migs || "—"}]\n` +
            `SSO-авторизация:  ${info.sso_enabled ? info.sso_header : "Выкл. (Bearer / Сессии RBAC)"}\n` +
            `Контуры (Tenants): ${info.workspaces_count} • Активных WS-подключений: ${diag.ws_workspace_peers}\n` +
            `Пул воркеров:     макс. ${info.max_workers} потоков/процессов • Активных задач APS: ${diag.active_aps_jobs}\n\n` +
            `--- PostgreSQL SaaS DDL миграций ---\n${info.postgres_ddl}`;
        }
        const aTb = byId("saas-artifacts-tbody");
        if (aTb) {
          aTb.innerHTML = (arts || []).length
            ? arts
                .map(
                  (a) => `
                  <tr>
                    <td class="mono">${esc(a.object_key)}</td>
                    <td>${esc(a.category)}</td>
                    <td class="mono">${Math.round((a.size_bytes || 0) / 1024)} КБ</td>
                    <td class="mono">${esc(a.storage_backend)}</td>
                    <td class="mono">${esc((a.created_at || "").replace("T", " ").slice(0, 19))}</td>
                  </tr>
                `,
                )
                .join("")
            : '<tr><td colspan="5" class="muted">Сохранённых артефактов (XLSX / Board Pack) пока нет</td></tr>';
        }
        byId("saas-modal")?.classList.remove("hidden");
      } catch (err) {
        toast(err.message, "err");
      }
    });
    byId("btn-pg-sync-now")?.addEventListener("click", async () => {
      try {
        const res = await apiFetch("/api/system/postgres-sync", {
          method: "POST",
        });
        toast(
          `Репликация в PostgreSQL завершена: кубов=${res.hypercubes ?? 0}, моделей=${res.universal_models ?? 0}`,
        );
      } catch (err) {
        toast(err.message, "err");
      }
    });
    byId("btn-close-saas")?.addEventListener("click", () =>
      byId("saas-modal")?.classList.add("hidden"),
    );

    // ---------- 10. Visual Drag-and-Drop IBP Architecture Canvas ----------
    byId("btn-arch-add-node")?.addEventListener("click", () => {
      const title = window.prompt(
        "Название нового блока контура:",
        "Новый цех / Регион",
      );
      if (!title) return;
      archNodes.push({
        id: `custom_${archNodes.length + 1}`,
        title: title.trim(),
        x: 60 + (archNodes.length % 4) * 140,
        y: 80 + (archNodes.length % 2) * 140,
        color: "#4f46e5",
      });
      renderArchCanvas();
    });

    byId("btn-arch-connect")?.addEventListener("click", () => {
      archConnectMode = !archConnectMode;
      archConnectSrc = null;
      const btn = byId("btn-arch-connect");
      if (btn) btn.classList.toggle("btn-primary", archConnectMode);
      toast(
        archConnectMode
          ? "Режим связи: нажмите сначала на блок-источник, затем на блок-приёмник"
          : "Режим связывания выключен",
      );
      renderArchCanvas();
    });

    byId("btn-arch-edge-apply")?.addEventListener("click", () => {
      if (selectedEdgeIdx < 0 || !ibpLinks[selectedEdgeIdx]) return;
      ibpLinks[selectedEdgeIdx].target_constraint_id =
        byId("arch-edge-con").value.trim() || "CAP_MAIN";
      ibpLinks[selectedEdgeIdx].multiplier =
        Number(byId("arch-edge-mult").value) || 0;
      ibpLinks[selectedEdgeIdx].offset =
        Number(byId("arch-edge-off").value) || 0;
      redrawArchEdges();
      toast("Параметры связи обновлены");
    });

    byId("btn-arch-edge-del")?.addEventListener("click", () => {
      if (selectedEdgeIdx < 0 || !ibpLinks[selectedEdgeIdx]) return;
      ibpLinks.splice(selectedEdgeIdx, 1);
      selectedEdgeIdx = -1;
      byId("arch-edge-form")?.classList.add("hidden");
      redrawArchEdges();
      toast("Связь удалена с графа");
    });

    byId("btn-arch-save")?.addEventListener("click", async () => {
      try {
        await apiFetch("/api/ibp/canvas", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ nodes: archNodes }),
        });
        ibpLinks = await apiFetch("/api/ibp/links", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(ibpLinks),
        });
        toast(
          `Сохранено ${archNodes.length} блоков и ${ibpLinks.length} связей IBP`,
        );
      } catch (err) {
        toast(err.message, "err");
      }
    });

    byId("btn-arch-run-cascade")?.addEventListener("click", async () => {
      if (typeof switchSheet === "function") switchSheet("cockpit");
      byId("btn-run-cascade")?.click();
    });

    // ---------- 11. N-D Hypercube Constructor & Worker Queue ----------
    byId("btn-hc-load-preset")?.addEventListener("click", () => {
      const idx = Number(byId("hc-preset-select")?.value) || 0;
      if (hcPresets[idx]) {
        activeCube = JSON.parse(JSON.stringify(hcPresets[idx]));
        renderHypercubeEditor();
        toast(`Загружен гиперкуб «${activeCube.name}»`);
      }
    });

    byId("btn-hc-load-saved")?.addEventListener(
      "click",
      loadSelectedSavedHypercube,
    );
    byId("btn-hc-add-override")?.addEventListener("click", () => {
      if (!activeCube) return;
      if (!activeCube.cell_overrides) activeCube.cell_overrides = {};
      const mId = activeCube.measures[0]?.id || "PROD";
      const key = `UB|${mId}|*|${activeCube.periods[0] || "М1"}`;
      activeCube.cell_overrides[key] = 100;
      renderHypercubeEditor();
    });
    byId("btn-hc-export-csv")?.addEventListener("click", exportHypercubeCsv);
    byId("btn-hc-variance")?.addEventListener("click", runHypercubeVariance);
    byId("btn-hc-export-xlsx")?.addEventListener("click", exportHypercubeXlsx);
    byId("btn-hc-add-link")?.addEventListener("click", () => {
      if (!activeCube) return;
      if (!activeCube.cube_links) activeCube.cube_links = [];
      const firstM = activeCube.measures[0]?.id || "NET_OCF";
      activeCube.cube_links.push({
        source_cube_id: "cube_sop_rolling_6m",
        source_measure_id: "MARGIN",
        target_measure_id: firstM,
        target_prefix: "VAL",
        aggregation: "sum_per_period",
        multiplier: 0.001,
        offset: 0.0,
      });
      renderHypercubeEditor();
    });

    byId("btn-hc-add-dim")?.addEventListener("click", () => {
      if (!activeCube) return;
      activeCube.dimensions.push({
        id: `DIM_${activeCube.dimensions.length + 1}`,
        name: `Измерение ${activeCube.dimensions.length + 1}`,
        members: ["Группа А", "Группа Б"],
      });
      renderHypercubeEditor();
    });

    byId("btn-hc-add-measure")?.addEventListener("click", () => {
      if (!activeCube) return;
      activeCube.measures.push({
        id: `M_${activeCube.measures.length + 1}`,
        name: `Показатель ${activeCube.measures.length + 1}`,
        kind: "decision",
        var_type: "continuous",
        unit: "ед.",
        lower_bound: 0,
        upper_bound: 1000,
        obj_coeff: 1,
        default_value: 0,
        inflow_measure: null,
        outflow_measure: null,
        initial_stock: {},
        formula_expr: "",
      });
      renderHypercubeEditor();
    });

    byId("btn-hc-add-rule")?.addEventListener("click", () => {
      if (!activeCube) return;
      const firstM = activeCube.measures[0]?.id || "PROD";
      activeCube.constraints.push({
        id: `RULE_${activeCube.constraints.length + 1}`,
        name: `Ограничение ${activeCube.constraints.length + 1}`,
        scope: "sum_across_slices_per_period",
        operator: "<=",
        rhs: 500,
        coefficients: { [firstM]: 1 },
      });
      renderHypercubeEditor();
    });

    byId("btn-hc-solve")?.addEventListener("click", () =>
      solveHypercube(false),
    );
    byId("btn-hc-save")?.addEventListener("click", () => solveHypercube(true));
    byId("btn-hc-solve-async")?.addEventListener("click", solveHypercubeAsync);
    byId("btn-hc-comment-add")?.addEventListener("click", addCubeComment);

    // ---------- 12. 1C:ERP / OData / SQL Field-Mapper & Pipelines ----------
    byId("menu-erp-open")?.addEventListener("click", () => {
      byId("erp-modal")?.classList.remove("hidden");
      loadErpPipelines();
    });
    byId("btn-close-erp")?.addEventListener("click", () => {
      byId("erp-modal")?.classList.add("hidden");
    });
    byId("btn-erp-preview")?.addEventListener("click", previewErpSource);
    byId("btn-erp-import")?.addEventListener("click", importErpDataset);
    byId("btn-erp-save-pipe")?.addEventListener("click", saveErpPipeline);

    // ---------- 14. Board Pack, Tornado Sensitivity, DQ Firewall & Live WS ----------
    byId("btn-board-pack")?.addEventListener("click", openExecutiveBoardPack);
    byId("btn-univ-tornado")?.addEventListener("click", runUniversalTornado);
    byId("btn-univ-mc")?.addEventListener("click", runUniversalMonteCarlo);
    byId("btn-univ-variance")?.addEventListener(
      "click",
      runUniversalVarianceBridge,
    );
    byId("btn-hc-clear-overrides")?.addEventListener("click", () => {
      if (!activeCube) return;
      activeCube.cell_overrides = {};
      renderHypercubeEditor();
      if (lastHypercubeResult) renderHypercubeResults(lastHypercubeResult);
      toast("Ручные правки ячеек очищены");
    });
    byId("btn-cmd-palette")?.addEventListener("click", openCommandPalette);
    byId("btn-close-cmd")?.addEventListener("click", () => {
      byId("cmd-palette-modal")?.classList.add("hidden");
    });
    byId("cmd-palette-input")?.addEventListener("input", renderCommandPalette);
    byId("cmd-palette-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Escape")
        byId("cmd-palette-modal")?.classList.add("hidden");
      if (e.key === "Enter") {
        const firstBtn = byId("cmd-palette-list")?.querySelector("button");
        if (firstBtn) firstBtn.click();
      }
    });
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openCommandPalette();
      }
    });
    byId("btn-dq-audit")?.addEventListener("click", openDqAuditModal);
    byId("btn-close-dq")?.addEventListener("click", () => {
      byId("dq-modal")?.classList.add("hidden");
    });
    byId("btn-dq-autofix")?.addEventListener("click", runDqAutofix);
    loadControlTowerAlerts();
    loadUxBuilder();
    connectWorkspaceRealtimeWs();
  }

  // ---------- Workspace Helpers ----------
  async function loadWorkspaces() {
    const sel = byId("ws-select");
    if (!sel) return;
    try {
      const list = await apiFetch("/api/workspaces");
      const cur = localStorage.getItem("optiforge_workspace_id") || "default";
      sel.innerHTML = list
        .map(
          (w) =>
            `<option value="${esc(w.id)}" ${w.id === cur ? "selected" : ""}>${esc(w.id)} (${esc(w.name)})</option>`,
        )
        .join("");
    } catch {
      /* ignore */
    }
  }

  // ---------- Visual Architecture Drag-and-Drop Canvas Helpers ----------
  let archNodes = [];
  let archConnectMode = false;
  let archConnectSrc = null;
  let selectedEdgeIdx = -1;

  async function loadArchCanvas() {
    try {
      const [canvasRes, linksRes] = await Promise.all([
        apiFetch("/api/ibp/canvas"),
        apiFetch("/api/ibp/links"),
      ]);
      archNodes = canvasRes.nodes || [];
      ibpLinks = linksRes || [];
      renderArchCanvas();
    } catch {
      /* ignore */
    }
  }

  function redrawArchEdges() {
    const svg = byId("ibp-arch-svg");
    if (!svg) return;
    svg.querySelectorAll("path.arch-edge").forEach((el) => el.remove());

    const byIdMap = {};
    for (const n of archNodes) byIdMap[n.id] = n;

    ibpLinks.forEach((lk, idx) => {
      const s = byIdMap[lk.source_domain];
      const t = byIdMap[lk.target_domain];
      if (!s || !t) return;
      const x1 = s.x + 205;
      const y1 = s.y + 34;
      const x2 = t.x;
      const y2 = t.y + 34;
      const dx = Math.max(45, Math.abs(x2 - x1) * 0.45);
      const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;

      const path = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "path",
      );
      path.setAttribute("d", d);
      path.setAttribute(
        "class",
        `arch-edge ${idx === selectedEdgeIdx ? "active" : ""}`,
      );
      path.setAttribute("marker-end", "url(#arch-arrow)");
      path.addEventListener("click", (ev) => {
        ev.stopPropagation();
        selectedEdgeIdx = idx;
        byId("arch-edge-form")?.classList.remove("hidden");
        byId("arch-edge-title").textContent =
          `${lk.source_domain} → ${lk.target_domain}`;
        byId("arch-edge-con").value = lk.target_constraint_id || "";
        byId("arch-edge-mult").value = lk.multiplier ?? 1;
        byId("arch-edge-off").value = lk.offset ?? 0;
        redrawArchEdges();
      });
      svg.appendChild(path);
    });
  }

  function renderArchCanvas() {
    const canvas = byId("ibp-arch-canvas");
    if (!canvas) return;
    canvas.querySelectorAll(".arch-node").forEach((el) => el.remove());

    archNodes.forEach((node) => {
      const el = document.createElement("div");
      el.className = `arch-node ${archConnectSrc === node.id ? "selected-src" : ""}`;
      el.style.left = `${node.x}px`;
      el.style.top = `${node.y}px`;
      el.innerHTML = `
        <div class="arch-node-head" style="background:${esc(node.color || "#2563eb")}">
          <span>${esc(node.title)}</span>
          <span class="mono" style="opacity:0.85;font-size:10px">${esc(node.id)}</span>
        </div>
        <div class="arch-node-body">
          <span>Перетащите блок</span>
          <span class="tag mono" style="font-size:10px">Node</span>
        </div>
      `;

      el.addEventListener("pointerdown", (ev) => {
        if (archConnectMode) {
          ev.stopPropagation();
          if (!archConnectSrc) {
            archConnectSrc = node.id;
            renderArchCanvas();
          } else if (archConnectSrc !== node.id) {
            ibpLinks.push({
              id: `L_${archConnectSrc.toUpperCase()}_${node.id.toUpperCase()}`,
              name: `${archConnectSrc} → ${node.id}`,
              source_domain: archConnectSrc,
              source_metric: "sum_vars",
              target_domain: node.id,
              target_constraint_id: "CAP_MAIN",
              multiplier: 1.0,
              offset: 0.0,
            });
            archConnectSrc = null;
            archConnectMode = false;
            byId("btn-arch-connect")?.classList.remove("btn-primary");
            selectedEdgeIdx = ibpLinks.length - 1;
            renderArchCanvas();
            toast("Создана новая связь IBP (нажмите 💾 Сохранить граф)");
          }
          return;
        }

        const startX = ev.clientX;
        const startY = ev.clientY;
        const origX = node.x;
        const origY = node.y;
        const moveFn = (me) => {
          node.x = Math.max(8, Math.min(760, origX + (me.clientX - startX)));
          node.y = Math.max(8, Math.min(280, origY + (me.clientY - startY)));
          el.style.left = `${node.x}px`;
          el.style.top = `${node.y}px`;
          redrawArchEdges();
        };
        const upFn = () => {
          window.removeEventListener("pointermove", moveFn);
          window.removeEventListener("pointerup", upFn);
        };
        window.addEventListener("pointermove", moveFn);
        window.addEventListener("pointerup", upFn);
      });

      canvas.appendChild(el);
    });

    redrawArchEdges();
  }

  // ---------- N-D Hypercube Constructor Helpers ----------
  let hcPresets = [];
  let activeCube = null;
  let lastHypercubeResult = null;

  async function loadSavedHypercubes() {
    const sel = byId("hc-saved-select");
    if (!sel) return;
    try {
      const rows = await apiFetch("/api/hypercubes");
      sel.innerHTML =
        '<option value="">— Сохранённые кубы —</option>' +
        (rows || [])
          .map(
            (r) =>
              `<option value="${esc(r.id)}">${esc(r.name)} (${r.periods_count} пер.)</option>`,
          )
          .join("");
    } catch {
      /* ignore */
    }
  }

  async function loadSelectedSavedHypercube() {
    const cid = byId("hc-saved-select")?.value;
    if (!cid) return toast("Выберите сохранённый куб из списка", "err");
    try {
      const data = await apiFetch(`/api/hypercubes/${encodeURIComponent(cid)}`);
      activeCube = data.hypercube;
      renderHypercubeEditor();
      if (data.last_result) renderHypercubeResults(data.last_result);
      toast(`Открыт гиперкуб «${activeCube.name}»`);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadHypercubePresets() {
    try {
      hcPresets = await apiFetch("/api/hypercubes/presets");
      const sel = byId("hc-preset-select");
      if (sel && hcPresets.length) {
        sel.innerHTML = hcPresets
          .map((p, i) => `<option value="${i}">${esc(p.name)}</option>`)
          .join("");
        if (!activeCube) {
          activeCube = JSON.parse(JSON.stringify(hcPresets[0]));
          renderHypercubeEditor();
        }
      }
    } catch {
      /* ignore */
    }
  }

  function syncCubeHeaderFromDom() {
    if (!activeCube) return;
    activeCube.name = byId("hc-name")?.value.trim() || activeCube.name;
    activeCube.sense = byId("hc-sense")?.value || "maximize";
    const pRaw = byId("hc-periods")?.value || "";
    const pArr = pRaw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (pArr.length) activeCube.periods = pArr;

    const baseCur = byId("hc-base-currency")?.value.trim().toUpperCase();
    if (baseCur) activeCube.base_currency = baseCur;
    const curDim = byId("hc-currency-dim")?.value.trim();
    activeCube.currency_dimension_id = curDim || null;
    const fxRaw = byId("hc-fx-rates")?.value.trim();
    if (fxRaw) {
      try {
        activeCube.fx_rates = JSON.parse(fxRaw);
      } catch {
        toast("Некорректный JSON в курсах валют FX", "err");
      }
    } else {
      activeCube.fx_rates = {};
    }
    const subVal = byId("hc-active-subset-sel")?.value || "";
    if (subVal && subVal.includes(":")) {
      const [dimId, subName] = subVal.split(":", 2);
      activeCube.active_subsets = { [dimId]: subName };
    } else {
      activeCube.active_subsets = {};
    }
  }

  function renderHypercubeEditor() {
    if (!activeCube) return;
    if (byId("hc-name")) byId("hc-name").value = activeCube.name;
    if (byId("hc-sense")) byId("hc-sense").value = activeCube.sense;
    if (byId("hc-periods"))
      byId("hc-periods").value = (activeCube.periods || []).join(", ");
    if (byId("hc-base-currency"))
      byId("hc-base-currency").value = activeCube.base_currency || "RUB";
    if (byId("hc-currency-dim"))
      byId("hc-currency-dim").value = activeCube.currency_dimension_id || "";
    if (byId("hc-fx-rates"))
      byId("hc-fx-rates").value =
        activeCube.fx_rates && Object.keys(activeCube.fx_rates).length
          ? JSON.stringify(activeCube.fx_rates)
          : "";
    const subSel = byId("hc-active-subset-sel");
    if (subSel) {
      const opts = ['<option value="">Все элементы измерений</option>'];
      for (const d of activeCube.dimensions || []) {
        for (const sName of Object.keys(d.subsets || {})) {
          const val = `${d.id}:${sName}`;
          const isSel =
            activeCube.active_subsets &&
            activeCube.active_subsets[d.id] === sName
              ? "selected"
              : "";
          opts.push(
            `<option value="${esc(val)}" ${isSel}>${esc(d.name)}: ${esc(sName)}</option>`,
          );
        }
      }
      subSel.innerHTML = opts.join("");
      subSel.onchange = () => syncCubeHeaderFromDom();
    }

    const dimsTb = byId("hc-dims-tbody");
    if (dimsTb) {
      dimsTb.innerHTML = (activeCube.dimensions || [])
        .map(
          (d, idx) => `
          <tr>
            <td><input class="cell-edit mono" data-hd-i="${idx}" data-hd-f="id" value="${esc(d.id)}" /></td>
            <td><input class="cell-edit" data-hd-i="${idx}" data-hd-f="name" value="${esc(d.name)}" /></td>
            <td><input class="cell-edit" data-hd-i="${idx}" data-hd-f="members" value="${esc((d.members || []).join(", "))}" /></td>
            <td><input class="cell-edit mono" data-hd-i="${idx}" data-hd-f="parent_map" value="${esc(JSON.stringify(d.parent_map || {}))}" placeholder='{"Москва":"ЦФО"}' /></td>
            <td><input class="cell-edit mono" data-hd-i="${idx}" data-hd-f="properties" value="${esc(JSON.stringify(d.properties || {}))}" placeholder='{"SKU":{"bonus":10}}' /></td>
            <td><input class="cell-edit mono" data-hd-i="${idx}" data-hd-f="subsets" value="${esc(JSON.stringify(d.subsets || {}))}" placeholder='{"Top":["A"]}' /></td>
            <td><button class="btn btn-outline small" data-hd-del="${idx}">✕</button></td>
          </tr>
        `,
        )
        .join("");
      dimsTb.querySelectorAll("input").forEach((inp) =>
        inp.addEventListener("change", () => {
          const d = activeCube.dimensions[Number(inp.dataset.hdI)];
          const f = inp.dataset.hdF;
          if (f === "members") {
            d.members = inp.value
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean);
          } else if (
            f === "parent_map" ||
            f === "properties" ||
            f === "subsets"
          ) {
            try {
              d[f] = JSON.parse(inp.value || "{}");
            } catch {
              toast(`Некорректный JSON в поле ${f}`, "err");
            }
          } else {
            d[f] = inp.value.trim();
          }
        }),
      );
      dimsTb.querySelectorAll("[data-hd-del]").forEach((btn) =>
        btn.addEventListener("click", () => {
          activeCube.dimensions.splice(Number(btn.dataset.hdDel), 1);
          renderHypercubeEditor();
        }),
      );
    }

    const rulesTb = byId("hc-rules-tbody");
    if (rulesTb) {
      rulesTb.innerHTML = (activeCube.constraints || [])
        .map(
          (c, idx) => `
          <tr>
            <td><input class="cell-edit mono" data-hr-i="${idx}" data-hr-f="id" value="${esc(c.id)}" /></td>
            <td>
              <select class="cell-edit" data-hr-i="${idx}" data-hr-f="scope">
                <option value="sum_across_slices_per_period" ${c.scope === "sum_across_slices_per_period" ? "selected" : ""}>Σ срезов в период</option>
                <option value="per_slice_period" ${c.scope === "per_slice_period" ? "selected" : ""}>Каждая ячейка</option>
                <option value="sum_all" ${c.scope === "sum_all" ? "selected" : ""}>Σ за весь горизонт</option>
              </select>
            </td>
            <td style="display:flex;gap:3px;">
              <select class="cell-edit" style="min-width:50px" data-hr-i="${idx}" data-hr-f="operator">
                <option value="<=" ${c.operator === "<=" ? "selected" : ""}>&lt;=</option>
                <option value=">=" ${c.operator === ">=" ? "selected" : ""}>&gt;=</option>
                <option value="==" ${c.operator === "==" ? "selected" : ""}>==</option>
              </select>
              <input type="number" step="0.1" class="cell-edit mono" style="min-width:65px" data-hr-i="${idx}" data-hr-f="rhs" value="${c.rhs}" />
            </td>
            <td><input class="cell-edit mono" data-hr-i="${idx}" data-hr-f="coefficients" value="${esc(JSON.stringify(c.coefficients || {}))}" /></td>
            <td><button class="btn btn-outline small" data-hr-del="${idx}">✕</button></td>
          </tr>
        `,
        )
        .join("");
      rulesTb.querySelectorAll("input,select").forEach((inp) =>
        inp.addEventListener("change", () => {
          const r = activeCube.constraints[Number(inp.dataset.hrI)];
          const f = inp.dataset.hrF;
          if (f === "rhs") r.rhs = Number(inp.value) || 0;
          else if (f === "coefficients") {
            try {
              r.coefficients = JSON.parse(inp.value);
            } catch {
              toast("Некорректный JSON коэффициентов", "err");
            }
          } else r[f] = inp.value;
        }),
      );
      rulesTb.querySelectorAll("[data-hr-del]").forEach((btn) =>
        btn.addEventListener("click", () => {
          activeCube.constraints.splice(Number(btn.dataset.hrDel), 1);
          renderHypercubeEditor();
        }),
      );
    }

    const measTb = byId("hc-measures-tbody");
    if (measTb) {
      measTb.innerHTML = (activeCube.measures || [])
        .map((m, idx) => {
          const extra =
            m.kind === "formula"
              ? `<input class="cell-edit mono" data-hm-i="${idx}" data-hm-f="formula_expr" value="${esc(m.formula_expr || "")}" placeholder="SALES * 85 - PROD * 42" />`
              : m.kind === "rolling_stock"
                ? `<div style="display:flex;gap:4px;">
                     <input class="cell-edit mono" style="max-width:72px" title="Приток (+)" data-hm-i="${idx}" data-hm-f="inflow_measure" value="${esc(m.inflow_measure || "")}" placeholder="IN" />
                     <input class="cell-edit mono" style="max-width:72px" title="Отток (-)" data-hm-i="${idx}" data-hm-f="outflow_measure" value="${esc(m.outflow_measure || "")}" placeholder="OUT" />
                     <input class="cell-edit mono" style="min-width:110px" title="Нач. остаток JSON" data-hm-i="${idx}" data-hm-f="initial_stock" value="${esc(JSON.stringify(m.initial_stock || {}))}" />
                   </div>`
                : "—";
          return `
            <tr>
              <td><input class="cell-edit mono" data-hm-i="${idx}" data-hm-f="id" value="${esc(m.id)}" /></td>
              <td><input class="cell-edit" data-hm-i="${idx}" data-hm-f="name" value="${esc(m.name)}" /></td>
              <td>
                <select class="cell-edit" data-hm-i="${idx}" data-hm-f="kind">
                  <option value="decision" ${m.kind === "decision" ? "selected" : ""}>Решение (перем.)</option>
                  <option value="rolling_stock" ${m.kind === "rolling_stock" ? "selected" : ""}>Остаток (баланс)</option>
                  <option value="parameter" ${m.kind === "parameter" ? "selected" : ""}>Параметр</option>
                  <option value="formula" ${m.kind === "formula" ? "selected" : ""}>Формула</option>
                </select>
              </td>
              <td style="display:flex;gap:3px;">
                <input type="number" step="0.1" class="cell-edit mono" style="min-width:55px" data-hm-i="${idx}" data-hm-f="lower_bound" value="${m.lower_bound}" />
                <input type="number" step="0.1" class="cell-edit mono" style="min-width:65px" data-hm-i="${idx}" data-hm-f="upper_bound" value="${m.upper_bound}" />
              </td>
              <td><input type="number" step="0.1" class="cell-edit mono" data-hm-i="${idx}" data-hm-f="${m.kind === "parameter" ? "default_value" : "obj_coeff"}" value="${m.kind === "parameter" ? m.default_value : m.obj_coeff}" /></td>
              <td>
                <select class="cell-edit" data-hm-i="${idx}" data-hm-f="summary_method" title="Метод сворачивания по иерархии/времени">
                  <option value="sum" ${(m.summary_method || "sum") === "sum" ? "selected" : ""}>Сумма</option>
                  <option value="average" ${m.summary_method === "average" ? "selected" : ""}>Среднее</option>
                  <option value="min" ${m.summary_method === "min" ? "selected" : ""}>Минимум</option>
                  <option value="max" ${m.summary_method === "max" ? "selected" : ""}>Максимум</option>
                  <option value="none" ${m.summary_method === "none" ? "selected" : ""}>Нет</option>
                </select>
              </td>
              <td><input class="cell-edit mono" style="max-width:95px" data-hm-i="${idx}" data-hm-f="read_only_periods" value="${esc((m.read_only_periods || []).join(","))}" placeholder="напр. M1" title="Закрытые периоды (DCA Read-Only через запятую)" /></td>
              <td>${extra}</td>
              <td><button class="btn btn-outline small" data-hm-del="${idx}">✕</button></td>
            </tr>
          `;
        })
        .join("");
      measTb.querySelectorAll("input,select").forEach((inp) =>
        inp.addEventListener("change", () => {
          const m = activeCube.measures[Number(inp.dataset.hmI)];
          const f = inp.dataset.hmF;
          if (
            [
              "lower_bound",
              "upper_bound",
              "obj_coeff",
              "default_value",
            ].includes(f)
          ) {
            m[f] = Number(inp.value) || 0;
          } else if (f === "read_only_periods") {
            m.read_only_periods = inp.value
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean);
          } else if (f === "initial_stock") {
            try {
              m.initial_stock = JSON.parse(inp.value || "{}");
            } catch {
              toast("Некорректный JSON начальных остатков", "err");
            }
          } else if (f === "inflow_measure" || f === "outflow_measure") {
            m[f] = inp.value.trim() || null;
          } else {
            m[f] = inp.value;
            if (f === "kind") renderHypercubeEditor();
          }
        }),
      );
      measTb.querySelectorAll("[data-hm-del]").forEach((btn) =>
        btn.addEventListener("click", () => {
          activeCube.measures.splice(Number(btn.dataset.hmDel), 1);
          renderHypercubeEditor();
        }),
      );
    }

    const ovTb = byId("hc-overrides-tbody");
    if (ovTb) {
      const entries = Object.entries(activeCube.cell_overrides || {});
      ovTb.innerHTML = entries
        .map(
          ([k, val], idx) => `
          <tr>
            <td><input class="cell-edit mono" data-ho-old="${esc(k)}" data-ho-f="key" value="${esc(k)}" /></td>
            <td><input type="number" step="0.1" class="cell-edit mono" data-ho-key="${esc(k)}" data-ho-f="val" value="${val}" /></td>
            <td><button class="btn btn-outline small" data-ho-del="${idx}">✕</button></td>
          </tr>
        `,
        )
        .join("");
      ovTb.querySelectorAll("input").forEach((inp) =>
        inp.addEventListener("change", () => {
          if (!activeCube.cell_overrides) activeCube.cell_overrides = {};
          if (inp.dataset.hoF === "val") {
            activeCube.cell_overrides[inp.dataset.hoKey] =
              Number(inp.value) || 0;
          } else {
            const oldK = inp.dataset.hoOld;
            const newK = inp.value.trim();
            const curVal = activeCube.cell_overrides[oldK] ?? 0;
            delete activeCube.cell_overrides[oldK];
            if (newK) activeCube.cell_overrides[newK] = curVal;
            renderHypercubeEditor();
          }
        }),
      );
      ovTb.querySelectorAll("[data-ho-del]").forEach((btn) =>
        btn.addEventListener("click", () => {
          const keys = Object.keys(activeCube.cell_overrides || {});
          const k = keys[Number(btn.dataset.hoDel)];
          if (k) delete activeCube.cell_overrides[k];
          renderHypercubeEditor();
        }),
      );
    }

    const lkTb = byId("hc-links-tbody");
    if (lkTb) {
      lkTb.innerHTML = (activeCube.cube_links || [])
        .map(
          (lk, idx) => `
          <tr>
            <td><input class="cell-edit mono" data-hl-i="${idx}" data-hl-f="source_cube_id" value="${esc(lk.source_cube_id)}" /></td>
            <td style="display:flex;gap:3px;">
              <input class="cell-edit mono" style="max-width:70px" data-hl-i="${idx}" data-hl-f="source_measure_id" value="${esc(lk.source_measure_id)}" />
              <input class="cell-edit mono" style="max-width:70px" data-hl-i="${idx}" data-hl-f="target_measure_id" value="${esc(lk.target_measure_id)}" />
            </td>
            <td style="display:flex;gap:3px;">
              <select class="cell-edit" style="min-width:64px" data-hl-i="${idx}" data-hl-f="target_prefix">
                <option value="VAL" ${lk.target_prefix === "VAL" ? "selected" : ""}>Знач.</option>
                <option value="UB" ${lk.target_prefix === "UB" ? "selected" : ""}>Лимит ≤</option>
                <option value="LB" ${lk.target_prefix === "LB" ? "selected" : ""}>Мин ≥</option>
                <option value="OBJ" ${lk.target_prefix === "OBJ" ? "selected" : ""}>Цель</option>
              </select>
              <select class="cell-edit" data-hl-i="${idx}" data-hl-f="aggregation">
                <option value="sum_per_period" ${lk.aggregation === "sum_per_period" ? "selected" : ""}>Σ период</option>
                <option value="per_slice_period" ${lk.aggregation === "per_slice_period" ? "selected" : ""}>Ячейка</option>
              </select>
            </td>
            <td style="display:flex;gap:3px;">
              <input type="number" step="0.001" class="cell-edit mono" style="max-width:58px" data-hl-i="${idx}" data-hl-f="multiplier" value="${lk.multiplier}" />
              <input type="number" step="0.1" class="cell-edit mono" style="max-width:52px" data-hl-i="${idx}" data-hl-f="offset" value="${lk.offset}" />
            </td>
            <td><button class="btn btn-outline small" data-hl-del="${idx}">✕</button></td>
          </tr>
        `,
        )
        .join("");
      lkTb.querySelectorAll("input,select").forEach((inp) =>
        inp.addEventListener("change", () => {
          const lk = activeCube.cube_links[Number(inp.dataset.hlI)];
          const f = inp.dataset.hlF;
          if (f === "multiplier" || f === "offset")
            lk[f] = Number(inp.value) || 0;
          else lk[f] = inp.value.trim();
        }),
      );
      lkTb.querySelectorAll("[data-hl-del]").forEach((btn) =>
        btn.addEventListener("click", () => {
          activeCube.cube_links.splice(Number(btn.dataset.hlDel), 1);
          renderHypercubeEditor();
        }),
      );
    }
  }

  async function runParetoFrontier() {
    if (!state.activeDataset) {
      return toast("Сначала выберите модель производственного цеха", "err");
    }
    const btn = byId("btn-run-pareto");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Расчёт Парето (5 режимов)...";
    }
    try {
      const rep = await apiFetch(
        `/api/schedule/${encodeURIComponent(state.activeDataset.id)}/pareto`,
        { method: "POST" },
      );
      const box = byId("pareto-box");
      const tbody = byId("pareto-tbody");
      const svg = byId("pareto-svg");
      box?.classList.remove("hidden");
      const pts = rep.points || [];
      if (tbody) {
        tbody.innerHTML = pts
          .map(
            (p) => `
            <tr>
              <td><strong>${esc(p.label)}</strong></td>
              <td class="mono">${fmtCost(p.total_cost)} ₽</td>
              <td class="mono"><strong>${p.on_time_pct}%</strong></td>
              <td class="mono">${p.late_jobs_count}</td>
              <td>${p.is_pareto_optimal ? '<span class="tag tag-ok">Парето №1</span>' : '<span class="tag">Домин.</span>'}</td>
            </tr>
          `,
          )
          .join("");
      }
      if (svg && pts.length) {
        const W = 520;
        const H = 220;
        const padL = 56;
        const padR = 20;
        const padT = 18;
        const padB = 34;
        const minC = Math.min(...pts.map((p) => p.total_cost));
        const maxC = Math.max(...pts.map((p) => p.total_cost), minC + 1);
        const minO = Math.max(
          0,
          Math.min(...pts.map((p) => p.on_time_pct)) - 5,
        );
        const maxO = 102;
        const xOf = (c) =>
          padL + ((c - minC) / Math.max(maxC - minC, 1)) * (W - padL - padR);
        const yOf = (o) =>
          padT +
          (1 - (o - minO) / Math.max(maxO - minO, 1)) * (H - padT - padB);

        const sorted = [...pts].sort((a, b) => a.total_cost - b.total_cost);
        const poly = sorted
          .map(
            (p) =>
              `${xOf(p.total_cost).toFixed(1)},${yOf(p.on_time_pct).toFixed(1)}`,
          )
          .join(" ");
        let g = `<line x1="${padL}" y1="${H - padB}" x2="${W - padR}" y2="${H - padB}" stroke="#94a3b8" />`;
        g += `<line x1="${padL}" y1="${padT}" x2="${padL}" y2="${H - padB}" stroke="#94a3b8" />`;
        g += `<text x="${W / 2}" y="${H - 8}" text-anchor="middle" font-size="10.5" fill="#475569">Издержки (₽)</text>`;
        g += `<text x="12" y="${H / 2}" transform="rotate(-90 12 ${H / 2})" text-anchor="middle" font-size="10.5" fill="#475569">OTIF SLA %</text>`;
        g += `<polyline fill="none" stroke="#2563eb" stroke-width="2" points="${poly}" />`;
        for (const p of pts) {
          const cx = xOf(p.total_cost);
          const cy = yOf(p.on_time_pct);
          const col = p.is_pareto_optimal ? "#059669" : "#d97706";
          g += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="5.5" fill="${col}" stroke="#fff" stroke-width="1.5" />`;
          g += `<text x="${cx.toFixed(1)}" y="${(cy - 8).toFixed(1)}" text-anchor="middle" font-size="9.5" font-family="JetBrains Mono, monospace" fill="#0f172a">${p.on_time_pct}%</text>`;
        }
        svg.innerHTML = g;
      }
      toast("Парето-фронт Cost vs SLA построен");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "📈 Построить Парето-фронт (5 режимов)";
      }
    }
  }

  function renderHypercubeTrendChart(res) {
    const svg = byId("hc-trend-svg");
    if (!svg || !res || !res.period_totals || !res.period_totals.length) return;
    const pts = res.period_totals;
    const measures = (activeCube?.measures || []).slice(0, 3);
    if (!measures.length) return;

    const W = 820;
    const H = 190;
    const padL = 52;
    const padR = 20;
    const padT = 22;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    let minV = 0;
    let maxV = 10;
    for (const pt of pts) {
      for (const m of measures) {
        const v = Number(pt[m.id] ?? 0);
        minV = Math.min(minV, v);
        maxV = Math.max(maxV, v);
      }
    }
    const span = Math.max(maxV - minV, 1);
    const yOf = (v) => padT + plotH - ((v - minV) / span) * plotH;
    const zeroY = yOf(0);
    const colors = ["#2563eb", "#059669", "#7c3aed"];
    const slotW = plotW / pts.length;
    const barM = measures.slice(0, 2);
    const bW = Math.min(24, (slotW * 0.65) / Math.max(barM.length, 1));

    let g = `<line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${W - padR}" y2="${zeroY.toFixed(1)}" stroke="#94a3b8" />`;
    measures.forEach((m, mi) => {
      g += `<rect x="${padL + mi * 145}" y="4" width="10" height="10" rx="2" fill="${colors[mi]}" />`;
      g += `<text x="${padL + mi * 145 + 14}" y="13" font-size="10.5" fill="#1e293b">${esc(m.id)} (${esc(m.name.slice(0, 14))})</text>`;
    });

    pts.forEach((pt, pi) => {
      const cx = padL + pi * slotW + slotW / 2;
      barM.forEach((m, mi) => {
        const v = Number(pt[m.id] ?? 0);
        const x = cx - (barM.length * bW) / 2 + mi * (bW + 2);
        const y = Math.min(zeroY, yOf(v));
        const h = Math.max(2, Math.abs(yOf(v) - zeroY));
        g += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bW.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${colors[mi]}" opacity="0.88" />`;
      });
      g += `<text x="${cx.toFixed(1)}" y="${H - 12}" text-anchor="middle" font-size="10.5" font-family="JetBrains Mono, monospace" fill="#475569">${esc(pt.period)}</text>`;
    });

    if (measures[2]) {
      const mLine = measures[2];
      const linePts = pts
        .map(
          (pt, pi) =>
            `${(padL + pi * slotW + slotW / 2).toFixed(1)},${yOf(Number(pt[mLine.id] ?? 0)).toFixed(1)}`,
        )
        .join(" ");
      g += `<polyline fill="none" stroke="${colors[2]}" stroke-width="2.5" points="${linePts}" />`;
      pts.forEach((pt, pi) => {
        const cx = padL + pi * slotW + slotW / 2;
        const cy = yOf(Number(pt[mLine.id] ?? 0));
        g += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="4" fill="${colors[2]}" stroke="#fff" stroke-width="1.2" />`;
      });
    }
    svg.innerHTML = g;
  }

  function renderHypercubeResults(res) {
    lastHypercubeResult = res;
    const box = byId("hc-results-box");
    if (!box || !res) return;
    box.classList.remove("hidden");
    const st = byId("hc-res-status");
    if (st) {
      st.textContent = ruStatus(res.status);
      st.className = `tag ${res.status === "OPTIMAL" ? "tag-ok" : "tag-err"} mono`;
    }
    const infBox = byId("hc-infeasible-box");
    const infList = byId("hc-infeasible-list");
    if (infBox && infList) {
      if (
        res.status === "INFEASIBLE" &&
        res.infeasibility_diagnostics &&
        res.infeasibility_diagnostics.length
      ) {
        infBox.classList.remove("hidden");
        infList.innerHTML = res.infeasibility_diagnostics
          .map(
            (d) =>
              `<li><strong>${esc(d.constraint_name)}</strong> (${esc(d.operator)} ${d.rhs}): разрыв <strong>${d.shortage_amount}</strong> — ${esc(d.recommendation)}</li>`,
          )
          .join("");
      } else {
        infBox.classList.add("hidden");
        infList.innerHTML = "";
      }
    }
    renderHypercubeTrendChart(res);
    byId("hc-res-obj").textContent = `Цель: ${fmtCost(res.objective_value)}`;
    const linkInfo =
      res.applied_cube_links && res.applied_cube_links.length
        ? ` • Связи: ${res.applied_cube_links.length}`
        : "";
    const engineTag =
      res.storage_engine === "rust_sparse"
        ? ` • ⚡ Rust Sparse (${res.active_cells_count || 0} / ${(res.logical_cells_count || 0).toLocaleString("ru-RU")} ячеек)`
        : "";
    byId("hc-res-meta").textContent =
      `${res.solver_engine} • ${res.total_variables} перем. × ${res.total_constraints} огранич. • ${Math.round((res.runtime_sec || 0) * 1000)} мс${linkInfo}${engineTag}`;

    const fxWrap = byId("hc-fx-totals-wrap");
    if (fxWrap) {
      if (res.fx_converted_totals && res.fx_converted_totals.length) {
        fxWrap.classList.remove("hidden");
        const mList = activeCube?.measures || [];
        fxWrap.innerHTML = `
          <div style="font-size:12px;margin-bottom:4px;"><strong>💱 Итоги в базовой валюте (${esc(res.base_currency || "RUB")})</strong></div>
          <div class="table-wrap" style="max-height:130px;">
            <table class="grid-table">
              <thead><tr><th>Период</th>${mList.map((m) => `<th>${esc(m.name || m.id)}</th>`).join("")}</tr></thead>
              <tbody>${res.fx_converted_totals
                .map(
                  (row) =>
                    `<tr><td class="mono"><strong>${esc(row.period)}</strong></td>${mList.map((m) => `<td class="mono">${fmtCost(row[m.id])}</td>`).join("")}</tr>`,
                )
                .join("")}</tbody>
            </table>
          </div>
        `;
      } else {
        fxWrap.classList.add("hidden");
        fxWrap.innerHTML = "";
      }
    }

    const measures = activeCube?.measures || [];
    const mHdrHtml = measures
      .map((m) => `<th title="${esc(m.id)}">${esc(m.name || m.id)}</th>`)
      .join("");
    const hh = byId("hc-hierarchy-head");
    const hb = byId("hc-hierarchy-tbody");
    if (hh && hb) {
      const mIds = measures.map((m) => m.id);
      hh.innerHTML = `<tr><th>Измерение</th><th>Родительская группа</th>${mHdrHtml}</tr>`;
      hb.innerHTML =
        res.hierarchy_rollups && res.hierarchy_rollups.length
          ? res.hierarchy_rollups
              .map(
                (hr) => `
                <tr>
                  <td class="muted">${esc(hr.dimension)}</td>
                  <td><strong>${esc(hr.parent_group)}</strong></td>
                  ${mIds.map((id) => `<td class="mono">${fmtCost(hr[id])}</td>`).join("")}
                </tr>
              `,
              )
              .join("")
          : '<tr><td colspan="6" class="muted">Добавьте группы (JSON) в Измерения для сворачивания</td></tr>';
    }
    const rh = byId("hc-rollup-head");
    const rb = byId("hc-rollup-tbody");
    if (rh && rb) {
      rh.innerHTML = `<tr><th>Показатель</th>${res.periods.map((p) => `<th class="mono">${esc(p)}</th>`).join("")}</tr>`;
      rb.innerHTML = measures
        .map(
          (m) => `
          <tr>
            <td><strong>${esc(m.name)}</strong> <span class="muted mono">${esc(m.id)}</span></td>
            ${res.period_totals.map((pt) => `<td class="mono">${fmtCost(pt[m.id])}</td>`).join("")}
          </tr>
        `,
        )
        .join("");
    }

    const th = byId("hc-time-rollup-head");
    const tb = byId("hc-time-rollup-tbody");
    if (th && tb) {
      const mIds = measures.map((m) => m.id);
      th.innerHTML = `<tr><th>Уровень</th><th>Горизонт / Итог</th>${mHdrHtml}</tr>`;
      tb.innerHTML = (res.time_rollups || [])
        .map(
          (trItem) => `
          <tr>
            <td><span class="tag ${trItem.level === "Year" ? "tag-ok" : "tag-neutral"}">${esc(LEVEL_RU[trItem.level] || trItem.level)}</span></td>
            <td><strong>${esc(trItem.label)}</strong></td>
            ${mIds.map((id) => `<td class="mono">${fmtCost(trItem[id])}</td>`).join("")}
          </tr>
        `,
        )
        .join("");
    }

    const sf = byId("hc-slice-filter");
    if (sf) {
      const prevSf = sf.value || "ALL";
      const sliceOpts = ["ALL", ...(res.slices || [])];
      sf.innerHTML = sliceOpts
        .map(
          (s) =>
            `<option value="${esc(s)}">${s === "ALL" ? "Все срезы" : esc(s)}</option>`,
        )
        .join("");
      if (sliceOpts.includes(prevSf)) sf.value = prevSf;
      sf.onchange = () =>
        lastHypercubeResult && renderHypercubeResults(lastHypercubeResult);
    }

    const ch = byId("hc-cells-head");
    const cb = byId("hc-cells-tbody");
    if (ch && cb) {
      renderUxDashboardCanvas();
      const mIds = measures.map((m) => m.id);
      const mById = Object.fromEntries(measures.map((m) => [m.id, m]));
      const editableSet = new Set(
        measures
          .filter((m) => m.kind === "decision" || m.kind === "parameter")
          .map((m) => m.id),
      );
      const ov = activeCube?.cell_overrides || {};
      const dca = res.dca_matrix || {};
      const activeFilter = byId("hc-slice-filter")?.value || "ALL";
      const pivotMode = byId("hc-pivot-mode")?.value || "standard";
      const pivotSel = byId("hc-pivot-mode");
      if (pivotSel) {
        pivotSel.onchange = () =>
          lastHypercubeResult && renderHypercubeResults(lastHypercubeResult);
      }

      const showFormulaBar = (mid, sliceKey, period, rawVal, dcaMode) => {
        const fb = byId("hc-formula-bar");
        if (!fb) return;
        const mSpec = mById[mid] || {};
        const nameLbl = mSpec.name || mid;
        if (mSpec.kind === "formula") {
          fb.textContent = `fx ${nameLbl}[${sliceKey} • ${period}] = ${mSpec.formula_expr || "0"}  →  ${fmtCost(rawVal)} (формула)`;
        } else if (mSpec.kind === "rolling_stock") {
          fb.textContent = `fx ${nameLbl}[${sliceKey} • ${period}] = Остаток[t-1] + ${mSpec.inflow_measure || "0"} - ${mSpec.outflow_measure || "0"}  →  ${fmtCost(rawVal)}`;
        } else if (dcaMode !== "WRITE") {
          fb.textContent = `fx ${nameLbl}[${sliceKey} • ${period}] = ${fmtCost(rawVal)}  (🔒 Закрыто правилом доступа)`;
        } else {
          fb.textContent = `fx ${nameLbl}[${sliceKey} • ${period}] = ${fmtCost(rawVal)}  (${mSpec.kind === "parameter" ? "Ввод параметра" : "Переменная решения"})`;
        }
      };

      const filteredCells = (res.cells || []).filter(
        (c) => activeFilter === "ALL" || c.slice_key === activeFilter,
      );
      const vpPageSize = 50;
      if (typeof window.__hcVpOffset !== "number") window.__hcVpOffset = 0;

      const updateViewportControls = (totalRows) => {
        const maxOff = Math.max(0, totalRows - vpPageSize);
        if (window.__hcVpOffset > maxOff) window.__hcVpOffset = 0;
        const start = window.__hcVpOffset;
        const end = Math.min(totalRows, start + vpPageSize);
        const infoEl = byId("hc-viewport-info");
        if (infoEl) {
          infoEl.textContent = totalRows
            ? `Окно Viewport: ${start + 1}–${end} из ${totalRows} строк`
            : "Окно Viewport: 0 строк";
        }
        const prevBtn = byId("btn-hc-vp-prev");
        const nextBtn = byId("btn-hc-vp-next");
        if (prevBtn) {
          prevBtn.disabled = start <= 0;
          prevBtn.onclick = () => {
            window.__hcVpOffset = Math.max(0, start - vpPageSize);
            renderHypercubeResults(res);
          };
        }
        if (nextBtn) {
          nextBtn.disabled = end >= totalRows;
          nextBtn.onclick = () => {
            window.__hcVpOffset = Math.min(maxOff, start + vpPageSize);
            renderHypercubeResults(res);
          };
        }
        const benchBtn = byId("btn-hc-vp-1b");
        if (benchBtn && !benchBtn.dataset.wired) {
          benchBtn.dataset.wired = "1";
          benchBtn.addEventListener("click", async () => {
            benchBtn.disabled = true;
            benchBtn.textContent = "Срез 1B через Rust...";
            try {
              const members1k = Array.from(
                { length: 1000 },
                (_, i) => `D_${i}`,
              );
              const sampleCells = Array.from({ length: 500 }, (_, i) => ({
                slice_key: `S_${i % 250}`,
                period: `M${(i % 10) + 1}`,
                values: { REV: 1000 + i * 17 },
              }));
              const vp = await apiFetch("/api/hypercubes/viewport", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  cube: {
                    name: "1B Sparse Demo",
                    dimensions: [
                      { id: "SKU", name: "SKU", members: members1k },
                      { id: "GEO", name: "GEO", members: members1k },
                      { id: "CH", name: "CH", members: members1k },
                    ],
                    periods: Array.from({ length: 10 }, (_, i) => `M${i + 1}`),
                    measures: [
                      { id: "REV", name: "Выручка", kind: "parameter" },
                    ],
                  },
                  cells: sampleCells,
                  measure_id: "REV",
                  row_offset: 0,
                  row_limit: 20,
                  col_offset: 0,
                  col_limit: 10,
                }),
              });
              toast(
                `${vp.storage_engine}: ${vp.logical_cells_count.toLocaleString("ru-RU")} логич. ячеек (активных ${vp.active_cells_count}) → окно 20×10 за ${vp.runtime_ms} мс`,
              );
            } catch (err) {
              toast(err.message, "err");
            } finally {
              benchBtn.disabled = false;
              benchBtn.textContent = "⚡ Тест 1 млрд ячеек (Rust)";
            }
          });
        }
      };

      const renderCellHtml = (id, sliceKey, period, rawVal, rIdx, cIdx) => {
        const dcaMode = dca[`${id}|${sliceKey}|${period}`] || "WRITE";
        if (!editableSet.has(id)) {
          return `<td class="mono hc-ro-cell" data-measure="${esc(id)}" data-slice="${esc(sliceKey)}" data-period="${esc(period)}" data-val="${rawVal}" style="cursor:pointer;" title="Нажмите для просмотра формулы">${fmtCost(rawVal)}</td>`;
        }
        if (dcaMode !== "WRITE") {
          return `<td class="mono muted hc-ro-cell" data-measure="${esc(id)}" data-slice="${esc(sliceKey)}" data-period="${esc(period)}" data-val="${rawVal}" data-dca="${dcaMode}" style="cursor:pointer;" title="Закрыто правилом доступа (только чтение)">🔒 ${fmtCost(rawVal)}</td>`;
        }
        const hasOv = ["VAL", "UB", "LB"].some(
          (pfx) => `${pfx}|${id}|${sliceKey}|${period}` in ov,
        );
        const style = hasOv
          ? "background:#eff6ff;border-color:#2563eb;font-weight:600;"
          : "";
        return `<td><input class="cell-edit mono hc-cell-input" type="number" step="any" style="${style}min-width:74px" data-r="${rIdx}" data-c="${cIdx}" data-measure="${esc(id)}" data-slice="${esc(sliceKey)}" data-period="${esc(period)}" value="${Number(rawVal).toFixed(2).replace(/\.00$/, "")}" /></td>`;
      };

      if (pivotMode === "period_cols") {
        const periods = res.periods || [];
        const sliceList =
          activeFilter === "ALL" ? res.slices || [] : [activeFilter];
        const cellMap = {};
        for (const c of filteredCells) {
          cellMap[`${c.slice_key}|||${c.period}`] = c;
        }
        ch.innerHTML = `<tr><th>Срез (измерение)</th><th>Показатель</th>${periods.map((p) => `<th class="mono">${esc(p)}</th>`).join("")}</tr>`;
        let rIdx = 0;
        const rowsHtml = [];
        for (const sk of sliceList) {
          for (const m of measures) {
            const tds = periods
              .map((per, cIdx) => {
                const cObj = cellMap[`${sk}|||${per}`];
                const rawVal = cObj?.values?.[m.id] ?? 0;
                return renderCellHtml(m.id, sk, per, rawVal, rIdx, cIdx);
              })
              .join("");
            rowsHtml.push(
              `<tr><td><strong>${esc(sk)}</strong></td><td>${esc(m.name || m.id)}</td>${tds}</tr>`,
            );
            rIdx += 1;
          }
        }
        updateViewportControls(rowsHtml.length);
        const vpRows = rowsHtml.slice(
          window.__hcVpOffset,
          window.__hcVpOffset + vpPageSize,
        );
        cb.innerHTML = vpRows.join("");
      } else {
        updateViewportControls(filteredCells.length);
        const vpCells = filteredCells.slice(
          window.__hcVpOffset,
          window.__hcVpOffset + vpPageSize,
        );
        ch.innerHTML = `<tr><th>Срез (измерение)</th><th>Период</th>${mHdrHtml}</tr>`;
        cb.innerHTML = vpCells
          .map(
            (cell, rIdx) => `
            <tr>
              <td><strong>${esc(cell.slice_key)}</strong></td>
              <td class="mono">${esc(cell.period)}</td>
              ${mIds
                .map((id, cIdx) =>
                  renderCellHtml(
                    id,
                    cell.slice_key,
                    cell.period,
                    cell.values[id] ?? 0,
                    rIdx,
                    cIdx,
                  ),
                )
                .join("")}
            </tr>
          `,
          )
          .join("");
      }

      cb.querySelectorAll(".hc-ro-cell").forEach((td) => {
        td.addEventListener("click", () => {
          showFormulaBar(
            td.dataset.measure,
            td.dataset.slice,
            td.dataset.period,
            Number(td.dataset.val || 0),
            td.dataset.dca || "READ",
          );
        });
      });

      const applyCellEdit = (inp, rawStr) => {
        if (!activeCube) return;
        const num = parseFloat(String(rawStr).replace(",", "."));
        if (Number.isNaN(num)) return;
        if (!activeCube.cell_overrides) activeCube.cell_overrides = {};
        const mode = byId("hc-edit-mode")?.value || "VAL";
        const key = `${mode}|${inp.dataset.measure}|${inp.dataset.slice}|${inp.dataset.period}`;
        activeCube.cell_overrides[key] = num;
        inp.style.background = "#eff6ff";
        inp.style.borderColor = "#2563eb";
        inp.style.fontWeight = "600";
        renderHypercubeEditor();
      };

      cb.querySelectorAll(".hc-cell-input").forEach((inp) => {
        inp.addEventListener("focus", () => {
          showFormulaBar(
            inp.dataset.measure,
            inp.dataset.slice,
            inp.dataset.period,
            Number(inp.value || 0),
            "WRITE",
          );
        });
        inp.addEventListener("change", () => {
          applyCellEdit(inp, inp.value);
          toast(
            `Ячейка зафиксирована (${byId("hc-edit-mode")?.value || "VAL"}) — нажмите «▶ Решить»`,
          );
        });
        inp.addEventListener("paste", (ev) => {
          const txt = ev.clipboardData?.getData("text/plain") || "";
          if (!txt.includes("\t") && !txt.includes("\n")) return;
          ev.preventDefault();
          const startR = Number(inp.dataset.r);
          const startC = Number(inp.dataset.c);
          const rows = txt.trimEnd().split(/\r?\n/);
          let updated = 0;
          rows.forEach((line, dr) => {
            const cols = line.split("\t");
            cols.forEach((valStr, dc) => {
              const target = cb.querySelector(
                `.hc-cell-input[data-r="${startR + dr}"][data-c="${startC + dc}"]`,
              );
              const parsed = parseFloat(valStr.trim().replace(",", "."));
              if (target && !Number.isNaN(parsed)) {
                target.value = parsed;
                applyCellEdit(target, parsed);
                updated += 1;
              }
            });
          });
          if (updated > 0) {
            toast(`Вставлено ${updated} ячеек из буфера Excel (Ctrl+V)`);
          }
        });
      });
    }
  }

  async function solveHypercube(persist = false) {
    if (!activeCube) return;
    syncCubeHeaderFromDom();
    try {
      let res;
      if (persist) {
        const payload = { ...activeCube };
        if (payload.id && payload.version_num) {
          payload.expected_version = payload.version_num;
        }
        const out = await apiFetch("/api/hypercubes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        activeCube = out.hypercube;
        res = out.result;
        const vb = byId("hc-version-badge");
        if (vb) vb.textContent = `v${activeCube.version_num || 1}`;
        await loadSavedHypercubes();
        await loadAuditTrail();
        toast(
          `Гиперкуб «${activeCube.name}» сохранён (v${activeCube.version_num || 1})`,
        );
      } else {
        res = await apiFetch("/api/hypercubes/solve", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(activeCube),
        });
        toast(
          `Гиперкуб решён: ${ruStatus(res.status)} • ${res.total_variables} переменных`,
        );
      }
      renderHypercubeResults(res);
      await loadCubeComments();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function runHypercubeVariance() {
    if (!activeCube) return;
    syncCubeHeaderFromDom();
    const wrap = byId("hc-variance-wrap");
    if (!wrap) return;
    // Build a realistic fact/stress comparison cube (-8% upper bounds)
    const actualCube = JSON.parse(JSON.stringify(activeCube));
    actualCube.name = `${activeCube.name} (Стресс -8%)`;
    actualCube.measures = (actualCube.measures || []).map((m) =>
      m.kind === "decision"
        ? { ...m, upper_bound: Number((m.upper_bound * 0.92).toFixed(2)) }
        : m,
    );
    try {
      const res = await apiFetch("/api/hypercubes/variance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          plan_cube: activeCube,
          actual_cube: actualCube,
        }),
      });
      wrap.classList.remove("hidden");
      const rows = (res.cells || [])
        .slice(0, 10)
        .map(
          (c) => `
          <tr>
            <td><strong>${esc(c.slice_key)}</strong></td>
            <td class="mono">${esc(c.period)}</td>
            <td class="mono">${esc(c.measure_id)}</td>
            <td class="mono">${fmtCost(c.plan_value)}</td>
            <td class="mono">${fmtCost(c.actual_value)}</td>
            <td class="mono"><span class="tag ${c.delta >= 0 ? "tag-ok" : "tag-err"}">${c.delta >= 0 ? "+" : ""}${fmtCost(c.delta)}</span></td>
          </tr>
        `,
        )
        .join("");
      wrap.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;flex-wrap:wrap;gap:6px;">
          <strong style="font-size:12px;">📊 План–Факт мост гиперкуба (Цель План=${fmtCost(res.plan_objective)} vs Стресс=${fmtCost(res.actual_objective)})</strong>
          <span class="tag ${res.objective_delta >= 0 ? "tag-ok" : "tag-err"} mono">Δ Цели: ${res.objective_delta >= 0 ? "+" : ""}${fmtCost(res.objective_delta)}</span>
        </div>
        <div class="table-wrap" style="max-height:160px;">
          <table class="grid-table">
            <thead><tr><th>Срез</th><th>Период</th><th>Показатель</th><th>План</th><th>Стресс</th><th>Отклонение Δ</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      `;
      toast("План–Факт сравнение гиперкубов построено");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function exportHypercubeCsv() {
    if (!lastHypercubeResult) {
      return toast("Сначала выполните расчёт гиперкуба", "err");
    }
    const res = lastHypercubeResult;
    const measures = activeCube?.measures || [];
    const mIds = measures.map((m) => m.id);
    const lines = [["Срез", "Период", ...mIds].join(";")];
    for (const c of res.cells || []) {
      lines.push(
        [
          `"${String(c.slice_key).replace(/"/g, '""')}"`,
          c.period,
          ...mIds.map((id) => c.values[id] ?? 0),
        ].join(";"),
      );
    }
    const blob = new Blob(["\uFEFF" + lines.join("\n")], {
      type: "text/csv;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${activeCube?.id || "hypercube"}_results.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast("Выгрузка Hypercube в CSV готова");
  }

  async function exportHypercubeXlsx() {
    if (!activeCube) return;
    syncCubeHeaderFromDom();
    try {
      const token = localStorage.getItem("optiforge_api_token") || "";
      const ws = localStorage.getItem("optiforge_workspace_id") || "default";
      const headers = {
        "Content-Type": "application/json",
        "X-Workspace-Id": ws,
      };
      if (token) headers.Authorization = `Bearer ${token}`;
      const res = await fetch("/api/hypercubes/export-xlsx", {
        method: "POST",
        headers,
        body: JSON.stringify(activeCube),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${activeCube.id || "hypercube"}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
      toast("Выгрузка Hypercube (.XLSX) готова");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function solveHypercubeAsync() {
    if (!activeCube) return;
    syncCubeHeaderFromDom();
    try {
      const job = await apiFetch("/api/universal/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: "hypercube", hypercube: activeCube }),
      });
      toast(`Задача ${job.job_id} поставлена в очередь воркера...`);
      for (let i = 0; i < 40; i += 1) {
        await new Promise((r) => setTimeout(r, 150));
        const st = await apiFetch(
          `/api/universal/jobs/${encodeURIComponent(job.job_id)}`,
        );
        if (st.status === "COMPLETED") {
          renderHypercubeResults(st.result);
          toast(`Фоновый воркер завершил расчёт ${job.job_id}`);
          return;
        }
        if (st.status === "FAILED") {
          throw new Error(st.error || "Ошибка фонового воркера");
        }
      }
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------- 1C:ERP / OData / SQL Field-Mapper Helpers ----------
  async function previewErpSource() {
    try {
      const rep = await apiFetch("/api/integrations/erp/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_type: byId("erp-source-type").value,
          url_or_dsn: byId("erp-url-dsn").value,
          query: byId("erp-query").value,
          auth_header: byId("erp-auth-hdr").value,
          limit: 50,
        }),
      });
      const box = byId("erp-preview-box");
      const tbody = byId("erp-map-tbody");
      box?.classList.remove("hidden");
      const sample = (rep.sample_rows && rep.sample_rows[0]) || {};
      const fields =
        typeof JOB_TARGET_FIELDS !== "undefined"
          ? JOB_TARGET_FIELDS
          : [
              ["__ignore__", "Пропустить"],
              ["id", "id"],
              ["sku", "sku"],
              ["base_duration_min", "base_duration_min"],
              ["due_min", "due_min"],
            ];
      tbody.innerHTML = (rep.columns || [])
        .map((col) => {
          const sug =
            (rep.suggested_mapping && rep.suggested_mapping[col]) ||
            "__ignore__";
          const opts = fields
            .map(
              ([val, lbl]) =>
                `<option value="${esc(val)}" ${val === sug ? "selected" : ""}>${esc(lbl)}</option>`,
            )
            .join("");
          return `
            <tr>
              <td class="mono"><strong>${esc(col)}</strong></td>
              <td><select class="cell-edit" data-erp-col="${esc(col)}">${opts}</select></td>
              <td class="mono muted">${esc(sample[col] ?? "—")}</td>
            </tr>
          `;
        })
        .join("");
      byId("btn-erp-import").disabled = false;
      toast(
        `Подключено: обнаружено ${rep.row_count} записей, ${rep.columns.length} колонок`,
      );
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function importErpDataset() {
    const mapping = {};
    document.querySelectorAll("[data-erp-col]").forEach((sel) => {
      mapping[sel.dataset.erpCol] = sel.value;
    });
    try {
      const out = await apiFetch("/api/integrations/erp/import-dataset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_type: byId("erp-source-type").value,
          url_or_dsn: byId("erp-url-dsn").value,
          query: byId("erp-query").value,
          auth_header: byId("erp-auth-hdr").value,
          dataset_name: byId("erp-dataset-name").value,
          field_mapping: mapping,
        }),
      });
      byId("erp-modal")?.classList.add("hidden");
      if (typeof loadDatasets === "function")
        await loadDatasets(out.dataset.id);
      if (typeof switchSheet === "function") switchSheet("dimensions");
      toast(
        `Импортировано из ERP: ${out.dataset.name} (${out.dataset.jobs.length} заказов)`,
      );
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------- 13. Collaboration Comments & ERP Scheduled Pipelines ----------
  async function loadCubeComments() {
    const box = byId("hc-comments-list");
    if (!box || !activeCube?.id) return;
    try {
      const rows = await apiFetch(
        `/api/comments?entity_type=hypercube&entity_id=${encodeURIComponent(activeCube.id)}`,
      );
      if (!rows.length) {
        box.innerHTML =
          '<span class="muted" style="font-size:11.5px;">Комментариев пока нет.</span>';
        return;
      }
      box.innerHTML = rows
        .map(
          (c) => `
          <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:4px;padding:5px 8px;font-size:12px;">
            <strong>${esc(c.author)}</strong>
            ${c.cell_key ? `<span class="tag mono" style="font-size:10px">${esc(c.cell_key)}</span>` : ""}
            <span class="muted mono" style="font-size:10.5px">${esc((c.created_at || "").slice(0, 16).replace("T", " "))}</span>:
            <span>${esc(c.body)}</span>
          </div>
        `,
        )
        .join("");
    } catch {
      /* ignore */
    }
  }

  async function addCubeComment() {
    if (!activeCube?.id) {
      return toast("Сначала сохраните гиперкуб в воркспейс", "err");
    }
    const body = byId("hc-comment-input")?.value.trim();
    if (!body) return toast("Введите текст комментария", "err");
    const cellKey = byId("hc-comment-cell")?.value.trim() || "";
    try {
      await apiFetch("/api/comments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          entity_type: "hypercube",
          entity_id: activeCube.id,
          cell_key: cellKey,
          body,
        }),
      });
      byId("hc-comment-input").value = "";
      await loadCubeComments();
      await loadAuditTrail();
      toast("Комментарий добавлен");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadErpPipelines() {
    const tbody = byId("erp-pipelines-tbody");
    if (!tbody) return;
    try {
      const [pipes, sched] = await Promise.all([
        apiFetch("/api/integrations/pipelines"),
        apiFetch("/api/integrations/scheduler/status").catch(() => null),
      ]);
      const sBadge = byId("erp-scheduler-badge");
      if (sBadge && sched) {
        sBadge.textContent = `Планировщик: ${sched.enabled ? "ВКЛ" : "ПАУЗА"} • активных: ${sched.active_scheduled_pipelines}`;
      }
      if (!pipes.length) {
        tbody.innerHTML =
          '<tr><td colspan="4" class="muted">Пайплайны пока не настроены</td></tr>';
        return;
      }
      tbody.innerHTML = pipes
        .map(
          (p) => `
          <tr>
            <td><strong>${esc(p.name)}</strong></td>
            <td class="mono">${esc(p.source_type)} / ${p.interval_min || 0}м ${p.enabled === false ? '<span class="tag tag-neutral">ПАУЗА</span>' : ""}</td>
            <td class="mono"><span class="tag ${p.last_status === "OK" ? "tag-ok" : "tag-neutral"}">${esc(ruStatus(p.last_status || "IDLE"))}</span> ${esc((p.last_summary || "").slice(0, 48))}</td>
            <td style="display:flex;gap:4px;">
              <button class="btn btn-primary small" data-run-pipe="${esc(p.id)}">▶ Синхронизация</button>
              <button class="btn btn-outline small" data-toggle-pipe="${esc(p.id)}" data-next-en="${p.enabled === false ? "true" : "false"}">${p.enabled === false ? "▶ Вкл" : "⏸ Пауза"}</button>
            </td>
          </tr>
        `,
        )
        .join("");
      tbody.querySelectorAll("[data-toggle-pipe]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          try {
            const nextEn = btn.dataset.nextEn === "true";
            await apiFetch(
              `/api/integrations/pipelines/${encodeURIComponent(btn.dataset.togglePipe)}/toggle`,
              {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ enabled: nextEn }),
              },
            );
            await loadErpPipelines();
            toast(
              nextEn
                ? "Авто-синхронизация включена"
                : "Авто-синхронизация на паузе",
            );
          } catch (err) {
            toast(err.message, "err");
          }
        }),
      );
      tbody.querySelectorAll("[data-run-pipe]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          try {
            const out = await apiFetch(
              `/api/integrations/pipelines/${encodeURIComponent(btn.dataset.runPipe)}/run`,
              { method: "POST" },
            );
            toast(`Пайплайн выполнен: ${out.summary}`);
            await loadErpPipelines();
            if (typeof loadDatasets === "function")
              await loadDatasets(out.dataset_id);
          } catch (err) {
            toast(err.message, "err");
          } finally {
            btn.disabled = false;
          }
        }),
      );
    } catch {
      /* ignore */
    }
  }

  async function saveErpPipeline() {
    const mapping = {};
    document.querySelectorAll("[data-erp-col]").forEach((sel) => {
      mapping[sel.dataset.erpCol] = sel.value;
    });
    try {
      await apiFetch("/api/integrations/pipelines", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: byId("erp-dataset-name").value.trim() || "Авто-пайплайн ERP",
          source_type: byId("erp-source-type").value,
          url_or_dsn: byId("erp-url-dsn").value,
          query: byId("erp-query").value,
          auth_header: byId("erp-auth-hdr").value,
          dataset_name:
            byId("erp-dataset-name").value.trim() || "Авто-план ERP",
          field_mapping: mapping,
          auto_reoptimize: true,
          writeback_url: byId("erp-writeback-url")?.value.trim() || "",
          interval_min: Number(byId("erp-interval-min")?.value) || 0,
        }),
      });
      await loadErpPipelines();
      toast("Регламентный пайплайн сохранён");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------- 14. Board Pack, Tornado Sensitivity, DQ Firewall & Live WS ----------
  async function openExecutiveBoardPack() {
    try {
      const token = localStorage.getItem("optiforge_api_token") || "";
      const ws = localStorage.getItem("optiforge_workspace_id") || "default";
      const headers = { "X-Workspace-Id": ws };
      if (token) headers.Authorization = `Bearer ${token}`;
      const res = await fetch("/api/executive/board-pack?format=html", {
        headers,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const htmlText = await res.text();
      const blob = new Blob([htmlText], { type: "text/html;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const win = window.open(url, "_blank");
      if (!win) {
        const a = document.createElement("a");
        a.href = url;
        a.download = `optiforge_board_pack_${ws}.html`;
        a.click();
      }
      toast("Executive Board Pack сформирован");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function runUniversalTornado() {
    if (typeof syncUniversalModelFromInputs === "function") {
      syncUniversalModelFromInputs();
    }
    const model = typeof state !== "undefined" ? state.universalModel : null;
    if (!model || !model.variables?.length) {
      return toast("Сначала загрузите или создайте бизнес-модель", "err");
    }
    try {
      const res = await apiFetch("/api/universal/sensitivity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model, pct_swing: 20.0, top_n: 8 }),
      });
      const wrap = byId("univ-tornado-wrap");
      if (!wrap) return;
      wrap.classList.remove("hidden");
      if (!res.drivers?.length) {
        wrap.innerHTML = `<div class="muted" style="font-size:12px;">Нет чувствительных драйверов (базовый статус: ${esc(res.base_status)}).</div>`;
        return;
      }
      const base = res.base_objective;
      const maxDev = Math.max(
        1e-6,
        ...res.drivers.map((d) =>
          Math.max(
            d.low_objective !== null ? Math.abs(d.low_objective - base) : 0,
            d.high_objective !== null ? Math.abs(d.high_objective - base) : 0,
          ),
        ),
      );
      const rowH = 26;
      const svgH = 34 + res.drivers.length * rowH;
      const cx = 420;
      const halfW = 140;
      const rowsSvg = res.drivers
        .map((d, i) => {
          const y = 24 + i * rowH;
          const loDelta = d.low_objective !== null ? d.low_objective - base : 0;
          const hiDelta =
            d.high_objective !== null ? d.high_objective - base : 0;
          const minDelta = Math.min(loDelta, hiDelta, 0);
          const maxPos = Math.max(loDelta, hiDelta, 0);
          const xL = cx + (minDelta / maxDev) * halfW;
          const wL = Math.max(2, ((0 - minDelta) / maxDev) * halfW);
          const wR = Math.max(2, (maxPos / maxDev) * halfW);
          return `
            <text x="6" y="${y + 13}" font-size="11" fill="#0f172a">${esc(d.name.slice(0, 34))}</text>
            ${minDelta < -1e-6 ? `<rect x="${xL}" y="${y + 2}" width="${wL}" height="15" rx="3" fill="#dc2626" opacity="0.82"/>` : ""}
            ${maxPos > 1e-6 ? `<rect x="${cx}" y="${y + 2}" width="${wR}" height="15" rx="3" fill="#059669" opacity="0.82"/>` : ""}
            <text x="${cx + halfW + 10}" y="${y + 13}" font-size="10.5" font-family="JetBrains Mono, monospace" fill="#334155">Δ ${fmtCost(d.spread)}</text>
          `;
        })
        .join("");

      wrap.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <strong style="font-size:12.5px;">🌪 Торнадо-анализ чувствительности (±${res.pct_swing}% от базы ${fmtCost(base)})</strong>
          <span class="muted mono" style="font-size:11px;">Красный = просадка | Зелёный = апсайд</span>
        </div>
        <svg viewBox="0 0 680 ${svgH}" style="width:100%;max-height:240px;display:block;">
          <line x1="${cx}" y1="16" x2="${cx}" y2="${svgH - 4}" stroke="#475569" stroke-dasharray="3,3" stroke-width="1"/>
          ${rowsSvg}
        </svg>
      `;
      toast(`Торнадо-анализ готов: ${res.drivers.length} ключевых драйверов`);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderDqReport(rep) {
    const badge = byId("dq-score-badge");
    const box = byId("dq-summary-box");
    const tbody = byId("dq-issues-tbody");
    const fixBtn = byId("btn-dq-autofix");
    if (badge) {
      badge.textContent = `${ruStatus(rep.status)} • Качество ${rep.score_pct}%`;
      badge.className = `tag mono ${rep.status === "PASS" ? "tag-ok" : rep.status === "WARN" ? "tag-warn" : "tag-err"}`;
    }
    if (box) {
      box.textContent = `Модель: «${rep.dataset_name}» • Проверок: ${rep.total_checks} • Критических: ${rep.critical_count} • Предупреждений: ${rep.warning_count} • Автоисправимых: ${rep.fixable_count}`;
    }
    if (fixBtn) fixBtn.disabled = rep.fixable_count === 0;
    if (!tbody) return;
    if (!rep.issues?.length) {
      tbody.innerHTML =
        '<tr><td colspan="5" class="text-ok" style="text-align:center;padding:12px;">Аномалий не обнаружено — данные полностью готовы к оптимизации!</td></tr>';
      return;
    }
    tbody.innerHTML = rep.issues
      .map(
        (i) => `
        <tr>
          <td><span class="tag ${i.severity === "critical" ? "tag-err" : i.severity === "warning" ? "tag-warn" : "tag-neutral"}">${esc(SEVERITY_RU[i.severity] || i.severity.toUpperCase())}</span></td>
          <td class="mono">${esc(i.code)}</td>
          <td class="mono">${esc(i.entity_type)}:${esc(i.entity_id)}</td>
          <td>${esc(i.message)}</td>
          <td class="mono">${i.fixable ? "✓ Да" : "Ручной"}</td>
        </tr>
      `,
      )
      .join("");
  }

  async function openDqAuditModal() {
    const dsId = typeof state !== "undefined" ? state.activeDataset?.id : null;
    if (!dsId) {
      return toast(
        "Сначала выберите или загрузите производственный датасет",
        "err",
      );
    }
    try {
      const rep = await apiFetch(
        `/api/datasets/${encodeURIComponent(dsId)}/dq-audit`,
      );
      byId("dq-modal")?.classList.remove("hidden");
      renderDqReport(rep);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function runDqAutofix() {
    const dsId = typeof state !== "undefined" ? state.activeDataset?.id : null;
    if (!dsId) return;
    try {
      const out = await apiFetch(
        `/api/datasets/${encodeURIComponent(dsId)}/dq-autofix`,
        { method: "POST" },
      );
      renderDqReport(out.report);
      if (typeof loadDatasets === "function") await loadDatasets(dsId);
      toast(
        `Исправлено: ${out.fixes_applied.length} • Новое качество: ${out.report.score_pct}%`,
      );
    } catch (err) {
      toast(err.message, "err");
    }
  }

  let liveWs = null;
  let liveWsTimer = null;
  function connectWorkspaceRealtimeWs() {
    const badge = byId("ws-live-badge");
    if (liveWsTimer) {
      clearTimeout(liveWsTimer);
      liveWsTimer = null;
    }
    if (liveWs) {
      try {
        liveWs.close();
      } catch {
        /* ignore */
      }
      liveWs = null;
    }
    if (typeof WebSocket === "undefined") return;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const wsId = localStorage.getItem("optiforge_workspace_id") || "default";
    const token = localStorage.getItem("optiforge_api_token") || "";
    const url = `${proto}//${location.host}/ws/workspace?workspace_id=${encodeURIComponent(wsId)}&token=${encodeURIComponent(token)}`;
    try {
      liveWs = new WebSocket(url);
      liveWs.onopen = () => {
        if (badge) badge.textContent = "● Онлайн (1)";
      };
      liveWs.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (badge && typeof msg.presence_count === "number") {
            badge.textContent = `● Онлайн (${msg.presence_count})`;
          }
          if (msg.type === "model_saved") {
            toast(
              `Онлайн: модель «${msg.name}» обновлена до v${msg.version_num}`,
            );
          } else if (msg.type === "hypercube_saved") {
            toast(
              `Онлайн: гиперкуб «${msg.name}» сохранён (v${msg.version_num})`,
            );
          } else if (msg.type === "comment_added") {
            toast(`Онлайн: ${msg.author} — ${msg.body}`);
          } else if (msg.type === "erp_pipeline_run") {
            toast(`Онлайн: ERP-пайплайн «${msg.pipeline_name}» завершён`);
          }
        } catch {
          /* ignore */
        }
      };
      liveWs.onclose = () => {
        if (badge) badge.textContent = "○ Офлайн";
        liveWsTimer = setTimeout(connectWorkspaceRealtimeWs, 8000);
      };
    } catch {
      if (badge) badge.textContent = "○ Офлайн";
    }
  }

  // ---------- 15. Stochastic Business Monte Carlo VaR, Plan-vs-Fact Bridge & Command Palette ----------
  async function runUniversalMonteCarlo() {
    if (typeof syncUniversalModelFromInputs === "function") {
      syncUniversalModelFromInputs();
    }
    const model = typeof state !== "undefined" ? state.universalModel : null;
    if (!model || !model.variables?.length) {
      return toast("Сначала загрузите или создайте бизнес-модель", "err");
    }
    try {
      const res = await apiFetch("/api/universal/montecarlo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model,
          simulations: 60,
          rhs_volatility_pct: 12.0,
          coeff_volatility_pct: 15.0,
          seed: 42,
        }),
      });
      const wrap = byId("univ-mc-wrap");
      if (!wrap) return;
      wrap.classList.remove("hidden");
      const bins = res.histogram || [];
      const maxC = Math.max(1, ...bins.map((b) => b.count));
      const bw = bins.length ? Math.floor(580 / bins.length) : 40;
      const barsSvg = bins
        .map((b, idx) => {
          const h = Math.max(3, Math.round((b.count / maxC) * 72));
          const x = 16 + idx * bw;
          const y = 84 - h;
          const isLeftTail = idx === 0 && model.sense === "maximize";
          const fill = isLeftTail ? "#dc2626" : "#2563eb";
          return `
            <rect x="${x}" y="${y}" width="${Math.max(8, bw - 6)}" height="${h}" rx="3" fill="${fill}" opacity="0.85"/>
            <text x="${x + (bw - 6) / 2}" y="${y - 4}" text-anchor="middle" font-size="10" fill="#334155">${b.count}</text>
            <text x="${x + (bw - 6) / 2}" y="98" text-anchor="middle" font-size="9.5" fill="#64748b">${Math.round(b.bin_start)}</text>
          `;
        })
        .join("");

      wrap.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:6px;">
          <strong style="font-size:12.5px;">🎲 Стохастический Монте-Карло (${res.simulations} прогонов)</strong>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <span class="tag tag-err mono">Пессим. P5 (VaR 95%): ${fmtCost(res.p5_objective)}</span>
            <span class="tag tag-neutral mono">Медиана P50: ${fmtCost(res.p50_median)}</span>
            <span class="tag tag-ok mono">Оптимист. P95: ${fmtCost(res.p95_objective)}</span>
            <span class="tag tag-warn mono">Срыв: ${res.infeasible_pct}%</span>
          </div>
        </div>
        <div class="muted" style="font-size:11.5px;margin-bottom:6px;">${esc(res.risk_verdict)}</div>
        <svg viewBox="0 0 620 108" style="width:100%;max-height:130px;display:block;">${barsSvg}</svg>
      `;
      toast("Монте-Карло VaR расчёт завершён");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function runUniversalVarianceBridge() {
    if (typeof syncUniversalModelFromInputs === "function") {
      syncUniversalModelFromInputs();
    }
    const planModel =
      typeof state !== "undefined" ? state.universalModel : null;
    if (!planModel || !planModel.variables?.length) {
      return toast("Сначала загрузите или создайте бизнес-модель", "err");
    }
    // Build a realistic stress/actual model (-10% capacities, +6% key margins) or clone cleanly
    const actualModel = JSON.parse(JSON.stringify(planModel));
    actualModel.name = `${planModel.name} (Факт/Стресс)`;
    actualModel.variables = (actualModel.variables || []).map((v, idx) => ({
      ...v,
      obj_coeff: Number(
        (v.obj_coeff * (idx % 2 === 0 ? 1.06 : 0.92)).toFixed(4),
      ),
    }));
    actualModel.constraints = (actualModel.constraints || []).map((c) => ({
      ...c,
      rhs: Number((c.rhs * 0.9).toFixed(4)),
    }));
    try {
      const res = await apiFetch("/api/universal/variance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          plan_model: planModel,
          actual_model: actualModel,
        }),
      });
      const wrap = byId("univ-variance-wrap");
      if (!wrap) return;
      wrap.classList.remove("hidden");
      const rowsHtml = (res.items || [])
        .slice(0, 8)
        .map(
          (it) => `
          <tr>
            <td><strong>${esc(it.name)}</strong></td>
            <td class="mono">${fmtCost(it.plan_value)}</td>
            <td class="mono">${fmtCost(it.actual_value)}</td>
            <td class="mono">${it.volume_effect >= 0 ? "+" : ""}${fmtCost(it.volume_effect)}</td>
            <td class="mono">${it.rate_effect >= 0 ? "+" : ""}${fmtCost(it.rate_effect)}</td>
            <td class="mono"><span class="tag ${it.polarity === "favorable" ? "tag-ok" : it.polarity === "adverse" ? "tag-err" : "tag-neutral"}">${it.total_impact >= 0 ? "+" : ""}${fmtCost(it.total_impact)}</span></td>
          </tr>
        `,
        )
        .join("");

      wrap.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:6px;">
          <strong style="font-size:12.5px;">📊 План-Факт Факторный Мост (Объём / Ставка / Микс)</strong>
          <div style="display:flex;gap:6px;">
            <span class="tag tag-neutral mono">Δ Объём: ${res.volume_effect_sum >= 0 ? "+" : ""}${fmtCost(res.volume_effect_sum)}</span>
            <span class="tag tag-neutral mono">Δ Ставка/Маржа: ${res.rate_effect_sum >= 0 ? "+" : ""}${fmtCost(res.rate_effect_sum)}</span>
            <span class="tag ${res.total_delta >= 0 ? "tag-ok" : "tag-err"} mono">Итого Δ: ${res.total_delta >= 0 ? "+" : ""}${fmtCost(res.total_delta)}</span>
          </div>
        </div>
        <div class="muted" style="font-size:11.5px;margin-bottom:6px;">${esc(res.executive_summary)}</div>
        <div class="table-wrap" style="max-height:190px;">
          <table class="grid-table">
            <thead><tr><th>Драйвер</th><th>План</th><th>Факт</th><th>Эффект объёма</th><th>Эффект ставки</th><th>Итого вклад</th></tr></thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
      `;
      toast("План-Факт факторный мост построен");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function collectCommandItems() {
    const items = [];
    document.querySelectorAll(".wb-tab[data-sheet]").forEach((btn) => {
      items.push({
        group: "Вкладка",
        label: btn.textContent.trim(),
        run: () => btn.click(),
      });
    });
    const quickBtns = [
      ["btn-run", "Запустить оптимизацию APS (Упаковать план)"],
      ["btn-demo-holding", "Развернуть Демо-холдинг (1 клик)"],
      ["btn-board-pack", "Сформировать Executive Board Pack (HTML/PDF)"],
      ["btn-dq-audit", "Проверить качество данных (DQ Firewall)"],
      ["btn-univ-tornado", "Торнадо-анализ чувствительности (±20%)"],
      ["btn-univ-mc", "Стохастический Монте-Карло VaR 95%"],
      ["btn-univ-variance", "Построить План-Факт факторный мост"],
      ["btn-hc-save", "Сохранить и решить активный Гиперкуб"],
      ["btn-saas-arch", "SaaS архитектура и PostgreSQL DDL"],
    ];
    for (const [id, lbl] of quickBtns) {
      const el = byId(id);
      if (el) {
        items.push({
          group: "Действие",
          label: lbl,
          run: () => el.click(),
        });
      }
    }
    const dsSel = byId("dataset-select");
    if (dsSel) {
      Array.from(dsSel.options).forEach((opt) => {
        if (opt.value) {
          items.push({
            group: "Датасет APS",
            label: opt.textContent.trim(),
            run: () => {
              dsSel.value = opt.value;
              dsSel.dispatchEvent(new Event("change"));
            },
          });
        }
      });
    }
    const hcSel = byId("hc-saved-select");
    if (hcSel) {
      Array.from(hcSel.options).forEach((opt) => {
        if (opt.value) {
          items.push({
            group: "Гиперкуб",
            label: opt.textContent.trim(),
            run: () => {
              if (typeof switchSheet === "function") switchSheet("hypercube");
              hcSel.value = opt.value;
              byId("btn-hc-load-saved")?.click();
            },
          });
        }
      });
    }
    return items;
  }

  function renderCommandPalette() {
    const q = (byId("cmd-palette-input")?.value || "").trim().toLowerCase();
    const list = byId("cmd-palette-list");
    if (!list) return;
    const all = collectCommandItems().filter(
      (it) =>
        !q ||
        it.label.toLowerCase().includes(q) ||
        it.group.toLowerCase().includes(q),
    );
    list.innerHTML = "";
    if (!all.length) {
      list.innerHTML =
        '<div class="muted" style="padding:12px;text-align:center;">Ничего не найдено</div>';
      return;
    }
    all.slice(0, 14).forEach((it) => {
      const b = document.createElement("button");
      b.className = "btn btn-outline small";
      b.style.cssText =
        "display:flex;justify-content:space-between;align-items:center;width:100%;text-align:left;padding:7px 10px;";
      b.innerHTML = `<span>${esc(it.label)}</span><span class="tag tag-neutral mono" style="font-size:10px">${esc(it.group)}</span>`;
      b.onclick = () => {
        byId("cmd-palette-modal")?.classList.add("hidden");
        it.run();
      };
      list.appendChild(b);
    });
  }

  function openCommandPalette() {
    const modal = byId("cmd-palette-modal");
    const inp = byId("cmd-palette-input");
    if (!modal) return;
    modal.classList.remove("hidden");
    if (inp) {
      inp.value = "";
      inp.focus();
    }
    renderCommandPalette();
  }

  async function loadControlTowerAlerts() {
    const box = byId("cockpit-alerts-box");
    if (!box) return;
    try {
      const rep = await apiFetch("/api/executive/alerts");
      if (!rep.alerts || !rep.alerts.length) {
        box.classList.add("hidden");
        box.innerHTML = "";
        return;
      }
      box.classList.remove("hidden");
      box.innerHTML = `
        <div style="border:1px solid #fecaca;background:#fff1f2;border-radius:6px;padding:8px 12px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:6px;">
            <strong style="font-size:12.5px;color:#991b1b;">🚨 Control Tower Исключения (${rep.total_count}: крит. ${rep.critical_count} / предупр. ${rep.warning_count})</strong>
          </div>
          <div style="display:flex;flex-direction:column;gap:5px;">
            ${rep.alerts
              .slice(0, 5)
              .map(
                (a) => `
                <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;background:#ffffff;border:1px solid #fee2e2;border-radius:4px;padding:6px 8px;font-size:12px;">
                  <div>
                    <span class="tag ${a.severity === "critical" ? "tag-err" : "tag-warn"}">${esc(SEVERITY_RU[a.severity] || a.severity.toUpperCase())}</span>
                    <strong>${esc(a.title)}</strong>
                    <span class="muted">— ${esc(a.detail)}</span>
                  </div>
                  <button class="btn btn-outline small" data-alert-jump="${esc(a.target_sheet)}">${esc(a.action_label)} →</button>
                </div>
              `,
              )
              .join("")}
          </div>
        </div>
      `;
      box.querySelectorAll("[data-alert-jump]").forEach((btn) =>
        btn.addEventListener("click", () => {
          if (typeof switchSheet === "function")
            switchSheet(btn.dataset.alertJump);
        }),
      );
    } catch {
      /* ignore */
    }
  }

  // ---------- 16. Optimacros UX Dashboard Builder & Process/Action Chains ----------
  let uxDashboards = [];
  let activeUxDash = null;
  let uxProcesses = [];
  let activeUxProc = null;
  let uxWired = false;

  function renderUxDashboardCanvas() {
    const canvas = byId("ux-widgets-canvas");
    if (!canvas || !activeUxDash) return;
    if (byId("ux-dash-name"))
      byId("ux-dash-name").value = activeUxDash.name || "";
    canvas.innerHTML = "";
    const widgets = activeUxDash.widgets || [];
    if (!widgets.length) {
      canvas.innerHTML =
        '<div class="muted" style="padding:12px;">Добавьте виджет выше (+ Виджет).</div>';
      return;
    }
    widgets.forEach((w, idx) => {
      const card = document.createElement("div");
      card.style.cssText =
        "border:1px solid var(--border);border-radius:6px;padding:10px;background:#f8fafc;display:flex;flex-direction:column;gap:6px;";
      let bodyHtml = "";
      if (w.kind === "kpi_card") {
        const obj = lastHypercubeResult
          ? fmtCost(lastHypercubeResult.objective_value)
          : "Нет расчёта куба";
        const sub = lastHypercubeResult
          ? `${lastHypercubeResult.cube_name} • ${ruStatus(lastHypercubeResult.status)}`
          : "Откройте «Кубы N-D» для расчёта";
        bodyHtml = `<div style="font-size:18px;font-weight:700;" class="mono">${esc(obj)}</div><div class="muted">${esc(sub)}</div>`;
      } else if (w.kind === "hypercube_table") {
        const rows = (lastHypercubeResult?.period_totals || []).slice(0, 4);
        const m0 = activeCube?.measures?.[0]?.id;
        bodyHtml =
          rows.length && m0
            ? `<div class="mono" style="font-size:11.5px;">${rows.map((r) => `${esc(r.period)}: <strong>${fmtCost(r[m0])}</strong>`).join(" | ")}</div>`
            : '<div class="muted">Нет данных гиперкуба</div>';
      } else if (w.kind === "chart_trend") {
        const rows = lastHypercubeResult?.period_totals || [];
        const m0 = activeCube?.measures?.[0]?.id;
        if (rows.length && m0) {
          const vals = rows.map((r) => Number(r[m0] || 0));
          const maxV = Math.max(1e-6, ...vals.map((v) => Math.abs(v)));
          const bw = Math.floor(240 / rows.length);
          const rects = rows
            .map((r, ri) => {
              const h = Math.max(
                4,
                Math.round((Math.abs(vals[ri]) / maxV) * 58),
              );
              const x = 6 + ri * bw;
              const y = 66 - h;
              return `<rect x="${x}" y="${y}" width="${Math.max(8, bw - 4)}" height="${h}" rx="2" fill="#2563eb"/><text x="${x + (bw - 4) / 2}" y="78" text-anchor="middle" font-size="8.5" fill="#475569">${esc(r.period)}</text>`;
            })
            .join("");
          bodyHtml = `<svg viewBox="0 0 260 84" style="width:100%;height:78px;display:block;">${rects}</svg>`;
        } else {
          bodyHtml = '<div class="muted">Нет данных куба для графика</div>';
        }
      } else if (w.kind === "bottlenecks") {
        const bns = (lastHypercubeResult?.binding_bottlenecks || []).slice(
          0,
          3,
        );
        bodyHtml = bns.length
          ? `<ul style="margin:0;padding-left:16px;font-size:11.5px;">${bns.map((b) => `<li>${esc(b.name)} (${b.utilization_pct}%)</li>`).join("")}</ul>`
          : '<div class="muted">Активных узких горлышек пока нет</div>';
      } else {
        bodyHtml = `<button class="btn btn-primary small" data-ux-run-proc="1">▶ Запустить активный процесс</button>`;
      }
      card.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <strong style="font-size:12.5px;">${esc(w.title)}</strong>
          <button class="btn btn-outline small" data-ux-del-w="${idx}" title="Удалить виджет">✕</button>
        </div>
        ${bodyHtml}
      `;
      card.querySelector("[data-ux-del-w]")?.addEventListener("click", () => {
        activeUxDash.widgets.splice(idx, 1);
        renderUxDashboardCanvas();
      });
      card
        .querySelector("[data-ux-run-proc]")
        ?.addEventListener("click", () => byId("btn-ux-run-proc")?.click());
      canvas.appendChild(card);
    });
  }

  function renderUxProcessSteps() {
    const tbody = byId("ux-proc-steps-tbody");
    if (!tbody || !activeUxProc) return;
    if (byId("ux-proc-name"))
      byId("ux-proc-name").value = activeUxProc.name || "";
    const steps = activeUxProc.steps || [];
    tbody.innerHTML = steps
      .map(
        (s, idx) => `
        <tr>
          <td class="mono">${idx + 1}</td>
          <td>${esc(STEP_TYPE_RU[s.step_type] || s.step_type)}</td>
          <td>${esc(s.label || s.step_type)}</td>
          <td><button class="btn btn-outline small" data-ux-del-step="${idx}">✕</button></td>
        </tr>
      `,
      )
      .join("");
    tbody.querySelectorAll("[data-ux-del-step]").forEach((btn) =>
      btn.addEventListener("click", () => {
        activeUxProc.steps.splice(Number(btn.dataset.uxDelStep), 1);
        renderUxProcessSteps();
      }),
    );
  }

  async function loadUxBuilder() {
    if (!byId("ux-dash-select")) return;
    try {
      const [dashes, procs] = await Promise.all([
        apiFetch("/api/ux/dashboards"),
        apiFetch("/api/ux/processes"),
      ]);
      uxDashboards = dashes || [];
      uxProcesses = procs || [];
      const dSel = byId("ux-dash-select");
      dSel.innerHTML = uxDashboards
        .map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`)
        .join("");
      activeUxDash = uxDashboards[0] || null;
      renderUxDashboardCanvas();

      const pSel = byId("ux-proc-select");
      pSel.innerHTML = uxProcesses
        .map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`)
        .join("");
      activeUxProc = uxProcesses[0] || null;
      renderUxProcessSteps();

      dSel.onchange = () => {
        activeUxDash =
          uxDashboards.find((d) => d.id === dSel.value) || activeUxDash;
        renderUxDashboardCanvas();
      };
      pSel.onchange = () => {
        activeUxProc =
          uxProcesses.find((p) => p.id === pSel.value) || activeUxProc;
        renderUxProcessSteps();
      };
    } catch {
      /* ignore */
    }

    if (uxWired) return;
    uxWired = true;
    byId("btn-ux-new-dash")?.addEventListener("click", () => {
      activeUxDash = {
        name: `Мой UX-экран #${uxDashboards.length + 1}`,
        widgets: [],
      };
      renderUxDashboardCanvas();
    });
    byId("btn-ux-add-widget")?.addEventListener("click", () => {
      if (!activeUxDash)
        activeUxDash = { name: "Новый UX-дашборд", widgets: [] };
      const kind = byId("ux-widget-kind")?.value || "kpi_card";
      const title =
        byId("ux-widget-title")?.value.trim() ||
        byId("ux-widget-kind")?.selectedOptions[0]?.textContent ||
        "Виджет";
      activeUxDash.widgets.push({
        id: `w-${Date.now()}`,
        kind,
        title,
      });
      if (byId("ux-widget-title")) byId("ux-widget-title").value = "";
      renderUxDashboardCanvas();
    });
    byId("btn-ux-save-dash")?.addEventListener("click", async () => {
      if (!activeUxDash) return;
      activeUxDash.name =
        byId("ux-dash-name")?.value.trim() || activeUxDash.name;
      try {
        const saved = await apiFetch("/api/ux/dashboards", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(activeUxDash),
        });
        activeUxDash = saved;
        await loadUxBuilder();
        toast(`UX-дашборд «${saved.name}» сохранён`);
      } catch (err) {
        toast(err.message, "err");
      }
    });
    byId("btn-ux-del-dash")?.addEventListener("click", async () => {
      if (!activeUxDash?.id)
        return toast("Не выбран сохранённый дашборд", "err");
      try {
        await apiFetch(
          `/api/ux/dashboards/${encodeURIComponent(activeUxDash.id)}`,
          { method: "DELETE" },
        );
        await loadUxBuilder();
        toast("UX-дашборд удалён");
      } catch (err) {
        toast(err.message, "err");
      }
    });

    byId("btn-ux-add-step")?.addEventListener("click", () => {
      if (!activeUxProc) return;
      const st = byId("ux-step-type")?.value || "run_dq_audit";
      const lbl = byId("ux-step-type")?.selectedOptions[0]?.textContent || st;
      activeUxProc.steps.push({ step_type: st, label: lbl });
      renderUxProcessSteps();
    });
    byId("btn-ux-save-proc")?.addEventListener("click", async () => {
      if (!activeUxProc) return;
      activeUxProc.name =
        byId("ux-proc-name")?.value.trim() || activeUxProc.name;
      try {
        const saved = await apiFetch("/api/ux/processes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(activeUxProc),
        });
        activeUxProc = saved;
        await loadUxBuilder();
        toast(`Процесс «${saved.name}» сохранён`);
      } catch (err) {
        toast(err.message, "err");
      }
    });
    byId("btn-ux-run-proc")?.addEventListener("click", async () => {
      if (!activeUxProc?.id) {
        return toast("Сначала сохраните цепочку шагов процесса", "err");
      }
      const box = byId("ux-proc-report");
      try {
        const rep = await apiFetch(
          `/api/ux/processes/${encodeURIComponent(activeUxProc.id)}/run`,
          { method: "POST" },
        );
        if (box) {
          box.classList.remove("hidden");
          box.innerHTML =
            `<strong>Процесс «${esc(rep.process_name)}»: ${esc(ruStatus(rep.status))} (${rep.total_runtime_sec}с)</strong>` +
            rep.steps
              .map(
                (s) =>
                  `<div class="mono" style="font-size:11.5px;">[${esc(ruStatus(s.status))}] ${esc(s.label)} — ${esc(s.summary)} (${s.duration_sec}с)</div>`,
              )
              .join("");
        }
        await loadAuditTrail();
        toast(`Процесс завершён: ${ruStatus(rep.status)}`);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  }

  async function initOnboardingTourAndCoreBadge() {
    const banner = byId("onboarding-tour-banner");
    if (banner && localStorage.getItem("optiforge_tour_hidden") === "1") {
      banner.classList.add("hidden");
    }
    byId("btn-tour-toggle")?.addEventListener("click", () => {
      if (!banner) return;
      banner.classList.toggle("hidden");
      localStorage.setItem(
        "optiforge_tour_hidden",
        banner.classList.contains("hidden") ? "1" : "0",
      );
    });
    byId("btn-tour-hide")?.addEventListener("click", () => {
      banner?.classList.add("hidden");
      localStorage.setItem("optiforge_tour_hidden", "1");
    });
    document.querySelectorAll("[data-tour-jump]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const target = btn.dataset.tourJump;
        const navBtn = document.querySelector(`[data-jump="${target}"]`);
        if (navBtn) navBtn.click();
      }),
    );

    byId("btn-tour-demo")?.addEventListener("click", async () => {
      const btn = byId("btn-tour-demo");
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Загружаем и считаем завод...";
      }
      try {
        const ds = await apiFetch("/api/templates/preset-dairy-plant/load", {
          method: "POST",
        });
        const opt = await apiFetch("/api/optimize", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            dataset_id: ds.id,
            method: "neuro_alns",
            time_limit_sec: 1.0,
            workers: 2,
          }),
        });
        if (typeof loadDatasets === "function") {
          await loadDatasets();
        }
        if (typeof selectDataset === "function") {
          await selectDataset(ds.id);
        } else if (typeof state !== "undefined") {
          state.activeDataset = ds;
          state.activeResult = opt;
        }
        document.querySelector('[data-jump="gantt"]')?.click();
        await runExplainSchedule();
        toast("Демо-завод «Молочный комбинат» рассчитан и открыт на Ганте!");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "🚀 1-клик демо (Молочный завод)";
        }
      }
    });

    const badge = byId("rust-core-badge");
    if (badge) {
      try {
        const diag = await apiFetch("/api/system/diagnostics");
        const rust = diag?.native_rust_core;
        if (rust && rust.available) {
          badge.textContent = "⚡ Rust Core";
          badge.style.background = "#064e3b";
          badge.style.color = "#6ee7b7";
          badge.style.borderColor = "#10b981";
          badge.title = rust.info || "optiforge_core Rust PyO3 active";
        } else {
          badge.textContent = "Python Core";
        }
      } catch {
        badge.textContent = "Core OK";
      }
    }
  }

  async function runExplainSchedule() {
    const dsId = typeof state !== "undefined" ? state.activeDataset?.id : null;
    const box = byId("explain-box");
    if (!dsId || !box) {
      return toast("Сначала выберите модель и запустите оптимизацию", "err");
    }
    const runId =
      typeof state !== "undefined" ? state.activeResult?.run_id : null;
    const q = runId ? `?run_id=${encodeURIComponent(runId)}` : "";
    try {
      const rep = await apiFetch(
        `/api/schedule/${encodeURIComponent(dsId)}/explain${q}`,
      );
      box.classList.remove("hidden");
      const driversHtml = (rep.cost_drivers || [])
        .slice(0, 5)
        .map(
          (d) =>
            `<li><strong>${esc(d.label_ru)}:</strong> ${fmtCost(d.amount_rub)} (${d.share_pct}%)</li>`,
        )
        .join("");
      const bnHtml = (rep.bottlenecks || [])
        .slice(0, 4)
        .map(
          (b) =>
            `<tr>
              <td><strong>${esc(b.machine_name)}</strong> (${esc(b.machine_id)})</td>
              <td class="mono">${b.utilization_pct}%</td>
              <td class="mono">${b.setup_hours} ч (${b.setup_share_pct}%)</td>
              <td class="mono">${b.late_jobs}</td>
              <td class="mono">${fmtCost(b.marginal_setup_saving_rub_per_hr)}/ч</td>
              <td><span class="tag ${b.status === "CRITICAL" ? "tag-err" : b.status === "ELEVATED" ? "tag-warn" : "tag-ok"}">${esc(b.status)}</span></td>
            </tr>`,
        )
        .join("");
      const recsHtml = (rep.actionable_recommendations || [])
        .map((r) => `<li>${esc(r)}</li>`)
        .join("");

      box.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <strong>🧠 Объяснение решения солвера</strong>
          <button class="btn btn-outline small" onclick="document.getElementById('explain-box').classList.add('hidden')">Скрыть</button>
        </div>
        <p style="margin:0 0 8px 0;">${esc(rep.executive_summary_ru)}</p>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;margin-bottom:8px;">
          <div>
            <strong>Структура издержек</strong>
            <ul style="margin:4px 0 0 18px;padding:0;font-size:12px;">${driversHtml}</ul>
          </div>
          <div>
            <strong>Рекомендации</strong>
            <ul style="margin:4px 0 0 18px;padding:0;font-size:12px;">${recsHtml}</ul>
          </div>
        </div>
        <table class="data-table" style="font-size:11px;">
          <thead>
            <tr>
              <th>Линия</th>
              <th>Загрузка</th>
              <th>Переналадки</th>
              <th>Срывы</th>
              <th>Цена 1ч простоя</th>
              <th>Статус</th>
            </tr>
          </thead>
          <tbody>${bnHtml}</tbody>
        </table>
      `;
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function runWhatIfStress(presetName = "Стресс-сценарий") {
    const dsId = typeof state !== "undefined" ? state.activeDataset?.id : null;
    const outEl = byId("whatif-result");
    if (!dsId || !outEl) {
      return toast("Сначала выберите модель и запустите оптимизацию", "err");
    }
    const downHrs = parseFloat(byId("whatif-down-hrs")?.value || "0") || 0;
    const matPct = parseFloat(byId("whatif-mat-pct")?.value || "0") || 0;
    const rushPct = parseFloat(byId("whatif-rush-pct")?.value || "0") || 0;
    const setupPct = parseFloat(byId("whatif-setup-pct")?.value || "0") || 0;
    outEl.innerHTML =
      '<span class="muted">Пересчитываем расписание под шоком...</span>';
    try {
      const res = await apiFetch(
        `/api/schedule/${encodeURIComponent(dsId)}/what-if`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            run_id:
              typeof state !== "undefined" ? state.activeResult?.run_id : null,
            scenario_name: presetName,
            machine_down_id: downHrs > 0 ? "__BOTTLENECK__" : null,
            down_duration_hours: downHrs,
            material_cost_pct: matPct,
            rush_orders_pct: rushPct,
            setup_change_pct: setupPct,
          }),
        },
      );
      const rows = (res.metrics || [])
        .map((m) => {
          const isGood =
            m.metric === "on_time_pct" || m.metric === "ebitda"
              ? m.delta >= 0
              : m.delta <= 0;
          const sign = m.delta > 0 ? "+" : "";
          return `<tr>
            <td><strong>${esc(m.label_ru)}</strong></td>
            <td class="mono">${m.baseline.toLocaleString("ru-RU")} ${esc(m.unit)}</td>
            <td class="mono">${m.stressed.toLocaleString("ru-RU")} ${esc(m.unit)}</td>
            <td class="mono"><span class="tag ${m.delta === 0 ? "" : isGood ? "tag-ok" : "tag-err"}">${sign}${m.delta.toLocaleString("ru-RU")} ${esc(m.unit)} (${sign}${m.delta_pct}%)</span></td>
          </tr>`;
        })
        .join("");
      outEl.innerHTML = `
        <p style="margin:0 0 6px 0;font-size:12px;"><strong>${esc(res.impact_summary_ru)}</strong></p>
        <table class="data-table" style="font-size:11px;">
          <thead>
            <tr><th>Показатель</th><th>База</th><th>Стресс</th><th>Дельта</th></tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      `;
    } catch (err) {
      outEl.innerHTML = "";
      toast(err.message, "err");
    }
  }

  async function syncApsScheduleToFpa() {
    const dsId = typeof state !== "undefined" ? state.activeDataset?.id : null;
    if (!dsId) {
      return toast(
        "Сначала выберите модель цеха и запустите оптимизацию",
        "err",
      );
    }
    try {
      const out = await apiFetch(
        `/api/schedule/${encodeURIComponent(dsId)}/sync-to-fpa`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            run_id:
              typeof state !== "undefined" ? state.activeResult?.run_id : null,
          }),
        },
      );
      await loadSavedHypercubes();
      await loadAuditTrail();
      toast(
        `Экономика Ганта передана в «${out.cube_name}» • EBITDA: ${fmtCost(out.net_aps_ebitda_rub)}`,
      );
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadServiceApiKeys() {
    const list = byId("api-keys-list");
    if (!list) return;
    try {
      const keys = await apiFetch("/api/auth/api-keys");
      if (!keys.length) {
        list.innerHTML =
          '<span class="muted" style="font-size:11px;">Ключи интеграций ещё не выпущены.</span>';
        return;
      }
      list.innerHTML = keys
        .map(
          (k) => `
          <div style="display:flex;justify-content:space-between;align-items:center;border:1px solid #e2e8f0;border-radius:4px;padding:4px 7px;font-size:11px;">
            <span class="mono"><strong>${esc(k.name)}</strong> (${esc(k.key_prefix)}... • ${esc(ROLE_RU[k.role] || k.role)}) ${k.revoked ? '<span class="tag tag-err">ОТОЗВАН</span>' : '<span class="tag tag-ok">АКТИВЕН</span>'}</span>
            ${k.revoked ? "" : `<button class="btn btn-outline small" data-revoke-key="${esc(k.key_id)}">Отозвать</button>`}
          </div>
        `,
        )
        .join("");
      list.querySelectorAll("[data-revoke-key]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          try {
            await apiFetch(
              `/api/auth/api-keys/${encodeURIComponent(btn.dataset.revokeKey)}`,
              { method: "DELETE" },
            );
            await loadServiceApiKeys();
            toast("API-ключ отозван");
          } catch (err) {
            toast(err.message, "err");
          }
        }),
      );
    } catch {
      /* ignore */
    }
  }

  async function createServiceApiKey() {
    const name = byId("api-key-name")?.value.trim();
    if (!name) return toast("Введите название интеграции", "err");
    const role = byId("auth-role-select")?.value || "analyst";
    try {
      const out = await apiFetch("/api/auth/api-keys", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, role }),
      });
      const box = byId("api-key-secret-box");
      if (box) {
        box.classList.remove("hidden");
        box.textContent = `Секретный ключ (показывается 1 раз): ${out.secret_key}`;
      }
      if (byId("api-key-name")) byId("api-key-name").value = "";
      await loadServiceApiKeys();
      toast(`Выпущен API-ключ «${out.name}»`);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  document.addEventListener("DOMContentLoaded", wireExtensions);
})();
