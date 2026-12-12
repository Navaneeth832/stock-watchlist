import sys
import unittest
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

BFF_DIR = Path(__file__).resolve().parents[1]
if str(BFF_DIR) not in sys.path:
    sys.path.insert(0, str(BFF_DIR))

from main import app


class TestWebSocketAlerts(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_websocket_connect_ack_and_broadcast(self) -> None:
        with self.client.websocket_connect("/ws/alerts") as websocket:
            ack = websocket.receive_json()
            self.assertEqual(ack["type"], "connection_ack")
            self.assertEqual(ack["status"], "connected")

            alert_event = {
                "alert_id": 42,
                "ticker": "AAPL",
                "condition_type": "PRICE_ABOVE",
                "target_value": 232.0,
                "actual_value": 236.5,
                "message": "AAPL crossed above $232.00 (current: $236.50)",
                "triggered_at": datetime.now(UTC).isoformat(),
            }

            websocket.portal.call(app.state.alert_manager.broadcast_alert, alert_event)
            received = websocket.receive_json()
            self.assertEqual(received["type"], "alert.triggered")
            self.assertEqual(received["alert_id"], 42)
            self.assertEqual(received["ticker"], "AAPL")
            self.assertEqual(received["actual_value"], 236.5)

        metrics_resp = self.client.get("/metrics")
        self.assertEqual(metrics_resp.status_code, 200)
        self.assertIn("bff_alerts_triggered_total", metrics_resp.text)
        self.assertIn("bff_alert_ws_deliveries_total", metrics_resp.text)
        self.assertIn("bff_alert_delivery_latency_seconds", metrics_resp.text)
        self.assertIn("bff_ws_active_connections", metrics_resp.text)
