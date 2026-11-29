"""Full real-browser Playwright E2E test verifying UI flows, DOM editing, Gantt & 0 console errors."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from app.config import Settings
from app.main import create_app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_real_browser_e2e_cockpit_universal_bom_blackouts_gantt(tmp_path: Path) -> None:
    """Drive the complete web app in Chromium: Cockpit, IBP Cascade, Universal MILP, BOM/Blackouts UI, Gantt & Monte Carlo."""
    pw = pytest.importorskip("playwright.sync_api")

    port = _find_free_port()
    cfg = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "ui_e2e.db",
        neural_weights_path=tmp_path / "ui_nn.npz",
    )
    app = create_app(cfg)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait for HTTP readiness
    for _ in range(40):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)

    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        with pw.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")

            # 1) Executive Cockpit is visible with 7 domain signal cards + 1-click Demo Holding
            page.wait_for_selector("#cockpit-signals .signal-card", timeout=8000)
            assert page.locator("#cockpit-signals .signal-card").count() == 7
            page.click("#btn-demo-holding")
            page.wait_for_function(
                "document.querySelectorAll('#dataset-select option').length >= 1",
                timeout=10000,
            )

            # Open IBP Link Editor & run end-to-end IBP cascade
            page.click("#btn-toggle-ibp-links")
            page.wait_for_selector("#ibp-links-table-wrap tbody tr", timeout=5000)
            assert page.locator("#ibp-links-table-wrap tbody tr").count() >= 4

            page.click("#btn-run-cascade")
            page.wait_for_selector("#cascade-steps-tbody tr", timeout=8000)
            assert page.locator("#cascade-steps-tbody tr").count() == 5
            assert "БАЛАНС СОГЛАСОВАН" in page.inner_text("#cascade-status-tag")

            # 1b) Kinaxis 3-Scenario Matrix & Value Driver Tree live sliders
            page.click("#btn-cascade-matrix")
            page.wait_for_selector("#cascade-matrix-tbody tr", timeout=10000)
            assert page.locator("#cascade-matrix-tbody tr").count() == 6

            page.wait_for_selector("#vdt-grid input[data-vdt-slider]", timeout=8000)
            root_before = page.inner_text("#vdt-root-val")
            slider = page.locator("#vdt-grid input[data-vdt-slider]").first
            slider.fill("35")
            slider.dispatch_event("input")
            assert page.inner_text("#vdt-root-val") != root_before
            assert page.locator("#vdt-waterfall-svg rect").count() >= 5

            # 2) Universal Constructor: Load template -> Solve -> Save -> OptiFlow Workflow -> Breakback -> Copilot Memo
            page.click('.wb-tab[data-sheet="universal"]')
            page.click("#btn-univ-load-tmpl")
            page.click("#btn-univ-solve")
            page.wait_for_selector("#univ-res-vars-tbody tr", timeout=8000)
            assert page.locator("#univ-res-vars-tbody tr").count() >= 4

            page.click("#btn-univ-save")
            page.wait_for_selector("#univ-scenarios-tbody tr", timeout=8000)
            page.wait_for_selector("#univ-scenarios-tbody [data-restore-scn]", timeout=5000)
            page.locator("#univ-scenarios-tbody [data-restore-scn]").first.click()
            page.wait_for_timeout(400)

            # Tornado parameter sensitivity (±20%), Monte Carlo VaR & Plan-vs-Fact Bridge
            page.click("#btn-univ-tornado")
            page.wait_for_selector("#univ-tornado-wrap:not(.hidden) svg rect", timeout=8000)
            assert page.locator("#univ-tornado-wrap svg rect").count() >= 1

            page.click("#btn-univ-mc")
            page.wait_for_selector("#univ-mc-wrap:not(.hidden) svg rect", timeout=8000)
            assert page.locator("#univ-mc-wrap svg rect").count() >= 3

            page.click("#btn-univ-variance")
            page.wait_for_selector("#univ-variance-wrap:not(.hidden) tbody tr", timeout=8000)
            assert page.locator("#univ-variance-wrap tbody tr").count() >= 2

            page.select_option("#univ-wf-select", "IN_REVIEW")
            page.click("#btn-univ-wf-set")
            page.wait_for_function(
                "document.getElementById('univ-wf-badge')?.textContent?.includes('НА СОГЛАСОВАНИИ')",
                timeout=8000,
            )

            page.fill("#breakback-target", "250")
            page.click("#btn-breakback-run")
            page.wait_for_selector("#breakback-tbody tr", timeout=8000)
            assert page.locator("#breakback-tbody tr").count() >= 4
            page.wait_for_selector("#btn-breakback-apply:not(.hidden)", timeout=5000)
            page.click("#btn-breakback-apply")

            page.click("#btn-univ-copilot")
            page.wait_for_selector("#univ-copilot-memo:not(.hidden)", timeout=8000)
            assert "Заключение:" in page.inner_text("#univ-copilot-memo")

            # 3) Create empty production canvas -> add material -> edit BOM & multiple blackouts in Dimensions UI -> Gantt + Monte Carlo
            page.click('.wb-tab[data-sheet="home"]')
            page.click("#btn-new-empty")
            page.click('.wb-tab[data-sheet="dimensions"]')
            page.wait_for_selector("#project-editor-area:not(.hidden)", timeout=5000)
            # Add material MAT_UI first
            page.click('.seg-btn[data-subtab="materials"]')
            page.click("#btn-add-row")
            mat_inputs = page.locator("#editor-table-wrap tbody tr").first.locator("input")
            mat_inputs.nth(0).fill("MAT_UI")
            mat_inputs.nth(0).dispatch_event("change")

            # Add 2 blackout windows on Machine 1
            page.click('.seg-btn[data-subtab="machines"]')
            mach_inputs = page.locator("#editor-table-wrap tbody tr").first.locator("input")
            last_mach_idx = mach_inputs.count() - 1
            mach_inputs.nth(last_mach_idx).fill("20-40, 80-110")
            mach_inputs.nth(last_mach_idx).dispatch_event("change")

            # Set BOM recipe on Job 1
            page.click('.seg-btn[data-subtab="jobs"]')
            job_inputs = page.locator("#editor-table-wrap tbody tr").first.locator("input")
            last_job_idx = job_inputs.count() - 1
            job_inputs.nth(last_job_idx).fill("MAT_UI:15")
            job_inputs.nth(last_job_idx).dispatch_event("change")

            # Save & Optimize -> jumps to Gantt
            page.click("#btn-save-dataset")
            page.wait_for_selector("#gantt-viewport .gantt-job", timeout=10000)
            # Verify both blackout windows rendered on Gantt track!
            assert page.locator("#gantt-viewport .gantt-maint").count() >= 2

            # Run Monte Carlo P95 stress test & Manual Gantt Rescheduler from Gantt toolbar
            page.click("#btn-run-montecarlo")
            page.wait_for_selector("#montecarlo-box:not(.hidden)", timeout=8000)
            assert "Индекс устойчивости" in page.inner_text("#montecarlo-box")
            page.wait_for_selector("#gantt-move-bar:not(.hidden)", timeout=5000)
            page.click("#btn-gantt-mv-apply")
            page.wait_for_timeout(500)
            page.click("#btn-gantt-sync-fpa")
            page.wait_for_timeout(500)

            # 3b) MultiCube Hierarchical Pivot grouping & Hide Empty toggle
            page.click('.wb-tab[data-sheet="multicube"]')
            page.check("#mc-pivot-mode")
            page.wait_for_selector("#sheet-multicube .pivot-group-row", timeout=5000)
            assert page.locator("#sheet-multicube .pivot-group-row").count() >= 1

            # 3c) Visual Architecture Graph & Sparse N-D Hypercube Rolling Solve + SaaS Modal
            page.click('.wb-tab[data-sheet="hypercube"]')
            page.wait_for_selector("#ibp-arch-canvas .arch-node", timeout=8000)
            assert page.locator("#ibp-arch-canvas .arch-node").count() >= 6
            assert page.locator("#ibp-arch-svg path.arch-edge").count() >= 4

            page.click("#btn-hc-save")
            page.wait_for_selector("#hc-results-box:not(.hidden)", timeout=8000)
            assert "ОПТИМАЛЬНО" in page.inner_text("#hc-res-status")
            assert page.locator("#hc-time-rollup-tbody tr").count() >= 3
            assert page.locator("#hc-rollup-tbody tr").count() >= 3
            assert page.locator("#hc-hierarchy-tbody tr").count() >= 4
            assert page.locator("#hc-cells-tbody tr").count() == 24
            assert page.locator("#hc-overrides-tbody tr").count() >= 1

            # Test Pivot orientation switch & Formula Bar inspection & Hypercube Variance
            page.select_option("#hc-pivot-mode", "period_cols")
            assert page.locator("#hc-cells-tbody tr").count() >= 12
            page.locator("#hc-cells-tbody .hc-ro-cell").first.click()
            assert "fx " in page.inner_text("#hc-formula-bar")
            page.select_option("#hc-pivot-mode", "standard")
            assert page.locator("#hc-cells-tbody tr").count() == 24

            page.click("#btn-hc-variance")
            page.wait_for_selector("#hc-variance-wrap:not(.hidden) tbody tr", timeout=8000)
            assert page.locator("#hc-variance-wrap tbody tr").count() >= 1
            ov_before = page.locator("#hc-overrides-tbody tr").count()
            hc_inp = page.locator("#hc-cells-tbody .hc-cell-input").first
            hc_inp.fill("42")
            hc_inp.dispatch_event("change")
            assert page.locator("#hc-overrides-tbody tr").count() >= ov_before + 1
            assert page.locator("#hc-trend-svg rect").count() >= 6
            page.wait_for_function(
                "document.querySelectorAll('#hc-saved-select option').length >= 2",
                timeout=5000,
            )
            assert page.inner_text("#hc-version-badge") == "v1"

            page.fill("#hc-comment-cell", "М2|Урал")
            page.fill("#hc-comment-input", "@cfo check buffer")
            page.click("#btn-hc-comment-add")
            page.wait_for_function(
                "document.getElementById('hc-comments-list')?.textContent?.includes('@cfo check buffer')",
                timeout=5000,
            )
            page.click("#btn-hc-save")
            page.wait_for_function(
                "document.getElementById('hc-version-badge')?.textContent === 'v2'",
                timeout=5000,
            )

            # 3d) AI Sheet -> Pareto Frontier Cost vs SLA chart
            page.click('.wb-tab[data-sheet="ai"]')
            page.click("#btn-run-pareto")
            page.wait_for_selector("#pareto-tbody tr", timeout=15000)
            assert page.locator("#pareto-tbody tr").count() == 5
            assert page.locator("#pareto-svg circle").count() == 5

            page.click("#btn-saas-arch")
            page.wait_for_selector("#saas-modal:not(.hidden)", timeout=5000)
            saas_txt = page.inner_text("#saas-arch-info")
            assert "CREATE TABLE IF NOT EXISTS hypercubes" in saas_txt
            assert "HiGHS LP тест:" in saas_txt
            page.click("#btn-close-saas")

            # 3e) Data Quality Firewall modal, Live WebSocket badge & Command Palette
            assert "Онлайн" in page.inner_text("#ws-live-badge")
            page.click("#btn-dq-audit")
            page.wait_for_selector("#dq-modal:not(.hidden)", timeout=5000)
            assert "Качество" in page.inner_text("#dq-score-badge")
            page.click("#btn-close-dq")

            page.click("#btn-cmd-palette")
            page.wait_for_selector("#cmd-palette-modal:not(.hidden)", timeout=5000)
            page.fill("#cmd-palette-input", "Ганта")
            page.press("#cmd-palette-input", "Enter")
            page.wait_for_selector("#sheet-gantt.active", timeout=5000)

            # 3f) UX Dashboard Builder & Process/Action Chains
            page.click('.wb-tab[data-sheet="ux"]')
            page.wait_for_selector("#ux-widgets-canvas", timeout=5000)
            w_before = page.locator("#ux-widgets-canvas > div").count()
            page.select_option("#ux-widget-kind", "chart_trend")
            page.fill("#ux-widget-title", "Тренд куба SVG")
            page.click("#btn-ux-add-widget")
            assert page.locator("#ux-widgets-canvas > div").count() == w_before + 1
            assert page.locator("#ux-widgets-canvas svg rect").count() >= 3
            page.click("#btn-ux-save-dash")
            page.click("#btn-ux-run-proc")
            page.wait_for_selector("#ux-proc-report:not(.hidden)", timeout=10000)
            assert "[ОК]" in page.inner_text("#ux-proc-report")

            # 4) Verify D01.01 audit logs populated & responsive layout has zero desktop/mobile overflow
            page.click('.wb-tab[data-sheet="d01"]')
            page.wait_for_selector("#script-logs-tbody tr", timeout=5000)
            assert page.locator("#script-logs-tbody tr").count() >= 3

            assert not page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            page.set_viewport_size({"width": 390, "height": 844})
            page.click('.wb-tab[data-sheet="cockpit"]')
            assert not page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=3.0)

    assert page_errors == [], f"Uncaught page errors: {page_errors}"
    assert console_errors == [], f"Browser console errors: {console_errors}"
