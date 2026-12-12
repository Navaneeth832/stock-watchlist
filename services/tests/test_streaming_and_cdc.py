import asyncio
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any, Self
from unittest.mock import patch

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.common_events import decode_event, encode_event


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
