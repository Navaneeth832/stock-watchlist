import asyncio
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any, Self
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.common_events import decode_event, encode_event
from services.news_analyzer import analyze_news_dip_risk, fallback_score_headline


def _load_module(module_name: str, file_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module {module_name} from {file_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sim_module = _load_module("market_simulator_main", REPO_ROOT / "services" / "market-simulator" / "main.py")
worker_module = _load_module("alert_cdc_worker_main", REPO_ROOT / "services" / "alert-cdc-worker" / "main.py")


class _FakePipeline:
    def __init__(self, store: dict[str, str]) -> None:
        self._store = store
        self._ops: list[tuple[str, str]] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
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

    def pipeline(self, transaction: bool = False) -> _FakePipeline:
        return _FakePipeline(self.store)


class _FakePublisher:
    def __init__(self) -> None:
        self.is_connected = True
        self.published: list[tuple[str, dict[str, Any]]] = []

    async def publish(self, routing_key: str, payload: dict[str, Any]) -> None:
        self.published.append((routing_key, payload))


class TestCommonEvents(unittest.TestCase):
    def test_encode_decode_roundtrip(self) -> None:
        payload = {"ticker": "AAPL", "price": 230.5, "volume": 1000}
        raw = encode_event(payload)
        self.assertEqual(decode_event(raw), payload)

    def test_decode_rejects_non_object(self) -> None:
        with self.assertRaises(TypeError):
            decode_event(b"[1, 2, 3]")


class TestMarketSimulator(unittest.TestCase):
    def test_tick_all_and_sync_to_redis_and_rabbitmq(self) -> None:
        fake_redis = _FakeRedis()
        fake_publisher = _FakePublisher()
        simulator = sim_module.MarketSimulator(redis_client=fake_redis, publisher=fake_publisher)

        events = simulator.tick_all()
        self.assertEqual(len(events), 10)
        for event in events:
            self.assertIn("ticker", event)
            self.assertIn("price", event)
            self.assertIn("volume", event)
            self.assertIn("prev_volume", event)
            self.assertIn("change_pct", event)
            self.assertIn("timestamp", event)

        asyncio.run(simulator.sync_and_publish(events))
        self.assertIn("quote:AAPL", fake_redis.store)
        self.assertIn("top_movers", fake_redis.store)
        self.assertEqual(len(fake_publisher.published), 10)
        self.assertEqual(fake_publisher.published[0][0], "price.updated")

    def test_force_spike_and_drop_endpoints(self) -> None:
        fake_redis = _FakeRedis()
        fake_publisher = _FakePublisher()
        sim_module.app.state.simulator = sim_module.MarketSimulator(
            redis_client=fake_redis,
            publisher=fake_publisher,
        )
        client = TestClient(sim_module.app)

        spike_resp = client.post(
            "/simulate/spike",
            json={"ticker": "AAPL", "target_price": 250.0, "volume_multiplier": 3.0},
        )
        self.assertEqual(spike_resp.status_code, 200)
        spike_event = spike_resp.json()["event"]
        self.assertEqual(spike_event["ticker"], "AAPL")
        self.assertEqual(spike_event["price"], 250.0)
        self.assertGreater(spike_event["volume"], spike_event["prev_volume"])

        drop_resp = client.post(
            "/simulate/drop",
            json={"ticker": "NVDA", "target_price": 110.0, "volume_multiplier": 1.5},
        )
        self.assertEqual(drop_resp.status_code, 200)
        drop_event = drop_resp.json()["event"]
        self.assertEqual(drop_event["ticker"], "NVDA")
        self.assertEqual(drop_event["price"], 110.0)

        news_resp = client.post(
            "/simulate/news",
            json={
                "ticker": "AAPL",
                "headline": "Apple warns on supply chain delay and cuts guidance",
            },
        )
        self.assertEqual(news_resp.status_code, 200)
        news_body = news_resp.json()
        self.assertEqual(news_body["event"]["ticker"], "AAPL")
        self.assertGreaterEqual(news_body["analysis"]["dip_risk_score"], 0.6)
        self.assertTrue(
            any(key == "news.published" for key, _ in fake_publisher.published)
        )

    def test_pick_simulated_news_and_post_news_drift_bias(self) -> None:
        simulator = sim_module.MarketSimulator(redis_client=_FakeRedis(), publisher=_FakePublisher())
        ticker, headline = simulator.pick_simulated_news()
        self.assertIn(ticker, simulator.quotes)
        self.assertGreater(len(headline), 10)

        # Register high-conviction bearish bias and verify tick_all applies downward drift
        start_price = simulator.quotes["AAPL"]["price"]
        simulator.register_news_bias("AAPL", dip_risk_score=0.85, predicted_direction="down")
        for _ in range(3):
            simulator.tick_all()
        end_price = simulator.quotes["AAPL"]["price"]
        self.assertLess(end_price, start_price)

    def test_background_news_helper_posts_to_bff_with_direct_fallback(self) -> None:
        fake_publisher = _FakePublisher()
        simulator = sim_module.MarketSimulator(redis_client=_FakeRedis(), publisher=fake_publisher)

        class _OkResp:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, Any]:
                return {
                    "status": "analyzed",
                    "dip_risk_score": 0.80,
                    "predicted_direction": "down",
                    "analyzer_source": "groq",
                }

        class _OkClient:
            async def __aenter__(self) -> Self:
                return self

            async def __aexit__(self, *_args: object) -> None:
                return None

            async def post(self, _url: str, **_kwargs: Any) -> _OkResp:
                return _OkResp()

        with patch.object(sim_module.httpx, "AsyncClient", return_value=_OkClient()):
            res = asyncio.run(
                sim_module._publish_simulated_news_once(
                    simulator,
                    bff_internal_url="http://bff-server:8000",
                    groq_api_key="test-key",
                )
            )
        self.assertEqual(res["analyzer_source"], "groq")

        # When BFF HTTP fails, simulator falls back to direct RabbitMQ news.published
        class _FailClient(_OkClient):
            async def post(self, _url: str, **_kwargs: Any) -> _OkResp:
                raise httpx.ConnectError("bff unreachable")

        with patch.object(sim_module.httpx, "AsyncClient", return_value=_FailClient()):
            fb_res = asyncio.run(
                sim_module._publish_simulated_news_once(
                    simulator,
                    bff_internal_url="http://bff-server:8000",
                    groq_api_key="",
                )
            )
        self.assertEqual(fb_res["status"], "published")
        self.assertTrue(any(key == "news.published" for key, _ in fake_publisher.published))

    def test_simulator_exposes_prometheus_metrics(self) -> None:
        simulator = sim_module.MarketSimulator(redis_client=_FakeRedis(), publisher=_FakePublisher())
        sim_module.app.state.simulator = simulator
        asyncio.run(simulator.sync_and_publish(simulator.tick_all()))
        client = TestClient(sim_module.app)

        metrics_resp = client.get("/metrics")
        self.assertEqual(metrics_resp.status_code, 200)
        self.assertIn("simulator_tick_publish_duration_seconds", metrics_resp.text)
        self.assertIn("simulator_ticks_published_total", metrics_resp.text)


class TestAlertRuleEngineAndCdcWorker(unittest.TestCase):
    def test_rule_evaluation_for_all_conditions(self) -> None:
        engine = worker_module.AlertRuleEngine()
        engine.load_rules(
            [
                {"id": 1, "ticker": "AAPL", "condition_type": "PRICE_ABOVE", "target_value": 232.0, "is_active": True},
                {"id": 2, "ticker": "NVDA", "condition_type": "PRICE_BELOW", "target_value": 132.0, "is_active": True},
                {"id": 3, "ticker": "RELIANCE", "condition_type": "VOLUME_SPIKE", "target_value": 25_000_000, "is_active": True},
            ]
        )

        self.assertEqual(
            engine.evaluate_tick({"ticker": "AAPL", "price": 230.0, "volume": 10_000_000}),
            [],
        )

        aapl_alerts = engine.evaluate_tick({"ticker": "AAPL", "price": 235.0, "volume": 10_000_000})
        self.assertEqual(len(aapl_alerts), 1)
        self.assertEqual(aapl_alerts[0]["alert_id"], 1)
        self.assertEqual(aapl_alerts[0]["actual_value"], 235.0)

        nvda_alerts = engine.evaluate_tick({"ticker": "NVDA", "price": 130.0, "volume": 10_000_000})
        self.assertEqual(len(nvda_alerts), 1)
        self.assertEqual(nvda_alerts[0]["condition_type"], "PRICE_BELOW")

        rel_alerts = engine.evaluate_tick({"ticker": "RELIANCE", "price": 35.5, "volume": 30_000_000})
        self.assertEqual(len(rel_alerts), 1)
        self.assertEqual(rel_alerts[0]["condition_type"], "VOLUME_SPIKE")
        self.assertEqual(rel_alerts[0]["actual_value"], 30_000_000.0)

    def test_cdc_reload_adds_updates_and_deactivates_rules(self) -> None:
        engine = worker_module.AlertRuleEngine()
        engine.apply_cdc_payload(
            json.dumps(
                {
                    "id": 10,
                    "ticker": "msft",
                    "condition_type": "PRICE_ABOVE",
                    "target_value": 430.0,
                    "is_active": True,
                }
            )
        )
        self.assertIn(10, engine.rules_by_id)
        self.assertEqual(engine.rules_by_id[10]["ticker"], "MSFT")

        engine.apply_cdc_payload(
            json.dumps(
                {
                    "id": 10,
                    "ticker": "MSFT",
                    "condition_type": "PRICE_ABOVE",
                    "target_value": 430.0,
                    "is_active": False,
                }
            )
        )
        self.assertNotIn(10, engine.rules_by_id)

    def test_worker_marks_rule_triggered_and_publishes_event(self) -> None:
        fake_publisher = _FakePublisher()
        worker = worker_module.AlertCdcWorker(pg_pool=object(), publisher=fake_publisher)
        worker.engine.load_rules(
            [{"id": 7, "ticker": "AAPL", "condition_type": "PRICE_ABOVE", "target_value": 232.0, "is_active": True}]
        )

        async def _fake_mark(_pool: Any, alert_id: int, _triggered_at: Any) -> bool:
            return alert_id == 7

        with patch.object(worker_module, "mark_rule_triggered", side_effect=_fake_mark):
            asyncio.run(
                worker.handle_price_tick(
                    {"ticker": "AAPL", "price": 236.0, "volume": 50_000_000}
                )
            )

        self.assertNotIn(7, worker.engine.rules_by_id)
        self.assertEqual(len(fake_publisher.published), 1)
        routing_key, event = fake_publisher.published[0]
        self.assertEqual(routing_key, "alert.triggered")
        self.assertEqual(event["alert_id"], 7)
        self.assertEqual(event["ticker"], "AAPL")
        self.assertEqual(event["actual_value"], 236.0)

    def test_news_dip_risk_evaluation_and_worker_publish(self) -> None:
        fake_publisher = _FakePublisher()
        worker = worker_module.AlertCdcWorker(pg_pool=object(), publisher=fake_publisher)
        worker.engine.load_rules(
            [{"id": 9, "ticker": "NVDA", "condition_type": "NEWS_DIP_RISK", "target_value": 0.7, "is_active": True}]
        )

        # Below threshold should not trigger
        low_events = worker.engine.evaluate_news(
            {"ticker": "NVDA", "dip_risk_score": 0.35, "headline": "Steady demand"}
        )
        self.assertEqual(low_events, [])

        async def _fake_mark(_pool: Any, alert_id: int, _triggered_at: Any) -> bool:
            return alert_id == 9

        with patch.object(worker_module, "mark_rule_triggered", side_effect=_fake_mark):
            asyncio.run(
                worker.handle_news_event(
                    {
                        "ticker": "NVDA",
                        "dip_risk_score": 0.86,
                        "sentiment": "negative",
                        "headline": "Export ban expands to key accelerators",
                        "reason": "Expected revenue hit from new export restrictions",
                        "analyzer_source": "groq",
                    }
                )
            )

        self.assertNotIn(9, worker.engine.rules_by_id)
        self.assertEqual(len(fake_publisher.published), 1)
        routing_key, event = fake_publisher.published[0]
        self.assertEqual(routing_key, "alert.triggered")
        self.assertEqual(event["alert_id"], 9)
        self.assertEqual(event["condition_type"], "NEWS_DIP_RISK")
        self.assertEqual(event["actual_value"], 0.86)
        self.assertIn("export restrictions", event["message"])


class TestNewsAnalyzer(unittest.TestCase):
    def test_fallback_scorer_detects_dip_catalysts(self) -> None:
        high_risk = fallback_score_headline(
            "AAPL",
            "Apple faces SEC probe and cuts guidance",
            earnings_context={"margin_pct": 24.0, "prev_margin_pct": 26.0},
        )
        self.assertEqual(high_risk.sentiment, "negative")
        self.assertEqual(high_risk.predicted_direction, "down")
        self.assertGreaterEqual(high_risk.dip_risk_score, 0.7)

        low_risk = fallback_score_headline("MSFT", "Microsoft beats estimates on record cloud surge")
        self.assertEqual(low_risk.sentiment, "positive")
        self.assertLess(low_risk.dip_risk_score, 0.3)

    def test_groq_analyzer_parses_structured_output_and_falls_back_on_error(self) -> None:
        class _FakeResponse:
            def __init__(self, payload: dict[str, Any]) -> None:
                self._payload = payload

            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, Any]:
                return self._payload

        class _FakeClient:
            def __init__(self, response_payload: dict[str, Any]) -> None:
                self._payload = response_payload

            async def __aenter__(self) -> Self:
                return self

            async def __aexit__(self, *_args: object) -> None:
                return None

            async def post(self, _url: str, **_kwargs: Any) -> _FakeResponse:
                return _FakeResponse(self._payload)

        groq_payload = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "sentiment": "negative",
                                "dip_risk_score": 0.84,
                                "predicted_direction": "down",
                                "reason": "Guidance cut signals margin compression next quarter.",
                            }
                        )
                    }
                }
            ]
        }

        with patch("services.news_analyzer.httpx.AsyncClient", return_value=_FakeClient(groq_payload)):
            analysis, source = asyncio.run(
                analyze_news_dip_risk(
                    ticker="AAPL",
                    headline="Apple cuts Q4 outlook",
                    groq_api_key="test-key",
                )
            )
        self.assertEqual(source, "groq")
        self.assertEqual(analysis.dip_risk_score, 0.84)
        self.assertEqual(analysis.predicted_direction, "down")

        # Falls back cleanly when Groq HTTP request fails
        class _HttpFailClient(_FakeClient):
            async def post(self, _url: str, **_kwargs: Any) -> _FakeResponse:
                raise httpx.ConnectError("timeout")

        with patch("services.news_analyzer.httpx.AsyncClient", return_value=_HttpFailClient({})):
            fb_analysis, fb_source = asyncio.run(
                analyze_news_dip_risk("AAPL", "Apple cuts guidance", groq_api_key="k")
            )
        self.assertEqual(fb_source, "fallback")
        self.assertGreaterEqual(fb_analysis.dip_risk_score, 0.5)
