# OptiForge — Cloud IBP & Neural-Heuristic APS Platform

**OptiForge** is a production-grade Cloud Integrated Business Planning (IBP) and Advanced Planning & Scheduling (APS) platform. It combines a flat, zero-overhead Python optimization engine (**ALNS + Simulated Annealing + Multi-Start `ProcessPoolExecutor`**), a self-supervised **NeuroSchedule Residual MLP** (`14 -> 48 -> 48 -> 2`, GELU + AdamW), and an interactive dark-telemetry cloud UI with drag-and-drop Excel/CSV table ingestion, live SSE convergence streaming, and zoomable Gantt visualization.

## Architecture

- **Flat Integer-Indexed Engine (`app/engine/compiled.py`, `evaluator.py`)**: Compiles domain tables into dense matrices and contiguous tuples—zero Pydantic or Pandas overhead inside hot optimization loops. Supports sequence-dependent setup/wash matrices, eligible machine routing, scheduled maintenance blackout windows, overtime thresholds, and chronological BOM raw-material stock balance.
- **ALNS + Simulated Annealing (`app/engine/alns.py`)**:
  - **Destroy Operators**: `worst_cost`, `shaw_related`, `bottleneck_block`, `random_destroy`
  - **Repair Operators**: `best_insertion`, `regret_2`, `family_cluster`, `neural_guided`
  - **Adaptive Roulette Selection**: Ropke-Pisinger segment updates, Metropolis acceptance with reheating, anytime time-budget enforcement, and `ProcessPoolExecutor` multi-start execution.
- **NeuroSchedule MLP Policy (`app/engine/neural.py`)**: Pure vectorized NumPy 3-layer Residual MLP trained via self-supervised imitation on elite ALNS solutions to predict job urgency ranks and bottleneck delay risk across 14 structural features.
- **Zero-Trust Constraint Auditor (`app/engine/validator.py`)**: Independently verifies 100% job completeness/uniqueness, non-overlapping timelines, machine eligibility, release times, setup durations, maintenance avoidance, and BOM material stockouts.
- **Spreadsheet I/O (`app/io/spreadsheets.py`)**: Parses multi-sheet `.xlsx`, `.csv` (EN/RU column aliases), and `.json` files, and exports formatted 4-sheet executive Excel workbooks.
- **Cloud API & UI (`app/api/`, `app/static/`)**: FastAPI + SQLite (WAL) + Server-Sent Events (SSE) live streaming + precision-dark SPA.

## Quickstart

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Open `http://127.0.0.1:8080` in your browser.

### Docker Cloud Run

```bash
docker compose up --build
```

## Verification

```bash
.venv/bin/ruff check app tests
.venv/bin/pytest -v
```
