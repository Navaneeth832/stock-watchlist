import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import aio_pika
from aio_pika.abc import (
    AbstractChannel,
    AbstractExchange,
    AbstractIncomingMessage,
    AbstractQueue,
    AbstractRobustConnection,
    DeliveryMode,
    ExchangeType,
)
from aio_pika.exceptions import AMQPException

EVENTS_EXCHANGE_NAME = "stockpulse.events"
PRICE_UPDATED_ROUTING_KEY = "price.updated"
ALERT_TRIGGERED_ROUTING_KEY = "alert.triggered"
NEWS_PUBLISHED_ROUTING_KEY = "news.published"
PRICE_UPDATED_QUEUE = "price.updated"
ALERT_TRIGGERED_QUEUE = "alert.triggered"
NEWS_PUBLISHED_QUEUE = "news.published"

_DEFAULT_LOGGER = logging.getLogger("stockpulse.events")


def encode_event(payload: dict[str, Any]) -> bytes:
    """Serialize an event dictionary into UTF-8 JSON bytes."""
    return json.dumps(payload).encode("utf-8")


def decode_event(body: bytes) -> dict[str, Any]:
    """Deserialize UTF-8 JSON bytes into an event dictionary."""
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Decoded RabbitMQ event payload must be a JSON object")
    return data


async def connect_rabbitmq_with_retry(
    rabbitmq_url: str,
    max_attempts: int = 10,
    base_delay: float = 1.5,
    logger: logging.Logger | None = None,
) -> AbstractRobustConnection:
    """Connect to RabbitMQ with exponential backoff retries."""
    log = logger or _DEFAULT_LOGGER
    last_error: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            connection = await aio_pika.connect_robust(rabbitmq_url)
            log.info("Connected to RabbitMQ")
            return connection
        except (AMQPException, OSError, TimeoutError) as exc:
            last_error = exc
            delay = min(base_delay * attempt, 10.0)
            log.warning(
                "RabbitMQ connection attempt %s/%s failed (%s); retrying in %.1fs",
                attempt,
                max_attempts,
                exc,
                delay,
            )
            await asyncio.sleep(delay)

    raise ConnectionError(f"Failed to connect to RabbitMQ after {max_attempts} attempts") from last_error


async def declare_events_topology(
    channel: AbstractChannel,
) -> tuple[AbstractExchange, AbstractQueue, AbstractQueue, AbstractQueue]:
    """Declare the shared topic exchange and durable queues for price, alert, and news events."""
    exchange = await channel.declare_exchange(
        EVENTS_EXCHANGE_NAME,
        ExchangeType.TOPIC,
        durable=True,
    )
    price_queue = await channel.declare_queue(PRICE_UPDATED_QUEUE, durable=True)
    await price_queue.bind(exchange, routing_key=PRICE_UPDATED_ROUTING_KEY)

    alert_queue = await channel.declare_queue(ALERT_TRIGGERED_QUEUE, durable=True)
    await alert_queue.bind(exchange, routing_key=ALERT_TRIGGERED_ROUTING_KEY)

    news_queue = await channel.declare_queue(NEWS_PUBLISHED_QUEUE, durable=True)
    await news_queue.bind(exchange, routing_key=NEWS_PUBLISHED_ROUTING_KEY)

    return exchange, price_queue, alert_queue, news_queue


async def publish_event(
    exchange: AbstractExchange,
    routing_key: str,
    payload: dict[str, Any],
) -> None:
    """Publish a persistent JSON message onto the shared RabbitMQ exchange."""
    message = aio_pika.Message(
        body=encode_event(payload),
        content_type="application/json",
        delivery_mode=DeliveryMode.PERSISTENT,
    )
    await exchange.publish(message, routing_key=routing_key)


class EventPublisher:
    """Managed RabbitMQ event publisher with lazy/resilient connection setup."""

    def __init__(self, rabbitmq_url: str, logger: logging.Logger | None = None) -> None:
        self._rabbitmq_url = rabbitmq_url
        self._logger = logger or _DEFAULT_LOGGER
        self._connection: AbstractRobustConnection | None = None
        self._channel: AbstractChannel | None = None
        self._exchange: AbstractExchange | None = None

    @property
    def is_connected(self) -> bool:
        return self._exchange is not None and self._connection is not None

    async def connect(self, max_attempts: int = 10) -> None:
        self._connection = await connect_rabbitmq_with_retry(
            self._rabbitmq_url,
            max_attempts=max_attempts,
            logger=self._logger,
        )
        self._channel = await self._connection.channel()
        self._exchange, _, _, _ = await declare_events_topology(self._channel)

    async def publish(self, routing_key: str, payload: dict[str, Any]) -> None:
        if self._exchange is None:
            await self.connect()
        if self._exchange is None:
            raise RuntimeError("RabbitMQ exchange is not initialized")
        await publish_event(self._exchange, routing_key, payload)

    async def close(self) -> None:
        if self._connection is not None and not self._connection.is_closed:
            await self._connection.close()
        self._connection = None
        self._channel = None
        self._exchange = None


async def consume_events(
    rabbitmq_url: str,
    queue_name: str,
    on_message: Callable[[dict[str, Any]], Awaitable[None]],
    logger: logging.Logger | None = None,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Consume JSON events from a declared RabbitMQ queue until cancelled or stopped."""
    log = logger or _DEFAULT_LOGGER
    connection = await connect_rabbitmq_with_retry(rabbitmq_url, logger=log)
    try:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=20)
        _, price_queue, alert_queue, news_queue = await declare_events_topology(channel)

        queue_map = {
            PRICE_UPDATED_QUEUE: price_queue,
            ALERT_TRIGGERED_QUEUE: alert_queue,
            NEWS_PUBLISHED_QUEUE: news_queue,
        }
        target_queue = queue_map.get(queue_name)
        if target_queue is None:
            target_queue = await channel.declare_queue(queue_name, durable=True)

        async def _handle_incoming(message: AbstractIncomingMessage) -> None:
            async with message.process(requeue=False):
                try:
                    payload = decode_event(message.body)
                except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
                    log.warning("Skipping malformed RabbitMQ message on %s: %s", queue_name, exc)
                    return
                await on_message(payload)

        consumer_tag = await target_queue.consume(_handle_incoming)
        log.info("Consuming RabbitMQ queue '%s'", queue_name)
        try:
            if stop_event is None:
                await asyncio.Future()
            else:
                await stop_event.wait()
        finally:
            await target_queue.cancel(consumer_tag)
    finally:
        if not connection.is_closed:
            await connection.close()
