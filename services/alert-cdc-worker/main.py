import asyncio
import json
import signal
import sys
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg
from aio_pika.exceptions import AMQPException

REPO_ROOT = Path(__file__).resolve().parents[2]
BFF_DIR = REPO_ROOT / "apps" / "bff-server"
for _path in (str(REPO_ROOT), str(BFF_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from config import get_settings
from db.postgres import close_postgres_pool, init_postgres_pool
from logging_config import configure_logging

from services.common_events import (
    ALERT_TRIGGERED_ROUTING_KEY,
    NEWS_PUBLISHED_QUEUE,
    PRICE_UPDATED_QUEUE,
    EventPublisher,
    consume_events,
)

CDC_CHANNEL = "alert_rules_changed"
logger = configure_logging()


def _format_alert_message(
    ticker: str,
    condition_type: str,
    target_value: float,
    actual_value: float,
    reason: str | None = None,
) -> str:
    if condition_type == "PRICE_ABOVE":
        return f"{ticker} crossed above ${target_value:.2f} (current: ${actual_value:.2f})"
    if condition_type == "PRICE_BELOW":
        return f"{ticker} dropped below ${target_value:.2f} (current: ${actual_value:.2f})"
    if condition_type == "VOLUME_SPIKE":
        return (
            f"{ticker} volume spiked to {int(actual_value):,} "
            f"(threshold: {int(target_value):,})"
        )
    if condition_type == "NEWS_DIP_RISK":
        base = (
            f"{ticker} predicted dip risk {actual_value:.0%} "
            f"(threshold: {target_value:.0%})"
        )
        return f"{base} — {reason}" if reason else base
    return f"{ticker} triggered {condition_type} (actual={actual_value}, target={target_value})"


class AlertRuleEngine:
    """In-memory active alert rule registry updated via PostgreSQL CDC notifications."""

    def __init__(self) -> None:
        self.rules_by_id: dict[int, dict[str, Any]] = {}

    def load_rules(self, rows: list[dict[str, Any]]) -> None:
        """Replace in-memory active rules from an initial PostgreSQL snapshot."""
        self.rules_by_id.clear()
        for row in rows:
            if row.get("is_active", True):
                rule_id = int(row["id"])
                self.rules_by_id[rule_id] = {
                    "id": rule_id,
                    "ticker": str(row["ticker"]).strip().upper(),
                    "condition_type": str(row["condition_type"]),
                    "target_value": float(row["target_value"]),
                    "is_active": True,
                }

    def apply_cdc_payload(self, raw_payload: str) -> dict[str, Any] | None:
        """Sync an insert/update CDC payload from Postgres LISTEN/NOTIFY into memory."""
        try:
            payload = json.loads(raw_payload)
        except json.JSONDecodeError as exc:
            logger.warning("Ignoring malformed CDC payload: %s", exc)
            return None

        if not isinstance(payload, dict) or "id" not in payload:
            return None

        rule_id = int(payload["id"])
        is_active = bool(payload.get("is_active", False))

        if not is_active:
            removed = self.rules_by_id.pop(rule_id, None)
            if removed is not None:
                logger.info("CDC deactivated alert rule id=%s (%s)", rule_id, removed["ticker"])
            return None

        rule = {
            "id": rule_id,
            "ticker": str(payload["ticker"]).strip().upper(),
            "condition_type": str(payload["condition_type"]),
            "target_value": float(payload["target_value"]),
            "is_active": True,
        }
        self.rules_by_id[rule_id] = rule
        logger.info(
            "CDC synced active alert rule id=%s (%s %s %s)",
            rule_id,
            rule["ticker"],
            rule["condition_type"],
            rule["target_value"],
        )
        return rule

    def remove_rule(self, rule_id: int) -> None:
        """Remove a rule from the active in-memory registry."""
        self.rules_by_id.pop(rule_id, None)

    def evaluate_tick(self, tick: dict[str, Any]) -> list[dict[str, Any]]:
        """Evaluate all active rules for the tick's ticker and return triggered alert events."""
        ticker = str(tick.get("ticker", "")).strip().upper()
        if not ticker:
            return []

        price = float(tick["price"])
        volume = int(tick["volume"])
        triggered_at = datetime.now(UTC).isoformat()
        triggered_events: list[dict[str, Any]] = []

        for rule in list(self.rules_by_id.values()):
            if rule["ticker"] != ticker:
                continue

            condition_type = rule["condition_type"]
            target_value = float(rule["target_value"])
            actual_value: float | None = None

            if condition_type == "PRICE_ABOVE" and price >= target_value or condition_type == "PRICE_BELOW" and price <= target_value:
                actual_value = price
            elif condition_type == "VOLUME_SPIKE" and volume >= target_value:
                actual_value = float(volume)

            if actual_value is not None:
                triggered_events.append(
                    {
                        "alert_id": rule["id"],
                        "ticker": ticker,
                        "condition_type": condition_type,
                        "target_value": target_value,
                        "actual_value": actual_value,
                        "message": _format_alert_message(
                            ticker,
                            condition_type,
                            target_value,
                            actual_value,
                        ),
                        "triggered_at": triggered_at,
                    }
                )

        return triggered_events

    def evaluate_news(self, news_event: dict[str, Any]) -> list[dict[str, Any]]:
        """Evaluate active NEWS_DIP_RISK rules against a scored breaking news event."""
        ticker = str(news_event.get("ticker", "")).strip().upper()
        if not ticker:
            return []

        raw_score = news_event.get("dip_risk_score")
        if raw_score is None:
            return []

        dip_risk_score = float(raw_score)
        headline = str(news_event.get("headline", "")).strip()
        reason = str(news_event.get("reason", "")).strip() or headline
        triggered_at = datetime.now(UTC).isoformat()
        triggered_events: list[dict[str, Any]] = []

        for rule in list(self.rules_by_id.values()):
            if rule["ticker"] != ticker or rule["condition_type"] != "NEWS_DIP_RISK":
                continue

            target_value = float(rule["target_value"])
            if dip_risk_score >= target_value:
                triggered_events.append(
                    {
                        "alert_id": rule["id"],
                        "ticker": ticker,
                        "condition_type": "NEWS_DIP_RISK",
                        "target_value": target_value,
                        "actual_value": dip_risk_score,
                        "headline": headline,
                        "sentiment": news_event.get("sentiment"),
                        "analyzer_source": news_event.get("analyzer_source"),
                        "message": _format_alert_message(
                            ticker,
                            "NEWS_DIP_RISK",
                            target_value,
                            dip_risk_score,
                            reason=reason,
                        ),
                        "triggered_at": triggered_at,
                    }
                )

        return triggered_events


async def load_active_rules(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Fetch all currently active alert rules from PostgreSQL."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, ticker, condition_type, target_value::float AS target_value, is_active
            FROM alert_rules
            WHERE is_active = TRUE
            ORDER BY id ASC
            """
        )
    return [dict(row) for row in rows]


async def mark_rule_triggered(
    pool: asyncpg.Pool,
    alert_id: int,
    triggered_at: datetime,
) -> bool:
    """Atomically mark a one-shot alert rule as triggered and inactive in PostgreSQL."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE alert_rules
            SET is_active = FALSE, triggered_at = $2
            WHERE id = $1 AND is_active = TRUE
            RETURNING id
            """,
            alert_id,
            triggered_at,
        )
    return row is not None


class AlertCdcWorker:
    """Coordinates PostgreSQL LISTEN/NOTIFY CDC sync and RabbitMQ tick evaluation."""

    def __init__(
        self,
        pg_pool: asyncpg.Pool,
        publisher: EventPublisher,
        engine: AlertRuleEngine | None = None,
    ) -> None:
        self.pg_pool = pg_pool
        self.publisher = publisher
        self.engine = engine or AlertRuleEngine()

    def handle_cdc_notification(
        self,
        _connection: asyncpg.Connection,
        _pid: int,
        _channel: str,
        payload: str,
    ) -> None:
        """Callback invoked by asyncpg when PostgreSQL emits NOTIFY alert_rules_changed."""
        self.engine.apply_cdc_payload(payload)

    async def _emit_triggered_alerts(self, candidates: list[dict[str, Any]]) -> None:
        """Atomically mark triggered rules in Postgres and publish alert.triggered events."""
        for event in candidates:
            triggered_dt = datetime.fromisoformat(event["triggered_at"])
            updated = await mark_rule_triggered(self.pg_pool, event["alert_id"], triggered_dt)
            self.engine.remove_rule(event["alert_id"])
            if not updated:
                continue

            try:
                await self.publisher.publish(ALERT_TRIGGERED_ROUTING_KEY, event)
                logger.info(
                    "Triggered alert id=%s: %s",
                    event["alert_id"],
                    event["message"],
                    extra={"ticker": event["ticker"]},
                )
            except (AMQPException, ConnectionError, OSError, TimeoutError) as exc:
                logger.warning("Failed to publish alert.triggered event: %s", exc)

    async def handle_price_tick(self, tick: dict[str, Any]) -> None:
        """Evaluate an incoming price.updated event and emit any triggered alerts."""
        await self._emit_triggered_alerts(self.engine.evaluate_tick(tick))

    async def handle_news_event(self, news_event: dict[str, Any]) -> None:
        """Evaluate an incoming news.published event and emit predictive dip alerts."""
        await self._emit_triggered_alerts(self.engine.evaluate_news(news_event))


async def run_worker(stop_event: asyncio.Event | None = None) -> None:
    """Start the PostgreSQL CDC listener and RabbitMQ price.updated consumer."""
    settings = get_settings()
    if not settings.postgres_dsn:
        raise RuntimeError("POSTGRES_DSN must be configured for alert-cdc-worker")
    if not settings.rabbitmq_url:
        raise RuntimeError("RABBITMQ_URL must be configured for alert-cdc-worker")

    shutdown_event = stop_event or asyncio.Event()
    pg_pool = await init_postgres_pool(settings.postgres_dsn)
    listener_conn: asyncpg.Connection | None = None
    publisher = EventPublisher(settings.rabbitmq_url, logger=logger)

    try:
        worker = AlertCdcWorker(pg_pool=pg_pool, publisher=publisher)
        initial_rules = await load_active_rules(pg_pool)
        worker.engine.load_rules(initial_rules)
        logger.info("Loaded %s active alert rules from PostgreSQL", len(initial_rules))

        listener_conn = await asyncpg.connect(settings.postgres_dsn)
        await listener_conn.add_listener(CDC_CHANNEL, worker.handle_cdc_notification)
        logger.info("Listening on PostgreSQL CDC channel '%s'", CDC_CHANNEL)

        await publisher.connect()
        await asyncio.gather(
            consume_events(
                rabbitmq_url=settings.rabbitmq_url,
                queue_name=PRICE_UPDATED_QUEUE,
                on_message=worker.handle_price_tick,
                logger=logger,
                stop_event=shutdown_event,
            ),
            consume_events(
                rabbitmq_url=settings.rabbitmq_url,
                queue_name=NEWS_PUBLISHED_QUEUE,
                on_message=worker.handle_news_event,
                logger=logger,
                stop_event=shutdown_event,
            ),
        )
    finally:
        if listener_conn is not None and not listener_conn.is_closed():
            with suppress(asyncpg.PostgresError, OSError):
                await listener_conn.remove_listener(CDC_CHANNEL, worker.handle_cdc_notification)
            await listener_conn.close()
        await publisher.close()
        await close_postgres_pool(pg_pool)


def _main() -> None:
    stop_event = asyncio.Event()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    try:
        loop.run_until_complete(run_worker(stop_event))
    except KeyboardInterrupt:
        stop_event.set()
    finally:
        loop.close()


if __name__ == "__main__":
    _main()
