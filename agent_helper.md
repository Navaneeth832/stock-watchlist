# Stock Pulse — Codebase & Architecture Guide (`agent_helper.md`)

> Reference guide for developers and AI agents working in `/home/navaneeth/Projects/stock_watchlist`.

---

## 1. Overview & Tech Stack

**Stock Pulse** is a full-stack stock watchlist, portfolio analytics, and quarterly earnings platform built with a micro-frontend (MFE) shell, a Python Backend-for-Frontend (BFF), event-driven alerting via PostgreSQL CDC + RabbitMQ, Redis cache-aside quote serving, and a simulated real-time market feed.

| Layer | Technology | Location |
|---|---|---|
| Frontend Shell & MFEs | React Native / Expo Web (TypeScript, npm workspaces) | `apps/shell-app`, `packages/mfe-*` |
| BFF API & WebSocket Server | FastAPI, Uvicorn, Pydantic v2 (`:8000`) | `apps/bff-server` |
| Market Tick Generator | FastAPI + background asyncio loop (`:8001`) | `services/market-simulator` |
| Alert Rule Engine (CDC Worker) | Async Python worker (Postgres `LISTEN/NOTIFY` + RabbitMQ) | `services/alert-cdc-worker` |
| News Dip-Risk Analyzer | Groq API (`openai/gpt-oss-120b` via `httpx`) + deterministic fallback | `services/news_analyzer.py` |
| Shared Messaging | `aio-pika` topic exchange + durable queues | `services/common_events.py` |
| Relational Store & CDC | PostgreSQL 16 (`holdings`, `dividends`, `alert_rules`) | `infra/docker-compose.yml` |
| Document Store | MongoDB 7 (`earnings_snapshots`, `market_news`) | `infra/docker-compose.yml` |
| Cache | Redis 7 (`quote:<TICKER>`, `top_movers`) | `infra/docker-compose.yml` |
| Message Broker | RabbitMQ 3 (`stockpulse.events` topic exchange) | `infra/docker-compose.yml` |
| Observability | Prometheus (`/metrics` scrape) + Grafana (`:3001`) | `infra/prometheus.yml` |

---

## 2. Repository Map

