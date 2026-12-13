import sys
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Self
from unittest.mock import patch

from fastapi.testclient import TestClient

BFF_DIR = Path(__file__).resolve().parents[1]
if str(BFF_DIR) not in sys.path:
    sys.path.insert(0, str(BFF_DIR))

from dependencies import get_mongo, get_postgres, get_redis
from main import app


class _FakePipeline:
    def __init__(self, store: dict[str, str]) -> None:
        self._store = store
        self._ops: list[tuple[str, str]] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: object,
        exc: object,
        tb: object,
    ) -> None:
        return None

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self._ops.append((key, value))

    async def execute(self) -> list[bool]:
        for key, value in self._ops:
            self._store[key] = value
        return [True] * len(self._ops)


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def mget(self, keys: list[str]) -> list[str | None]:
        return [self.store.get(key) for key in keys]

    def pipeline(self, transaction: bool = False) -> _FakePipeline:
        return _FakePipeline(self.store)


class TestBffEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        self.fake_redis = _FakeRedis()
        self.fake_alerts: list[dict[str, Any]] = [
            {
                "id": 1,
                "ticker": "AAPL",
                "condition_type": "PRICE_ABOVE",
                "target_value": 232.0,
                "is_active": True,
                "triggered_at": None,
                "created_at": datetime.now(UTC),
            }
        ]
        app.dependency_overrides[get_redis] = lambda: self.fake_redis
        app.dependency_overrides[get_postgres] = lambda: object()
        app.dependency_overrides[get_mongo] = lambda: object()
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def test_health_endpoint(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["service"], "bff-server")
        self.assertIn(body["status"], ("ok", "degraded"))

    def test_watchlist_cache_miss_then_hit(self) -> None:
        first = self.client.get("/api/v1/watchlist")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["X-Cache"], "MISS")
        self.assertIn("X-Cache-Latency-Ms", first.headers)
        first_body = first.json()
        self.assertEqual(first_body["cache_status"], "MISS")
        self.assertEqual(len(first_body["quotes"]), 10)
        self.assertEqual(len(first_body["top_movers"]), 4)

        second = self.client.get("/api/v1/watchlist")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.headers["X-Cache"], "HIT")
        self.assertEqual(second.json()["cache_status"], "HIT")

    def test_alerts_get_and_post(self) -> None:
        async def _fake_list(_pool: Any) -> list[dict[str, Any]]:
            return self.fake_alerts

        async def _fake_create(
            _pool: Any,
            ticker: str,
            condition_type: str,
            target_value: float,
        ) -> dict[str, Any]:
            record = {
                "id": len(self.fake_alerts) + 1,
                "ticker": ticker,
                "condition_type": condition_type,
                "target_value": target_value,
                "is_active": True,
                "triggered_at": None,
                "created_at": datetime.now(UTC),
            }
            self.fake_alerts.insert(0, record)
            return record

        with (
            patch("routers.alerts.list_alert_rules", side_effect=_fake_list),
            patch("routers.alerts.create_alert_rule", side_effect=_fake_create),
        ):
            create_resp = self.client.post(
                "/api/v1/alerts",
                json={
                    "ticker": " nvda ",
                    "condition_type": "PRICE_ABOVE",
                    "target_value": 150.5,
                },
            )
            self.assertEqual(create_resp.status_code, 201)
            created = create_resp.json()
            self.assertEqual(created["ticker"], "NVDA")
            self.assertEqual(created["target_value"], 150.5)

            list_resp = self.client.get("/api/v1/alerts")
            self.assertEqual(list_resp.status_code, 200)
            self.assertEqual(len(list_resp.json()), 2)

            bad_resp = self.client.post(
                "/api/v1/alerts",
                json={
                    "ticker": "AAPL",
                    "condition_type": "INVALID_RULE",
                    "target_value": 200.0,
                },
            )
            self.assertEqual(bad_resp.status_code, 422)

            news_rule_resp = self.client.post(
                "/api/v1/alerts",
                json={
                    "ticker": "AAPL",
                    "condition_type": "NEWS_DIP_RISK",
                    "target_value": 0.70,
                },
            )
            self.assertEqual(news_rule_resp.status_code, 201)
            self.assertEqual(news_rule_resp.json()["condition_type"], "NEWS_DIP_RISK")

            bad_news_rule = self.client.post(
                "/api/v1/alerts",
                json={
                    "ticker": "AAPL",
                    "condition_type": "NEWS_DIP_RISK",
                    "target_value": 2.5,
                },
            )
            self.assertEqual(bad_news_rule.status_code, 422)

    def test_portfolio_summary_concentration_and_dividends(self) -> None:
        sector_rows = [
            {"sector": "Technology", "market_value": 6000.0},
            {"sector": "Banking", "market_value": 2500.0},
            {"sector": "Energy", "market_value": 1500.0},
        ]
        dividend_rows = [
            {
                "ticker": "AAPL",
                "ex_date": date(2026, 12, 22),
                "pay_date": date(2027, 1, 5),
                "shares": 10.0,
                "amount_per_share": 0.25,
            }
        ]

        async def _fake_summary(_pool: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            return sector_rows, dividend_rows

        with patch("routers.portfolio.get_portfolio_summary_data", side_effect=_fake_summary):
            resp = self.client.get("/api/v1/portfolio/summary")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["total_portfolio_value"], 10000.0)
        self.assertTrue(body["concentration_warning"])
        self.assertIn("Technology", body["concentration_message"])
        self.assertEqual(body["dividend_calendar"][0]["expected_total_payout"], 2.5)
        self.assertEqual(body["total_expected_dividends"], 2.5)

    def test_earnings_found_and_not_found(self) -> None:
        fake_snapshot = {
            "ticker": "AAPL",
            "quarter": "Q3 2026",
            "revenue": 100.0,
            "prev_revenue": 80.0,
            "net_profit": 25.0,
            "prev_net_profit": 20.0,
            "margin_pct": 25.0,
            "prev_margin_pct": 24.0,
            "highlights": ["Strong services growth"],
        }
        fake_news = [
            {
                "ticker": "AAPL",
                "headline": "Apple reports record quarter",
                "sentiment": "positive",
                "published_at": "2026-12-12T10:00:00+00:00",
            }
        ]

        async def _fake_earnings(_db: Any, ticker: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
            if ticker.upper() == "AAPL":
                return fake_snapshot, fake_news
            return None, []

        with patch("routers.earnings.get_earnings_and_news", side_effect=_fake_earnings):
            ok_resp = self.client.get("/api/v1/earnings/aapl")
            self.assertEqual(ok_resp.status_code, 200)
            ok_body = ok_resp.json()
            self.assertEqual(ok_body["snapshot"]["revenue_delta_pct"], 25.0)
            self.assertEqual(ok_body["snapshot"]["margin_delta_pct"], 1.0)
            self.assertEqual(len(ok_body["news"]), 1)

            miss_resp = self.client.get("/api/v1/earnings/UNKNOWN")
            self.assertEqual(miss_resp.status_code, 404)

    def test_prometheus_metrics_exposed(self) -> None:
        self.client.get("/api/v1/watchlist")
        resp = self.client.get("/metrics")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("bff_redis_cache_hits_total", resp.text)
        self.assertIn("bff_redis_cache_misses_total", resp.text)

    def test_ingest_breaking_news_scores_persists_and_publishes(self) -> None:
        inserted_docs: list[dict[str, Any]] = []
        published_events: list[tuple[str, dict[str, Any]]] = []

        class _FakePublisher:
            async def publish(self, routing_key: str, payload: dict[str, Any]) -> None:
                published_events.append((routing_key, payload))

        async def _fake_earnings(_db: Any, _ticker: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
            return {"quarter": "Q3 2026", "margin_pct": 24.0, "prev_margin_pct": 26.0}, []

        async def _fake_insert(_db: Any, item: dict[str, Any]) -> None:
            inserted_docs.append(item)

        app.state.event_publisher = _FakePublisher()
        try:
            with (
                patch("routers.news.get_earnings_and_news", side_effect=_fake_earnings),
                patch("routers.news.insert_market_news", side_effect=_fake_insert),
            ):
                resp = self.client.post(
                    "/api/v1/news",
                    json={
                        "ticker": "aapl",
                        "headline": "Apple faces SEC probe and cuts guidance on margin pressure",
                    },
                )
        finally:
            app.state.event_publisher = None

        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertEqual(body["news"]["ticker"], "AAPL")
        self.assertEqual(body["news"]["sentiment"], "negative")
        self.assertGreaterEqual(body["dip_risk_score"], 0.7)
        self.assertTrue(body["published_to_bus"])
        self.assertEqual(len(inserted_docs), 1)
        self.assertEqual(len(published_events), 1)
        self.assertEqual(published_events[0][0], "news.published")
