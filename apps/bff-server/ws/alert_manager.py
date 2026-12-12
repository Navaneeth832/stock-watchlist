import logging
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from prometheus_client import Counter, Gauge, Histogram

logger = logging.getLogger("stockpulse.bff.ws")

ALERTS_TRIGGERED_TOTAL = Counter(
    "bff_alerts_triggered_total",
    "Total alert.triggered events received by the BFF",
    ["ticker", "condition_type"],
)
ALERT_WS_DELIVERIES_TOTAL = Counter(
    "bff_alert_ws_deliveries_total",
    "Total WebSocket alert delivery attempts",
    ["status"],
)
ALERT_DELIVERY_LATENCY_SECONDS = Histogram(
    "bff_alert_delivery_latency_seconds",
    "Latency from alert trigger timestamp to WebSocket broadcast in seconds",
)
WS_ACTIVE_CONNECTIONS = Gauge(
    "bff_ws_active_connections",
    "Number of active WebSocket clients connected to /ws/alerts",
)


def _compute_delivery_latency(triggered_at: Any, fallback_start: float) -> float:
    if isinstance(triggered_at, str) and triggered_at:
        try:
            triggered_dt = datetime.fromisoformat(triggered_at)
            if triggered_dt.tzinfo is None:
                triggered_dt = triggered_dt.replace(tzinfo=UTC)
            return max(0.0, (datetime.now(UTC) - triggered_dt).total_seconds())
        except ValueError:
            pass
    return max(0.0, time.perf_counter() - fallback_start)


class AlertWebSocketManager:
    """Manages active /ws/alerts WebSocket clients and alert broadcasts."""

    def __init__(self) -> None:
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        """Accept a WebSocket client and send an initial confirmation payload."""
        await websocket.accept()
        self.active_connections.append(websocket)
        WS_ACTIVE_CONNECTIONS.set(len(self.active_connections))
        await websocket.send_json(
            {
                "type": "connection_ack",
                "status": "connected",
                "message": "Connected to Stock Pulse live alerts stream",
                "timestamp": datetime.now(UTC).isoformat(),
            }
        )

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove a WebSocket client from the active connections list."""
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        WS_ACTIVE_CONNECTIONS.set(len(self.active_connections))

    async def broadcast_alert(self, alert_payload: dict[str, Any]) -> None:
        """Record Prometheus alert metrics and push alert JSON to all connected clients."""
        start = time.perf_counter()
        ticker = str(alert_payload.get("ticker", "UNKNOWN"))
        condition_type = str(alert_payload.get("condition_type", "UNKNOWN"))
        ALERTS_TRIGGERED_TOTAL.labels(ticker=ticker, condition_type=condition_type).inc()

        outbound = {"type": "alert.triggered", **alert_payload}
        stale_clients: list[WebSocket] = []

        for connection in list(self.active_connections):
            try:
                await connection.send_json(outbound)
                ALERT_WS_DELIVERIES_TOTAL.labels(status="delivered").inc()
            except (WebSocketDisconnect, RuntimeError, OSError) as exc:
                logger.warning("Failed sending alert over WebSocket: %s", exc)
                ALERT_WS_DELIVERIES_TOTAL.labels(status="failed").inc()
                stale_clients.append(connection)

        for stale in stale_clients:
            self.disconnect(stale)

        latency_seconds = _compute_delivery_latency(alert_payload.get("triggered_at"), start)
        ALERT_DELIVERY_LATENCY_SECONDS.observe(latency_seconds)