```text
.
├── docker-compose.yml              # Root Compose entrypoint (includes infra/docker-compose.yml)
├── package.json                    # npm workspaces + lint / web / docker scripts
├── eslint.config.mjs               # Flat ESLint config for JS/TS workspaces
├── .dockerignore
├── .github/workflows/ci-security.yml  # Ruff, Bandit, ESLint, npm audit, CodeQL
├── apps/
│   ├── bff-server/                 # FastAPI BFF (:8000)
│   │   ├── main.py                 # App factory, lifespan (DB init, seed, RabbitMQ consumer), /health, /metrics
│   │   ├── config.py               # Pydantic BaseSettings (reads env vars / .env)
│   │   ├── dependencies.py         # FastAPI Depends helpers (503 when store unavailable)
│   │   ├── logging_config.py       # Single-line JSON logger ("stockpulse.bff")
│   │   ├── requirements.txt        # Shared Python deps for BFF, simulator, and CDC worker
│   │   ├── .env.example            # Host-dev defaults (localhost ports)
│   │   ├── cache/redis_client.py   # Cache-aside quote/top-movers logic + Prometheus counters
│   │   ├── db/
│   │   │   ├── postgres.py         # asyncpg pool, DDL + notify_alert_rule_change() CDC trigger, queries
│   │   │   ├── mongo.py            # Motor client, indexes, earnings/news queries
│   │   │   └── seed.py             # Idempotent seed data (10 tickers, holdings, dividends, alerts, earnings, news)
│   │   ├── routers/
│   │   │   ├── watchlist.py        # GET /api/v1/watchlist
│   │   │   ├── alerts.py           # GET/POST /api/v1/alerts
│   │   │   ├── news.py             # POST /api/v1/news (Groq AI dip scoring + Mongo + RabbitMQ)
│   │   │   ├── portfolio.py        # GET /api/v1/portfolio/summary
│   │   │   ├── earnings.py         # GET /api/v1/earnings/{ticker}
│   │   │   └── ws_alerts.py        # WS /ws/alerts
│   │   ├── schemas/models.py       # Pydantic request/response schemas
│   │   ├── ws/alert_manager.py     # WebSocket client registry, alert broadcast, Prometheus WS metrics
│   │   └── tests/                  # FastAPI TestClient unit tests (mocked stores/WS)
│   └── shell-app/                  # Expo / React Native Web shell (:3000 in Docker)
│       ├── App.tsx                 # Tab navigation, WS /ws/alerts client, alert toast banner, cache badge
│       ├── metro.config.js         # Monorepo watchFolders & nodeModulesPaths for workspace packages
│       ├── app.json                # Expo web Metro bundler config
│       └── .env.example            # EXPO_PUBLIC_BFF_URL / EXPO_PUBLIC_WS_URL
├── packages/                       # Internal MFE workspace packages consumed by shell-app
│   ├── mfe-watchlist/src/WatchlistMfe.tsx  # Live watchlist quotes, top movers, alert creation modal
│   ├── mfe-portfolio/src/PortfolioMfe.tsx  # Sector concentration ring/warning + dividend calendar
│   └── mfe-earnings/src/EarningsMfe.tsx    # Quarterly earnings snapshot deltas + sentiment news
├── services/
│   ├── common_events.py            # RabbitMQ topology, retry connect, EventPublisher, consume_events
│   ├── news_analyzer.py            # Groq openai/gpt-oss-120b news dip-risk scorer + deterministic fallback
│   ├── market-simulator/main.py    # Tick loop (2.5s) + news sim loop (45s) -> BFF / Redis / RMQ; /simulate/* API
│   ├── alert-cdc-worker/main.py    # Postgres LISTEN/NOTIFY + RabbitMQ price.updated & news.published -> alert.triggered
│   └── tests/test_streaming_and_cdc.py  # Unit tests for simulator, CDC rule engine, and event codec
└── infra/
    ├── docker-compose.yml          # Full 10-container stack definition
    ├── Dockerfile.python           # Multi-target Python 3.11 image (bff-server, market-simulator, alert-cdc-worker)
    ├── Dockerfile.web              # Node 20 Expo web build -> nginx:1.27-alpine runtime
    ├── nginx.conf                  # SPA fallback, immutable /_expo/ cache, /healthz endpoint
    ├── prometheus.yml              # Scrapes prometheus:9090, bff-server:8000/metrics, market-simulator:8001/metrics
    └── grafana/                    # Provisioned Prometheus datasource, 4-panel dashboard & >500ms alert rule
```

---

## 3. System Architecture & Data Flows

### High-Level Component Architecture

```mermaid
flowchart LR
    User["Browser / Expo Client (:3000)"]
    BFF["bff-server (:8000)"]
    Sim["market-simulator (:8001)"]
    CDC["alert-cdc-worker"]
    Redis[("Redis :6379")]
    PG[("PostgreSQL :5432")]
    Mongo[("MongoDB :27017")]
    RMQ[("RabbitMQ :5672")]
    Prom["Prometheus :9090"]
    Graf["Grafana :3001"]

    User -- "HTTP REST + WS /ws/alerts" --> BFF
    BFF -- "cache-aside quotes" --> Redis
    BFF -- "holdings, dividends, alert_rules" --> PG
    BFF -- "earnings_snapshots, market_news" --> Mongo
    Sim -- "write quote:* & top_movers" --> Redis
    Sim -- "POST /api/v1/news (every 45s)" --> BFF
    BFF -- "publish news.published" --> RMQ
    Sim -- "publish price.updated" --> RMQ
    RMQ -- "consume price.updated & news.published" --> CDC
    PG -- "LISTEN/NOTIFY alert_rules_changed" --> CDC
    CDC -- "mark_rule_triggered (UPDATE)" --> PG
    CDC -- "publish alert.triggered" --> RMQ
    RMQ -- "consume alert.triggered" --> BFF
    Prom -- "scrape /metrics" --> BFF
    Graf -- "query" --> Prom
```

