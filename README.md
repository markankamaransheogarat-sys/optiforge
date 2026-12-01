# OptiForge — Enterprise EPM / IBP & Neural-Heuristic APS Platform

[🇬🇧 English README](README.en.md)

**OptiForge** — корпоративная платформа интегрированного бизнес-планирования (**EPM / IBP**) и производственного планирования (**APS**), объединяющая в одном контуре многомерные финансовые гиперкубы, нативное **Rust PyO3 ядро** (`optiforge_core`), точный математический оптимизатор **HiGHS (LP / MILP)**, цеховой метаэвристический планировщик (**ALNS + NeuroSchedule MLP**) и замкнутый цикл передачи экономики цеха в бюджет (**APS → FP&A**).

## Скриншоты интерфейса

| Кабинет директора (IBP & Драйверы) | Гант + Explainable Solver | Кубы N-D (Pivot & Формулы) |
| :---: | :---: | :---: |
| ![Кабинет директора](docs/assets/cockpit.png) | ![Гант и объяснение решения](docs/assets/gantt_explain.png) | ![N-D Кубы](docs/assets/hypercubes.png) |

---

## Ключевые возможности

### 1. Цеховое планирование и расписания (APS) — `app/engine/`
- **ALNS + Simulated Annealing + Multi-Start** (`alns.py`, `compiled.py`, `evaluator.py`): плоский целочисленный движок без накладных расходов ORM внутри горячих циклов.
- **Производственная физика:** матричные переналадки/мойки по семействам SKU, допуски и скорости линий, окна ППР/смен (`blackout_windows`), технологические маршруты предшествования (DAG), сверхурочные.
- **Склад, закупки и скоропорт:** хронологический баланс сырья по рецептурам BOM, FIFO-списание по сроку годности (`spoilage_cost`), лимиты ёмкости склада, стоимость хранения и автоматический подбор закупок через **HiGHS MILP** (`procurement.py`).
- **Нейросеть `NeuroSchedulePolicy`** (`neural.py`): 3-слойный Residual MLP на NumPy (`14 → 48 → 48 → 2`, GELU + AdamW), обучаемый на элитных решениях ALNS для оценки риска срыва сроков и приоритетов.
- **Стресс-анализ, объяснение и ручная правка:** кнопка **«Почему так посчиталось?»** (`explainer.py` — декомпозиция издержек, узкие места и маржинальная цена часа простоя), **What-If Стресс-симулятор** (поломка линии, сырьё +20%, срочные заказы в 1 клик с дельтой EBITDA), граница Парето *Издержки vs SLA* (`pareto.py`), Монте-Карло P50/P95 (`montecarlo.py`), аудит данных (`dq_firewall.py`), drag-and-drop перестановка на Ганте (`rescheduler.py`) и **6 отраслевых пресетов** (молочка, фарма, FMCG, ЧПУ-металлообработка, швейный цех, фулфилмент WB/Ozon).
- **Нативное Rust PyO3-ядро (`rust_core/` / `native_core.py`):** опциональное расширение `optiforge_core` с разреженным N-D кубом `SparseHypercube` (**1 млрд логических ячеек** с 50k активными значениями и агрегацией за ~38 мс) и без-GIL отжигом `fast_annealing_sequence` (**10 000 итераций на 100 заказах за ~3 мс**).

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
- **Интеграции, алерты и наблюдаемость:** SQL/REST/1C OData-коннекторы с авто-планировщиком (`pipelines.py`), отправка критических алертов Control Tower в **Telegram Bot API и Webhook** (`POST /api/alerts/dispatch`), OpenMetrics `/metrics` для Prometheus, структурированные JSON-логи с `X-Request-Id` и официальный **Python SDK** (`sdk/optiforge_client.py`).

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

## Как это работает под капотом

