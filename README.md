# OptiForge — Enterprise EPM / IBP & Neural-Heuristic APS Platform

**OptiForge** — корпоративная платформа интегрированного бизнес-планирования (**EPM / IBP**) и производственного планирования (**APS**), объединяющая в одном контуре многомерные финансовые гиперкубы, точный математический оптимизатор **HiGHS (LP / MILP)**, цеховой метаэвристический планировщик (**ALNS + NeuroSchedule MLP**) и замкнутый цикл передачи экономики цеха в бюджет (**APS → FP&A**).

---

## Ключевые возможности

### 1. Цеховое планирование и расписания (APS) — `app/engine/`
- **ALNS + Simulated Annealing + Multi-Start** (`alns.py`, `compiled.py`, `evaluator.py`): плоский целочисленный движок без накладных расходов ORM внутри горячих циклов.
- **Производственная физика:** матричные переналадки/мойки по семействам SKU, допуски и скорости линий, окна ППР/смен (`blackout_windows`), технологические маршруты предшествования (DAG), сверхурочные.
- **Склад, закупки и скоропорт:** хронологический баланс сырья по рецептурам BOM, FIFO-списание по сроку годности (`spoilage_cost`), лимиты ёмкости склада, стоимость хранения и автоматический подбор закупок через **HiGHS MILP** (`procurement.py`).
- **Нейросеть `NeuroSchedulePolicy`** (`neural.py`): 3-слойный Residual MLP на NumPy (`14 → 48 → 48 → 2`, GELU + AdamW), обучаемый на элитных решениях ALNS для оценки риска срыва сроков и приоритетов.
- **Стресс-анализ и ручная правка:** граница Парето *Издержки vs SLA* (`pareto.py`), Монте-Карло P50/P95 (`montecarlo.py`), аудит и авто-исправление аномалий данных (`dq_firewall.py`), drag-and-drop перестановка операций на Ганте (`rescheduler.py`).

### 2. N-мерные гиперкубы (OLAP / FP&A) и MILP-конструктор — `app/universal/`, `app/olap/`
- **N-D Hypercube** (`hypercube.py`): произвольные измерения, иерархии (`parent_map`), подмножества (`subsets`), свойства элементов (`properties`), управление доступом (`DCA` Read/Write), переходящие остатки (`rolling_stock`) и авто-компиляция в **HiGHS LP/MILP**.
- **Формульный движок (AST)** (`multicube.py`): безопасное вычисление временных и условных формул (`IF`, `LAG`, `LEAD`, `MOVINGSUM`, `CUMULATE`, `FX_RATE()`), свёртка по периодам (`Квартал`, `Год`).
- **Мультивалютный FX-движок:** базовая валюта, курсы `fx_rates` по периодам и автоматический пересчёт итогов (`fx_converted_totals`).
- **Closed-Loop мост `APS → FP&A`** (`fpa_bridge.py`): трансляция затрат цеха (работа, переналадки, сверхурочные, хранение, порча, закупки) и выручки по заказам в финансовый гиперкуб с расчётом `EBITDA`, `CASH_BAL` и потребности в кредитной линии `CREDIT_LINE`.
- **Универсальный бизнес-солвер** (`solver.py`): произвольные LP/MILP/QP-модели, двойственные теневые цены (Shadow Prices), Top-Down `Breakback`, **Elastic Relaxation IIS** для точной диагностики несовместных ограничений, сквозной **IBP-каскад** холдинга (`cascade.py`).

### 3. Риск-аналитика CFO, UX-конструктор и веб-интерфейс — `app/static/`
- **Финансовая аналитика:** Торнадо-анализ чувствительности (`±%`), бизнес-Монте-Карло **VaR 95%**, факторный мост План–Факт (`variance.py`), отчёты **Board Pack** (HTML/PDF и Markdown), Control Tower алерты (`alerts.py`).
- **Русскоязычный веб-интерфейс (10 рабочих листов):** Кабинет директора (с лентой согласований и деревом драйверов), График Ганта, Мультикуб, Конструктор бизнеса (MILP), Кубы N-D (с переключателем **Pivot**-ориентации, **строкой формул** и вставкой `Ctrl+V` из Excel), Конструктор UX-дашбордов и цепочек процессов (`ux_builder.py`), быстрая палитра команд `Ctrl+K`.