### Key Runtime Flows

#### A. Watchlist Quotes & Redis Cache-Aside
1. `services/market-simulator/main.py` initializes 10 watchlist tickers (`AAPL`, `NVDA`, `MSFT`, `GOOGL`, `AMZN`, `RELIANCE`, `TCS`, `INFY`, `HDFCBANK`, `JPM`) from `SEED_QUOTES`.
2. Every `TICK_INTERVAL_SECONDS = 2.5` seconds, `_simulation_loop` updates prices/volumes, pipelines `quote:<TICKER>` (`EX=10s`) and `top_movers` (`EX=15s`) into Redis, and publishes one `price.updated` event per ticker to RabbitMQ (`stockpulse.events`).
3. When the frontend calls `GET /api/v1/watchlist`:
   - `apps/bff-server/cache/redis_client.py` (`get_watchlist_quotes`) issues a single Redis `MGET` for all 10 `quote:*` keys plus `top_movers`.
   - If all keys exist: returns `cache_status="HIT"` and increments `bff_redis_cache_hits_total`.
   - If any key expired or is missing: falls back to `SEED_QUOTES` for missing tickers, recomputes `top_movers` (top 2 gainers + top 2 losers), repopulates Redis via pipeline, returns `cache_status="MISS"`, and increments `bff_redis_cache_misses_total`.
   - `X-Cache` and `X-Cache-Latency-Ms` HTTP headers are exposed via CORS and shown in the UI shell header.

#### B. Real-Time Alert Rules (PostgreSQL CDC → RabbitMQ → WebSocket)
1. **Rule creation:** Client submits `POST /api/v1/alerts` (`ticker`, `condition_type`, `target_value`). `apps/bff-server/db/postgres.py` inserts into `alert_rules`.
2. **CDC notification:** PostgreSQL trigger `alert_rules_cdc_trigger` (`AFTER INSERT OR UPDATE`) executes `notify_alert_rule_change()`, running `PERFORM pg_notify('alert_rules_changed', row_to_json(NEW)::text)`.
3. **In-memory rule sync:** `services/alert-cdc-worker/main.py` holds an `asyncpg` listener connection on channel `alert_rules_changed`. On startup it calls `load_active_rules(pg_pool)`, then keeps `AlertRuleEngine.rules_by_id` synchronized in real time via `apply_cdc_payload`.
4. **Tick & news evaluation:** `alert-cdc-worker` consumes both `price.updated` and `news.published` concurrently:
   - `PRICE_ABOVE`: `price >= target_value`
   - `PRICE_BELOW`: `price <= target_value`
   - `VOLUME_SPIKE`: `volume >= target_value`
   - `NEWS_DIP_RISK`: `dip_risk_score >= target_value` (`0.0`–`1.0` predictive risk scored by Groq `openai/gpt-oss-120b` or deterministic fallback in `services/news_analyzer.py` when breaking news arrives via the background news simulator in `market-simulator` every `NEWS_SIM_INTERVAL_SECONDS` (45s), `POST /api/v1/news`, or `POST /simulate/news`; high-risk bearish news also registers temporary downward tick drift in `MarketSimulator`)
5. **One-shot triggering & push:** When a rule matches, `mark_rule_triggered` atomically sets `is_active = FALSE, triggered_at = $2` in PostgreSQL (`WHERE id = $1 AND is_active = TRUE`) and removes it from `rules_by_id`. Only if the DB update succeeded does the worker publish an `alert.triggered` event to RabbitMQ.
6. **WebSocket broadcast:** `apps/bff-server/main.py` runs `_consume_alerts_loop` consuming queue `alert.triggered` and calling `AlertWebSocketManager.broadcast_alert`, which pushes `{"type": "alert.triggered", ...}` to all connected `/ws/alerts` clients and records `bff_alerts_triggered_total`, `bff_alert_ws_deliveries_total`, and `bff_alert_delivery_latency_seconds`.
7. **Frontend UI update:** `apps/shell-app/App.tsx` displays an in-app toast banner and increments `alertRefreshKey` so `WatchlistMfe` reloads the alerts list.

