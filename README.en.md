# OptiForge — Enterprise EPM / IBP & Neural-Heuristic APS Platform

[🇷🇺 Русская версия (README.md)](README.md)

**OptiForge** is an open-source Enterprise Performance Management (**EPM / IBP**) and Advanced Planning & Scheduling (**APS**) platform uniting N-dimensional financial hypercubes, an optional **Rust PyO3 native core** (`optiforge_core`), the exact **HiGHS (LP / MILP)** optimizer, a shop-floor metaheuristic scheduler (**ALNS + Simulated Annealing + NeuroSchedule MLP**), and a closed-loop **APS → FP&A** bridge.

## Interface Screenshots

| Executive Cockpit (IBP & Drivers) | Gantt + Explainable Solver | N-D Hypercubes (Pivot & Formulas) |
| :---: | :---: | :---: |
| ![Executive Cockpit](docs/assets/cockpit.png) | ![Gantt and Explainable Solver](docs/assets/gantt_explain.png) | ![N-D Hypercubes](docs/assets/hypercubes.png) |

---

## Core Capabilities

### 1. Shop-Floor Scheduling (APS) & Native Rust Core — `app/engine/`, `rust_core/`
- **ALNS + Simulated Annealing + Multi-Start** (`alns.py`, `compiled.py`, `evaluator.py`): flat integer-indexed engine with zero ORM overhead in hot loops.
- **Native Rust PyO3 Core (`optiforge_core`):** optional compiled extension providing `SparseHypercube` (**1B logical cells** with 50k non-zeros, axis aggregation, and viewport slicing in ~38 ms) and GIL-free `fast_annealing_sequence` (**10,000 SA iterations over 100 jobs in ~3 ms**).
- **Industrial Physics:** sequence-dependent changeover/cleaning matrices, machine speeds, shift/PM blackout windows, precedence DAGs, overtime, FIFO perishable inventory (`spoilage_cost`), warehouse caps, and **HiGHS MILP** procurement (`procurement.py`).
- **NeuroSchedulePolicy (`neural.py`):** 3-layer NumPy Residual MLP (`14 → 48 → 48 → 2`, GELU + AdamW) trained on elite ALNS schedules to predict tardiness risk and priority weights.
- **Explainable Solver & What-If Stress Simulator (`explainer.py`):** deterministic cost-driver decomposition, bottleneck marginal cost-of-delay (`₽/hr`), and 1-click *Base vs Stress* simulation (line outage, material price shock, rush demand) with direct EBITDA delta.
- **6 Industry Presets (`app/io/presets.py`):** Dairy Plant, Pharma Cleanroom, FMCG Bottling (150 orders), CNC Metalworking (DAG), Apparel Sewing, and E-Commerce Fulfillment (WB/Ozon).

### 2. N-D Hypercubes (OLAP / FP&A) & Business Solver — `app/universal/`, `app/olap/`
- **N-D Hypercube (`hypercube.py`):** dimensions, hierarchies (`parent_map`), active subsets, element properties, cell-level access (`DCA`), `rolling_stock` balances, and automatic **HiGHS LP/MILP** compilation.
- **AST Formula Engine (`multicube.py`):** safe evaluation of time & conditional formulas (`IF`, `LAG`, `LEAD`, `MOVINGSUM`, `CUMULATE`, `FX_RATE()`) and multi-currency `fx_converted_totals`.
- **Closed-Loop `APS → FP&A` Bridge (`fpa_bridge.py`):** translates shop-floor OPEX, setups, overtime, procurement, and order revenue into `APS_REV` / `APS_OPEX` to solve `EBITDA`, `CASH_BAL`, and `CREDIT_LINE`.
- **Universal Business Solver (`solver.py`):** arbitrary LP/MILP/QP models, Shadow Prices, Top-Down `Breakback`, **Elastic Relaxation IIS**, and multi-domain IBP cascade (`cascade.py`).

### 3. CFO Risk Analytics, Enterprise Backend & Alerts — `app/api/`, `app/universal/`
- **CFO Analytics:** Tornado sensitivity (`±%`), Monte Carlo **VaR 95%**, Plan-vs-Actual variance bridge (`variance.py`), Board Pack reports (HTML/PDF & Markdown), Control Tower alerts (`alerts.py`) with **Telegram Bot API & Webhook** dispatch (`POST /api/alerts/dispatch`).
- **Security & Scale:** workspace isolation (`X-Workspace-Id`), RBAC (`director`, `analyst`, `viewer`), revocable API keys (`ofk_...`), session rotation/revocation, Rate Limiter, optimistic locking (`409`), SQLite WAL / PostgreSQL (`asyncpg`), Redis Pub/Sub WebSocket hub, S3/MinIO ObjectStore, Prometheus `/metrics`, and official **Python SDK** (`sdk/optiforge_client.py`).

---

## Quick Start

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8095
```

Web UI: `http://127.0.0.1:8095` • Swagger API: `http://127.0.0.1:8095/docs` • Metrics: `http://127.0.0.1:8095/metrics`

### Optional: Build Native Rust Core (`optiforge_core`)
```bash
cd rust_core && PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1 ../.venv/bin/maturin build --release
../.venv/bin/pip install --force-reinstall target/wheels/*.whl && rm -rf target
```

## Tests & Linting

```bash
ruff check app sdk tests
.venv/bin/python -m pytest -v
```
