/* OptiForge Enterprise Extension Module: IBP Link Editor, OLAP Formulas, Monte Carlo & RBAC */

(function initOptiForgeCockpitExt() {
  const byId = (id) => document.getElementById(id);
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
        pill.textContent = `${me.username} (${me.role})`;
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
              return `<td class="mono"><span class="tag ${cls}">${esc(st.status)}</span> <strong>${fmtCost(st.objective_value)}</strong></td>`;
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

  function recomputeDriverTreeLive() {
    if (!currentDriverTree) return;
    const nodes = currentDriverTree.nodes || [];
    const groups = nodes.filter((n) => n.parent_id === "ROOT_EBITDA");
    let rootDelta = 0;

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
      tbody.innerHTML = rows
        .map(
          (r) => `
          <tr>
            <td class="mono muted">${esc((r.created_at || "").replace("T", " ").slice(0, 19))}</td>
            <td><strong>${esc(r.actor)}</strong></td>
            <td><span class="tag">${esc(r.action)}</span></td>
            <td class="mono">${esc(r.entity_type)}:${esc(r.entity_id)} (${esc(r.field)})</td>
            <td class="mono">${esc(r.old_value)} → <strong>${esc(r.new_value)}</strong></td>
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
      const wrap = byId("breakback-wrap");
      const tbody = byId("breakback-tbody");
      if (wrap) wrap.classList.remove("hidden");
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

  function wireExtensions() {
    byId("btn-cascade-matrix")?.addEventListener("click", runCascadeMatrix);
    byId("btn-vdt-reload")?.addEventListener("click", () =>
      loadDriverTree(true),
    );
    byId("btn-audit-refresh")?.addEventListener("click", loadAuditTrail);
    byId("btn-univ-wf-set")?.addEventListener("click", transitionWorkflow);
    byId("btn-breakback-run")?.addEventListener("click", runTopDownBreakback);
    byId("btn-cockpit-refresh")?.addEventListener("click", () => {
      loadDriverTree(false);
      loadAuditTrail();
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
    byId("btn-run-montecarlo")?.addEventListener("click", runMonteCarlo);

    byId("btn-auth-open")?.addEventListener("click", () => {
      byId("auth-raw-token").value =
        localStorage.getItem("optiforge_api_token") || "";
      byId("auth-modal").classList.remove("hidden");
    });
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
    byId("btn-auth-logout")?.addEventListener("click", async () => {
      localStorage.removeItem("optiforge_api_token");
      await refreshAuthStatus();
      toast("Сессия закрыта");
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
  }

  document.addEventListener("DOMContentLoaded", wireExtensions);
})();
