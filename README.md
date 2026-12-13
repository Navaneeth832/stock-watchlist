# Stock Pulse

Full-stack **Stock Watchlist, Dividend Calendar & Predictive Alert Platform** built as a monorepo with an Expo / React Native Web micro-frontend (MFE) shell, a FastAPI Backend-for-Frontend (BFF), event-driven PostgreSQL CDC + RabbitMQ alerting, Groq AI news dip-risk prediction, Redis caching, and full Prometheus + Grafana observability.

> For a deep dive into internal data flows, schemas, and agent development notes, see [`agent_helper.md`](./agent_helper.md).

---

## Features

- **Live Watchlist & Redis Cache-Aside (`mfe-watchlist`):** Tracks 10 US & NSE tickers (`AAPL`, `NVDA`, `MSFT`, `GOOGL`, `AMZN`, `RELIANCE`, `TCS`, `INFY`, `HDFCBANK`, `JPM`) with 2.5s simulated market ticks, top gainers/losers, and visible Redis `HIT`/`MISS` latency headers (`X-Cache`, `X-Cache-Latency-Ms`).
- **Real-Time & Predictive Alerts (`alert-cdc-worker` + `/ws/alerts`):**
  - Reactive rules: `PRICE_ABOVE`, `PRICE_BELOW`, `VOLUME_SPIKE`.
  - Predictive AI rules: `NEWS_DIP_RISK` (`0.01–1.00`), scored on breaking news by **Groq (`openai/gpt-oss-120b`)** (with deterministic fallback) and evaluated via PostgreSQL `LISTEN/NOTIFY` CDC + RabbitMQ + WebSocket toast notifications.
  - Background news simulator (`market-simulator`) generates dataset-relevant breaking news every 45s (`NEWS_SIM_INTERVAL_SECONDS`) alongside an inline **Breaking News AI Predictor** panel in the UI.
- **Portfolio Concentration & Dividend Calendar (`mfe-portfolio`):** Aggregates PostgreSQL holdings by sector, flags sector concentration above `40%`, and calculates expected dividend payouts.
- **Quarterly Earnings & News (`mfe-earnings`):** Serves MongoDB quarterly snapshots (revenue, net profit, operating margin deltas) and sentiment-tagged news with AI dip-risk scores and reasoning.
- **Observability (Prometheus + Grafana):** Auto-provisioned 4-panel **Stock Pulse — Observability** dashboard (*Market-Feed Latency*, *Alert Delivery Time*, *Redis Cache Hit Rate*, *API Requests & Errors*) and automated **High Market-Feed Latency (> 500ms)** alert rule.

---

## Monorepo Layout

```text
├── docker-compose.yml              # Root Compose entrypoint (includes infra/docker-compose.yml)
├── package.json                    # npm workspaces & Docker/web/lint scripts
├── agent_helper.md                 # Detailed architecture & codebase guide
├── apps/
│   ├── shell-app/                  # Expo / React Native Web host shell (:3000 in Docker)
│   └── bff-server/                 # FastAPI BFF REST + WebSocket + /metrics (:8000)
├── packages/
│   ├── mfe-watchlist/              # Watchlist, alert rules modal & Breaking News AI Predictor
│   ├── mfe-portfolio/              # Sector allocation chart & dividend calendar
│   └── mfe-earnings/               # Quarterly earnings deltas & market news feed
├── services/
│   ├── common_events.py            # Shared RabbitMQ exchange/queue topology & publisher/consumer
│   ├── news_analyzer.py            # Groq openai/gpt-oss-120b dip-risk scorer + fallback
│   ├── market-simulator/           # 2.5s tick loop + 45s news sim + /simulate/* & /metrics (:8001)
│   └── alert-cdc-worker/           # Postgres LISTEN/NOTIFY + RabbitMQ price & news evaluator
├── infra/
│   ├── docker-compose.yml          # Full 10-container stack (apps + DBs + monitoring)
│   ├── Dockerfile.python           # Multi-target Python 3.11 image
│   ├── Dockerfile.web              # Node 20 Expo web build -> nginx:1.27-alpine
│   ├── prometheus.yml              # Scrapes bff-server:8000 & market-simulator:8001
│   └── grafana/                    # Provisioned Prometheus datasource, dashboard & alert rule
└── .github/workflows/ci-security.yml
```

---

## Quick Start (Full Docker Stack)

### 1. Optional environment configuration