> **Demo trigger endpoints:** `market-simulator` exposes `POST /simulate/spike` and `POST /simulate/drop` (body: `{"ticker": "AAPL", "price_pct": 5.0, "target_price": null, "volume_multiplier": 1.0}`) to immediately force a price/volume move and trigger alerts.

#### C. Portfolio Concentration & Dividend Calendar
- `GET /api/v1/portfolio/summary` queries PostgreSQL `holdings` (aggregated by `sector` using `SUM(shares * avg_buy_price)`) and joins `dividends` with `holdings`.
- `apps/bff-server/routers/portfolio.py` flags `concentration_warning = True` when any sector's weight exceeds `CONCENTRATION_THRESHOLD_PCT = 40.0` (with seeded holdings, Technology is `55.01%`).

#### D. Quarterly Earnings & News
- `GET /api/v1/earnings/{ticker}` queries MongoDB `earnings_snapshots` and `market_news` (sorted descending by `published_at`, limit 10).
- `apps/bff-server/routers/earnings.py` computes `revenue_delta_pct`, `net_profit_delta_pct`, and `margin_delta_pct` dynamically from current vs. `prev_*` fields. Returns `404` if the ticker has no snapshot.

---

## 4. API & Messaging Reference

### BFF Server (`apps/bff-server`, port `8000`)

| Endpoint | Method | Backing Store | Description |
|---|---|---|---|
| `/health` | `GET` | All | Returns `status` (`"ok"` or `"degraded"`) and dependency states (`postgres`, `mongodb`, `redis`, `rabbitmq`) |
| `/metrics` | `GET` | Prometheus | FastAPI HTTP instrumentation + custom Redis & WebSocket alert metrics |
| `/api/v1/watchlist` | `GET` | Redis | Watchlist quotes, top movers, `X-Cache` (`HIT`/`MISS`), `X-Cache-Latency-Ms` |
| `/api/v1/alerts` | `GET` | PostgreSQL | List all alert rules ordered by `id DESC` |
| `/api/v1/alerts` | `POST` | PostgreSQL | Create active alert rule (`PRICE_ABOVE`, `PRICE_BELOW`, `VOLUME_SPIKE`, `NEWS_DIP_RISK`) |
| `/api/v1/news` | `POST` | MongoDB + Redis + RMQ | Score breaking news with Groq `openai/gpt-oss-120b` (fallback if key unset), store in MongoDB, publish `news.published` |
| `/api/v1/portfolio/summary` | `GET` | PostgreSQL | Sector allocation weights, 40% concentration flag, and dividend payouts |
| `/api/v1/earnings/{ticker}` | `GET` | MongoDB | Quarterly earnings snapshot + up to 10 recent news items |
| `/ws/alerts` | `WS` | RabbitMQ → WS | Sends `connection_ack` on connect, then pushes `alert.triggered` JSON frames |

### Market Simulator (`services/market-simulator`, port `8001`)

| Endpoint | Method | Description |
|---|---|---|
| `/health` | `GET` | Returns simulator status, `tick_interval_seconds`, `news_sim_enabled`, `news_sim_interval_seconds`, `redis_connected`, `rabbitmq_connected` |
| `/metrics` | `GET` | Prometheus metrics (`simulator_tick_publish_duration_seconds`, `simulator_ticks_published_total`, HTTP instrumentation) |
| `/quotes` | `GET` | Inspect current in-memory simulated quotes |
| `/simulate/spike` | `POST` | Force upward price move and optional `volume_multiplier`, sync Redis + publish `price.updated` |
| `/simulate/drop` | `POST` | Force downward price move and optional `volume_multiplier`, sync Redis + publish `price.updated` |
| `/simulate/news` | `POST` | Score simulated breaking headline via Groq/fallback and publish `news.published` |

### RabbitMQ Topology (`services/common_events.py`)
- **Exchange:** `stockpulse.events` (`ExchangeType.TOPIC`, `durable=True`)
- **Queues & routing keys:**
  - `price.updated` (routing key `price.updated`, durable) — published by `market-simulator`, consumed by `alert-cdc-worker`
  - `news.published` (routing key `news.published`, durable) — published by `bff-server` / `market-simulator`, consumed by `alert-cdc-worker`
  - `alert.triggered` (routing key `alert.triggered`, durable) — published by `alert-cdc-worker`, consumed by `bff-server`