### 1. Цеховой движок (APS): ALNS + Отжиг + Нейросеть
1. **Компиляция в плоские массивы (`app/engine/compiled.py`):** таблицы заказов, станков, переналадок, окон ППР и материалов переводятся в плоские кортежи с целочисленными индексами — без накладных расходов ORM/Pydantic внутри цикла поиска.
2. **Базовый старт и нейро-оценка (`baselines.py`, `neural.py`):** строятся базовые расписания (`EDD`, `SPT`, `WSPT`, `ATCS`, `MIN_SETUP`). Параллельно 3-слойный Residual MLP (`14 → 48 → 48 → 2`) оценивает 14 признаков каждого заказа (запас времени, конкуренция до дедлайна, дефицитность сырья, доля семейства) и предсказывает приоритет и риск срыва срока.
3. **Поиск оптимума (`alns.py`):** на каждой итерации оператор разрушения (`worst_cost`, `shaw_related`, `bottleneck_block`, `random_destroy`) извлекает часть заказов, а оператор восстановления (`best_insertion`, `regret_2`, `family_cluster`, `neural_guided`) заново распределяет их по линиям.
4. **Имитация отжига (Simulated Annealing):** чтобы не застрять в локальном минимуме, в начале расчёта алгоритм с вероятностью $\exp(-\Delta / T)$ допускает временное небольшое ухудшение стоимости (`delta >= 0`), постепенно снижая порог `temp *= 0.965` до `min_temp = 0.5` (с повторным подогревом при застое более 60 итераций).
5. **Единая целевая функция (`evaluator.py`):**
   ```text
   total_cost = tardiness_cost + setup_cost + run_cost + overtime_cost
              + makespan_cost + stockout_penalty + holding_cost + spoilage_cost
   ```
   Внутри каждого прогона дополнительно проверяются технологический DAG предшественников, окна недоступности (`blackouts`), FIFO-партии скоропортящегося сырья и лимиты склада.

### 2. Замкнутый цикл `APS → FP&A` (`app/engine/fpa_bridge.py`)
При вызове `POST /api/schedule/{dataset_id}/sync-to-fpa` (или нажатии кнопки на Ганте):
- Выручка по заказам и операционные затраты каждой операции (`run + overtime + setup + tardiness`) распределяются по временным бакетам `M1, M2, M3`.
- Затраты на закупки сырья, хранение и порчу распределяются (`60%` в `M1`, `40%` в `M2`).
- Значения передаются в `APS_REV` и `APS_OPEX` финансового N-D гиперкуба, после чего **HiGHS** автоматически пересчитывает `EBITDA = APS_REV - APS_OPEX`, денежный остаток `CASH_BAL` (с неснижаемым страховым остатком `>= 50 000 ₽`) и минимальную кредитную линию `CREDIT_LINE`.

### 3. N-D Гиперкубы и Универсальный солвер (`app/universal/`)
- Измерения (с учётом активных подмножеств `active_subsets`) × горизонт периодов разворачиваются в линейную/целочисленную матрицу для **HiGHS** (`decision` и `rolling_stock` балансы остатков).
- После решения солвера в хронологическом порядке выполняется DAG формул (`evaluate_safe_formula` на базе AST-белого списка) и мультивалютный пересчёт итогов `fx_converted_totals`.
- При несовместности (`INFEASIBLE`) запускается **Elastic Relaxation LP**, который находит минимальные ослабления ограничений и точно указывает дефицитный ресурс.

---

## Рабочие листы веб-интерфейса (10 вкладок)