Create a `.env` file at the repository root to enable Groq AI news scoring (otherwise a deterministic fallback risk scorer is used):

```env
GROQ_API_KEY=gsk_your_api_key_here
NEWS_SIM_ENABLED=true
NEWS_SIM_INTERVAL_SECONDS=45
# Optional if host port 5432 is free and you want Postgres exposed on 5432 instead of 5433:
# POSTGRES_HOST_PORT=5432
```

### 2. Build and start all 10 containers

```bash
docker compose up -d --build
# or: npm run up
```

Useful lifecycle commands:
```bash
docker compose ps             # Check container health
docker compose logs -f        # Tail logs (or: npm run logs)
docker compose down           # Stop stack (or: npm run down)
```

> **Note:** After updating `.env`, run `docker compose up -d` (not `docker compose restart`) so containers recreate with the updated environment variables.

### 3. Service URLs

| Service | URL | Credentials / Notes |
|---|---|---|
| **Web App (Shell + MFEs)** | http://localhost:3000 | Static Expo Web bundle via Nginx |
| **BFF API & Swagger Docs** | http://localhost:8000/docs | `/health`, `/metrics`, `/ws/alerts` |
| **Market Simulator API** | http://localhost:8001/docs | `/health`, `/quotes`, `/metrics`, `/simulate/*` |
| **Grafana** | http://localhost:3001 | `admin` / `password123` (auto-loads *Stock Pulse — Observability*) |
| **Prometheus** | http://localhost:9090 | Targets: `bff-server`, `market-simulator`, `prometheus` |
| **RabbitMQ Management** | http://localhost:15672 | `admin` / `password123` |
| **PostgreSQL / MongoDB / Redis** | `5433` / `27017` / `6379` | Postgres defaults to host port `5433` to avoid host conflicts |

---

## Demo & API Examples

Create a predictive dip-risk alert (`NEWS_DIP_RISK`) and trigger it with breaking news:

```bash
# 1. Create a predictive dip-risk alert rule (triggers at >= 70% dip risk)
curl -X POST http://localhost:8000/api/v1/alerts \
  -H "Content-Type: application/json" \
  -d '{"ticker":"NVDA","condition_type":"NEWS_DIP_RISK","target_value":0.70}'

# 2. Submit breaking news (scored by Groq openai/gpt-oss-120b, saved to MongoDB, published to RabbitMQ)
curl -X POST http://localhost:8000/api/v1/news \
  -H "Content-Type: application/json" \
  -d '{"ticker":"NVDA","headline":"NVIDIA faces expanded export ban and warns on Q4 margin pressure"}'
```

Force an immediate price spike, drop, or simulated news event on `market-simulator`:

```bash
curl -X POST http://localhost:8001/simulate/spike -H "Content-Type: application/json" -d '{"ticker":"AAPL","target_price":250.0}'
curl -X POST http://localhost:8001/simulate/drop  -H "Content-Type: application/json" -d '{"ticker":"NVDA","target_price":110.0}'
curl -X POST http://localhost:8001/simulate/news  -H "Content-Type: application/json" -d '{"ticker":"AAPL"}'
```

---

## Hybrid Host Development (Optional)

To run only databases/brokers/monitoring in Docker and run app processes with hot-reload on the host:

```bash
npm run infra:up
```

Then in separate terminals (with `apps/bff-server/.env` pointing to `localhost`):
1. BFF: `cd apps/bff-server && ../../.venv/bin/uvicorn main:app --reload --port 8000`
2. Market Simulator: `cd services/market-simulator && ../../.venv/bin/uvicorn main:app --reload --port 8001`
3. Alert CDC Worker: `.venv/bin/python services/alert-cdc-worker/main.py`
4. Expo Web: `npm run web`

*(If scraping a host-run BFF from Docker Prometheus, update `infra/prometheus.yml` target from `bff-server:8000` to `host.docker.internal:8000`.)*

---

## Testing, Linting & Security Checks

```bash
# Frontend lint & TypeScript check
npm run lint
npx tsc --noEmit -p apps/shell-app/tsconfig.json

# Python lint & Bandit security scan
.venv/bin/ruff check apps/bff-server services/
.venv/bin/bandit -r apps/bff-server

# Unit tests (21 tests across BFF API, WebSockets, simulator, news analyzer & CDC engine)
.venv/bin/pytest apps/bff-server/tests services/tests
```