---

## 5. Frontend Structure (`apps/shell-app` & `packages/mfe-*`)

- `package.json` configures npm workspaces across `apps/shell-app` and `packages/*`.
- `apps/shell-app/metro.config.js` sets `watchFolders` to the monorepo root so Metro resolves `@stock-pulse/mfe-watchlist`, `@stock-pulse/mfe-portfolio`, and `@stock-pulse/mfe-earnings` directly from `packages/*/src/index.tsx`.
- `apps/shell-app/App.tsx`:
  - Reads `EXPO_PUBLIC_BFF_URL` (default `http://localhost:8000`) and `EXPO_PUBLIC_WS_URL` (default `ws://localhost:8000`).
  - Manages 3 tabs (`watchlist`, `portfolio`, `earnings`), maintains the `/ws/alerts` WebSocket connection (auto-reconnects every `3000ms`), renders the live status pill + Redis cache badge, and shows alert toast banners (`AI DIP ALERT:` for `NEWS_DIP_RISK`, `PRICE ALERT:` otherwise).
  - Passes `bffUrl` to each MFE (`WatchlistMfe`, `PortfolioMfe`, `EarningsMfe`).
- `packages/mfe-watchlist/src/WatchlistMfe.tsx`:
  - Supports creating `PRICE_ABOVE`, `PRICE_BELOW`, `VOLUME_SPIKE`, and `NEWS_DIP_RISK` (`0.01–1.00`) rules, plus an inline **Breaking News AI Predictor** panel (`POST /api/v1/news`).
- `packages/mfe-earnings/src/EarningsMfe.tsx`:
  - Renders `dip_risk_score`, analyzer badge (`Groq gpt-oss-120b` vs `Risk Model`), and `analysis_reason` on analyzed `market_news` cards.

---

## 6. Running the App (Docker & Local Dev)

### Full Docker Stack (Recommended)

`docker-compose.yml` includes `infra/docker-compose.yml`, starting all 10 containers with healthchecks and startup ordering:

```bash
# Optional root .env for Groq AI news scoring and news simulation tuning:
# GROQ_API_KEY=gsk_...
# NEWS_SIM_ENABLED=true
# NEWS_SIM_INTERVAL_SECONDS=45

docker compose up -d --build
# or: npm run up
```

`bff-server` and `market-simulator` load the root `.env` via `env_file` (`required: false`) and environment interpolation in `infra/docker-compose.yml`. Recreate containers with `docker compose up -d` whenever `.env` changes.

To stop or inspect logs:
```bash
docker compose down          # or: npm run down
docker compose logs -f       # or: npm run logs
```

**Startup dependency chain:**
1. `postgres`, `mongodb`, `redis`, `rabbitmq` start and pass container healthchecks.
2. `bff-server` starts, creates PostgreSQL tables & CDC trigger (`ensure_postgres_schema`), creates MongoDB indexes (`ensure_mongo_indexes`), seeds initial data if empty (`AUTO_SEED_ON_STARTUP=true`), and passes `/health` (`status == "ok"`).
3. `alert-cdc-worker`, `market-simulator`, and `web-app` start after `bff-server` is healthy (ensuring `alert_rules` exists before `alert-cdc-worker` queries it).
4. `prometheus` scrapes `bff-server:8000/metrics` and `market-simulator:8001/metrics` every 15s; `grafana` auto-provisions the Prometheus datasource, the 4-panel **Stock Pulse — Observability** dashboard (`Market-Feed Latency`, `Alert Delivery Time`, `Redis Cache Hit Rate`, `API Requests & Errors`), and the `High Market-Feed Latency (> 500ms)` alert rule.

