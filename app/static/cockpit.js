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

  function wireExtensions() {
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
  }

  document.addEventListener("DOMContentLoaded", wireExtensions);
})();