### 4. Enterprise Backend, Безопасность и SDK — `app/api/`, `app/storage/`, `sdk/`
- **Мультитенантность и безопасность:** строгая изоляция контуров (`X-Workspace-Id`), RBAC (`director`, `analyst`, `viewer`), сервисные API-ключи (`ofk_...`) с отзывом, отзыв и ротация пользовательских сессий (`/api/auth/logout`, `/api/auth/refresh`), `CORSMiddleware`, sliding-window Rate Limiter (`429`), оптимистичная блокировка версий (`409 Conflict`), аудит-лог и Time-Travel откат сценариев.
- **Хранилище и кластер:** SQLite (WAL) с версионированными миграциями (`migrations.py`) + пуловый **PostgreSQL** (`asyncpg`, `pg_adapter.py`), **Redis** Pub/Sub для WebSocket-хаба и статусов задач (`realtime.py`, `jobs.py`), **S3 / MinIO** ObjectStore (`object_store.py`).
- **Интеграции и наблюдаемость:** SQL/REST/1C OData-коннекторы с авто-планировщиком и Write-Back вебхуками (`pipelines.py`), OpenMetrics `/metrics` для Prometheus, структурированные JSON-логи с `X-Request-Id` и официальный **Python SDK** (`sdk/optiforge_client.py`).

---

## Быстрый старт

### Локальный запуск
```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8095
```
Веб-интерфейс: `http://127.0.0.1:8095` • Swagger API: `http://127.0.0.1:8095/docs` • Метрики: `http://127.0.0.1:8095/metrics`

### Docker Compose (PostgreSQL + Redis + Caddy)
```bash
OPTIFORGE_SESSION_SECRET="your-strong-secret-at-least-32-chars" docker compose up -d --build
```

### Пример использования Python SDK
```python
from sdk import OptiForgeClient

with OptiForgeClient("http://127.0.0.1:8095", token="ofk_...", workspace_id="default") as client:
    # 1. Проверить состояние системы
    print(client.diagnostics())

    # 2. Передать экономику цеха APS в FP&A гиперкуб
    fpa = client.sync_aps_to_fpa(dataset_id="ds_1", revenue_per_order=150_000.0)
    print("EBITDA цеха:", fpa["net_aps_ebitda_rub"])
```

---

## Структура репозитория

```text
optiforge/
├── app/
│   ├── api/            # FastAPI роуты, async job manager, Redis WebSocket hub
│   ├── domain/         # Pydantic-модели предметной области и ошибки
│   ├── engine/         # APS-движок (ALNS, evaluator, neural MLP, pareto, DQ, APS->FP&A)
│   ├── integrations/   # SQL / REST / 1C OData коннекторы и планировщик пайплайнов
│   ├── io/             # Пресеты заводов и парсинг/экспорт Excel/CSV
│   ├── olap/           # Справочники, мультикуб, безопасный AST-парсер формул
│   ├── static/         # Веб-интерфейс (index.html, app.js, cockpit.js, styles.css)
│   ├── storage/        # SQLite/PostgreSQL репозиторий, миграции, S3 ObjectStore
│   ├── universal/      # HiGHS MILP/LP солвер, N-D Hypercube, UX Builder, VaR, Tornado, Board Pack
│   ├── config.py       # Конфигурация среды и production safety checks
│   └── main.py         # Фабрика приложения, CORS, Rate Limiter, JSON-логи
├── sdk/                # Официальный Python-клиент (OptiForgeClient)
├── tests/              # 72 автотеста (unit, API, security, Redis, Playwright E2E)
├── docker-compose.yml  # Продовый стек: PostgreSQL 16 + Redis 7 + OptiForge + Caddy
└── Dockerfile
```

## Проверки и тесты

```bash
ruff check app sdk tests
.venv/bin/python -m pytest -v
```