**Exposed Ports:**
- Web App (Nginx static Expo build): `http://localhost:3000`
- BFF API: `http://localhost:8000`
- Market Simulator API: `http://localhost:8001`
- PostgreSQL host binding: `localhost:5433` (configurable via `POSTGRES_HOST_PORT`, defaults to `5433` to avoid colliding with a host Postgres instance on `5432`; containers use `postgres:5432`)
- MongoDB: `localhost:27017`
- Redis: `localhost:6379`
- RabbitMQ AMQP / Management UI: `5672` / `http://localhost:15672` (`admin` / `password123`)
- Prometheus: `http://localhost:9090`
- Grafana: `http://localhost:3001` (`admin` / `password123`)

### Hybrid Host Development (Optional)

If you want hot-reload on the host while keeping only databases/brokers in Docker:
```bash
npm run infra:up
# Uses apps/bff-server/.env (localhost URLs) and apps/shell-app/.env.example
```
Run on the host:
1. BFF: `cd apps/bff-server && ../../.venv/bin/uvicorn main:app --reload --port 8000`
2. Market Simulator: `cd services/market-simulator && ../../.venv/bin/uvicorn main:app --reload --port 8001`
3. Alert CDC Worker: `.venv/bin/python services/alert-cdc-worker/main.py`
4. Web UI: `npm run web`

*(Note: In hybrid mode, `infra/prometheus.yml` points to `bff-server:8000` for Docker networking; change it to `host.docker.internal:8000` if scraping a host-run BFF.)*

---

## 7. Testing, Linting & CI Checks

Matches `.github/workflows/ci-security.yml`:

```bash
# JS / TS lint & typecheck
npm run lint
npx tsc --noEmit -p apps/shell-app/tsconfig.json

# Python lint & security scan
.venv/bin/ruff check apps/bff-server services/
.venv/bin/bandit -r apps/bff-server

# Python unit tests (21 tests across BFF API, WebSockets, simulator, news analyzer, and CDC engine)
.venv/bin/pytest apps/bff-server/tests services/tests
```

---

## 8. Key Gotchas for Agents Modifying This Codebase

1. **Cross-directory Python imports:** Both `services/market-simulator/main.py` and `services/alert-cdc-worker/main.py` insert `REPO_ROOT` and `apps/bff-server` into `sys.path` to share `config`, `db`, `cache`, and `logging_config`. If you add new shared Python modules or move files, update `PYTHONPATH` in `infra/Dockerfile.python` and `sys.path` setup accordingly.
2. **Schema creation lives in `bff-server`:** There is no separate migration tool (like Alembic); `ensure_postgres_schema` in `apps/bff-server/db/postgres.py` runs on `bff-server` startup. `alert-cdc-worker` assumes `alert_rules` already exists.
3. **Bandit security scan (`B104`):** CI runs `bandit -r apps/bff-server`. Avoid hardcoding `0.0.0.0` inside Python source files; bind `0.0.0.0` via CLI flags (`uvicorn main:app --host 0.0.0.0`) as done in `infra/Dockerfile.python`.
4. **Expo web env vars are baked at build time:** `EXPO_PUBLIC_BFF_URL` and `EXPO_PUBLIC_WS_URL` are inlined during `expo export --platform web` in `infra/Dockerfile.web`. Because the browser runs on the host, they must resolve from the user's browser (default `http://localhost:8000` / `ws://localhost:8000`), not internal Docker hostnames like `bff-server:8000`.
5. **Alert rules are one-shot:** Once an alert triggers in `alert-cdc-worker`, `mark_rule_triggered` sets `is_active = FALSE`. Re-testing requires creating a new rule via `POST /api/v1/alerts` (or the Watchlist UI modal).
6. **Database seeding is additive/idempotent on empty tables:** `seed_all` in `apps/bff-server/db/seed.py` checks row/document counts before inserting, so restarting containers preserves existing data unless Docker volumes are wiped (`docker compose down -v`).
7. **Groq API key & fallback scoring:** If `GROQ_API_KEY` is empty or Groq fails, `services/news_analyzer.py` transparently falls back to `fallback_score_headline` (`analyzer_source="fallback"`). After updating root `.env`, run `docker compose up -d` (not `docker compose restart`) so containers pick up the new environment variables.