| Лист | Назначение |
| :--- | :--- |
| **★ Кабинет директора** | Сигналы по доменам, дерево драйверов EBITDA, лента согласований моделей, журнал аудита, 1-click демо-холдинг, выгрузка Board Pack. |
| **Главная и Блок-схема** | Обзор проекта, выбор пресетов заводов, создание нового пустого контура. |
| **D01.01 Импорт/экспорт и логи** | Загрузка Excel/CSV, вставка `Ctrl+V`, SQL/HTTP/ERP коннекторы, DQ Firewall, журнал выполнения скриптов и ошибок. |
| **Измерения (Справочники)** | Табличные редакторы заказов, линий и окон ТО, матрицы переналадок, сырья (BOM) и поставщиков. |
| **Мультикуб: План и Сравнение (Δ)** | Плоские/сводные таблицы плана, пользовательские KPI-формулы, сравнение версий графика и баланс материалов. |
| **График Ганта и Причины** | Интерактивный Гант, drag-and-drop перестановка операций с пересчётом конфликтов, Монте-Карло P95 и кнопка передачи в FP&A. |
| **Оптимизация и Нейросеть** | График сходимости ALNS, адаптивные веса операторов, бенчмарк 7 алгоритмов, граница Парето и дообучение NeuroSchedule MLP. |
| **Конструктор бизнеса (MILP)** | Создание произвольных LP/MILP/QP моделей, AI/NL-генератор, Торнадо (±%), Монте-Карло VaR, План–Факт мост, Breakback и откат сценариев. |
| **🧊 Кубы N-D и Граф** | Конструктор многомерных кубов (измерения, группы, свойства, подмножества, курсы FX, формулы, межкубовые связи), сетка с Pivot-режимом и строкой формул, граф IBP. |
| **🧩 Конструктор UX** | Сборка пользовательских дашбордов (KPI, таблицы, тренд-графики SVG, узкие места) и настройка многошаговых цепочек процессов. |

---

## Переменные окружения (`.env` для продакшена)

| Переменная | По умолчанию | Описание |
| :--- | :--- | :--- |
| `OPTIFORGE_ENV` | `dev` | Режим работы (`dev` или `prod`). В `prod` включается fail-fast проверка секретов, авторизации и CORS. |
| `OPTIFORGE_REQUIRE_AUTH` | `0` | `1` — обязательная авторизация по токену/сессии/API-ключу (`ofk_...`). |
| `OPTIFORGE_SESSION_SECRET` | случайный в `dev` | Секрет подписи сессионных токенов (`>= 24` символов в `prod`). |
| `OPTIFORGE_CORS_ORIGINS` | `*` | Разрешённые домены CORS через запятую (в `prod` wildcard `*` запрещён). |
| `OPTIFORGE_DATABASE_URL` | `""` | DSN PostgreSQL (`postgresql://...`) для пулового адаптера `asyncpg` и кластерной синхронизации. |
| `OPTIFORGE_REDIS_URL` | `""` | URL Redis (`redis://...`) для Pub/Sub WebSocket-хаба и кросс-воркерных статусов задач. |
| `OPTIFORGE_S3_BUCKET` / `OPTIFORGE_S3_ENDPOINT` | `""` | Настройки S3 / MinIO для хранения весов нейросети и архивов XLSX / Board Pack. |
| `OPTIFORGE_RATE_LIMIT_RPM` / `OPTIFORGE_LOGIN_RATE_LIMIT_RPM` | `300` / `20` | Лимиты запросов в минуту на `/api/*` и `/api/auth/login`. |
| `OPTIFORGE_MAX_HYPERCUBE_CELLS` | `50000` | Максимальное число ячеек декартова произведения гиперкуба (защита от OOM). |
| `OPTIFORGE_SCHEDULER_ENABLED` / `OPTIFORGE_SCHEDULER_POLL_SEC` | `1` / `30.0` | Включение и интервал опроса фонового планировщика ERP-пайплайнов. |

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
├── rust_core/          # Нативное Rust PyO3 ядро (SparseHypercube + Native SA)
├── sdk/                # Официальный Python-клиент (OptiForgeClient)
├── tests/              # 78 автотестов (unit, API, security, Rust core, Playwright E2E)
├── docker-compose.yml  # Продовый стек: PostgreSQL 16 + Redis 7 + OptiForge + Caddy
└── Dockerfile
```

## Проверки и тесты

```bash
ruff check app sdk tests
.venv/bin/python -m pytest -v
```
