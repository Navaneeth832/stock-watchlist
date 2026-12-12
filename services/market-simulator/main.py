import asyncio
import json
import secrets
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import redis.asyncio as aioredis
import uvicorn
from aio_pika.exceptions import AMQPException
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field, field_validator

REPO_ROOT = Path(__file__).resolve().parents[2]
BFF_DIR = REPO_ROOT / "apps" / "bff-server"
for _path in (str(REPO_ROOT), str(BFF_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from cache import (
    QUOTE_TTL_SECONDS,
    TOP_MOVERS_TTL_SECONDS,
    close_redis_client,
    compute_top_movers,
    init_redis_client,
)
from config import get_settings
from db.seed import SEED_QUOTES, WATCHLIST_TICKERS
from logging_config import configure_logging

from services.common_events import PRICE_UPDATED_ROUTING_KEY, EventPublisher

TICK_INTERVAL_SECONDS = 2.5
logger = configure_logging()


def _random_unit() -> float:
    """Return a uniform float in [0.0, 1.0) without using the non-crypto random module."""
    return secrets.randbelow(10_000) / 10_000.0


class SimulateMoveRequest(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=16, examples=["AAPL"])
    price_pct: float = Field(default=5.0, gt=0, le=50.0, examples=[5.0])
    target_price: float | None = Field(default=None, gt=0, examples=[240.0])
    volume_multiplier: float = Field(default=1.0, ge=0.1, le=20.0, examples=[3.0])

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Ticker must not be blank")
        return cleaned


class MarketSimulator:
    """In-memory simulated market feed that syncs quotes to Redis and RabbitMQ."""

    def __init__(
        self,
        redis_client: aioredis.Redis | None = None,
        publisher: EventPublisher | None = None,
    ) -> None:
        self.redis_client = redis_client
        self.publisher = publisher
        now_iso = datetime.now(UTC).isoformat()
        self.baselines: dict[str, float] = {}
        self.quotes: dict[str, dict[str, Any]] = {}

        for ticker in WATCHLIST_TICKERS:
            seed = SEED_QUOTES[ticker]
            self.baselines[ticker] = float(seed["price"])
            self.quotes[ticker] = {
                "ticker": ticker,
                "price": float(seed["price"]),
                "volume": int(seed["volume"]),
                "prev_volume": int(seed["volume"]),
                "change_pct": float(seed["change_pct"]),
                "updated_at": now_iso,
            }

    def tick_all(self) -> list[dict[str, Any]]:
        """Advance all 10 tickers by one simulated market tick and return event payloads."""
        now_iso = datetime.now(UTC).isoformat()
        events: list[dict[str, Any]] = []

        for ticker in WATCHLIST_TICKERS:
            current = self.quotes[ticker]
            prev_volume = int(current["volume"])
            delta_pct = (_random_unit() - 0.48) * 1.4  # Slight upward drift, +/- ~0.7%
            new_price = round(max(1.0, current["price"] * (1 + delta_pct / 100.0)), 2)

            base_volume = int(SEED_QUOTES[ticker]["volume"])
            volume_factor = 0.75 + (_random_unit() * 0.6)
            new_volume = max(1_000, int(base_volume * volume_factor))
            change_pct = round(((new_price - self.baselines[ticker]) / self.baselines[ticker]) * 100, 2)

            current["price"] = new_price
            current["volume"] = new_volume
            current["prev_volume"] = prev_volume
            current["change_pct"] = change_pct
            current["updated_at"] = now_iso

            events.append(
                {
                    "ticker": ticker,
                    "price": new_price,
                    "volume": new_volume,
                    "prev_volume": prev_volume,
                    "change_pct": change_pct,
                    "timestamp": now_iso,
                }
            )
        return events

    def force_move(
        self,
        ticker: str,
        direction: Literal["spike", "drop"],
        price_pct: float = 5.0,
        target_price: float | None = None,
        volume_multiplier: float = 1.0,
    ) -> dict[str, Any]:
        """Force an immediate price spike/drop and optional volume surge for a ticker."""
        normalized = ticker.strip().upper()
        if normalized not in self.quotes:
            raise KeyError(normalized)

        now_iso = datetime.now(UTC).isoformat()
        current = self.quotes[normalized]
        prev_volume = int(current["volume"])

        if target_price is not None:
            new_price = round(target_price, 2)
        elif direction == "spike":
            new_price = round(current["price"] * (1 + price_pct / 100.0), 2)
        else:
            new_price = round(max(0.01, current["price"] * (1 - price_pct / 100.0)), 2)

        new_volume = max(1_000, int(prev_volume * volume_multiplier))
        change_pct = round(((new_price - self.baselines[normalized]) / self.baselines[normalized]) * 100, 2)

        current["price"] = new_price
        current["volume"] = new_volume
        current["prev_volume"] = prev_volume
        current["change_pct"] = change_pct
        current["updated_at"] = now_iso

        return {
            "ticker": normalized,
            "price": new_price,
            "volume": new_volume,
            "prev_volume": prev_volume,
            "change_pct": change_pct,
            "timestamp": now_iso,
        }

    async def sync_and_publish(self, events: list[dict[str, Any]]) -> None:
        """Persist latest quotes/top_movers to Redis and publish price.updated events."""
        if self.redis_client is not None:
            try:
                quote_list = [
                    {
                        "ticker": q["ticker"],
                        "price": q["price"],
                        "volume": q["volume"],
                        "change_pct": q["change_pct"],
                        "updated_at": q["updated_at"],
                    }
                    for q in self.quotes.values()
                ]
                top_movers = compute_top_movers(quote_list)
                async with self.redis_client.pipeline(transaction=False) as pipe:
                    for quote in quote_list:
                        pipe.set(
                            f"quote:{quote['ticker']}",
                            json.dumps(quote),
                            ex=QUOTE_TTL_SECONDS,
                        )
                    pipe.set("top_movers", json.dumps(top_movers), ex=TOP_MOVERS_TTL_SECONDS)
                    await pipe.execute()
            except (aioredis.RedisError, OSError, TimeoutError) as exc:
                logger.warning("Redis update failed in market-simulator: %s", exc)

        if self.publisher is not None:
            for event in events:
                try:
                    await self.publisher.publish(PRICE_UPDATED_ROUTING_KEY, event)
                except (AMQPException, ConnectionError, OSError, TimeoutError) as exc:
                    logger.warning("RabbitMQ publish failed for %s: %s", event["ticker"], exc)
                    break


async def _simulation_loop(simulator: MarketSimulator, stop_event: asyncio.Event) -> None:
    """Publish simulated market ticks every 2-3 seconds until stopped."""
    while not stop_event.is_set():
        events = simulator.tick_all()
        await simulator.sync_and_publish(events)
        logger.info("Published simulated tick batch for %s tickers", len(events))
        with suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=TICK_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize Redis + RabbitMQ connections and run the background tick loop."""
    settings = get_settings()
    redis_client: aioredis.Redis | None = None
    publisher: EventPublisher | None = None

    if settings.redis_url:
        try:
            redis_client = init_redis_client(settings.redis_url)
            await redis_client.ping()
        except (aioredis.RedisError, OSError, TimeoutError) as exc:
            logger.warning("Market simulator Redis connection failed: %s", exc)
            redis_client = None

    if settings.rabbitmq_url:
        publisher = EventPublisher(settings.rabbitmq_url, logger=logger)
        try:
            await publisher.connect(max_attempts=5)
        except (ConnectionError, AMQPException, OSError, TimeoutError) as exc:
            logger.warning("Market simulator RabbitMQ connection failed: %s", exc)

    simulator = MarketSimulator(redis_client=redis_client, publisher=publisher)
    stop_event = asyncio.Event()
    task = asyncio.create_task(_simulation_loop(simulator, stop_event))

    app.state.simulator = simulator
    app.state.stop_event = stop_event
    app.state.sim_task = task

    try:
        yield
    finally:
        stop_event.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if publisher is not None:
            await publisher.close()
        await close_redis_client(redis_client)


app = FastAPI(
    title="Stock Pulse Market Simulator",
    description="Simulated stock market tick generator with live demo spike/drop controls",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health() -> dict[str, Any]:
    """Return simulator health and connection status."""
    simulator: MarketSimulator = app.state.simulator
    return {
        "status": "ok",
        "service": "market-simulator",
        "tick_interval_seconds": TICK_INTERVAL_SECONDS,
        "redis_connected": simulator.redis_client is not None,
        "rabbitmq_connected": bool(simulator.publisher and simulator.publisher.is_connected),
    }


@app.get("/quotes")
async def get_simulated_quotes() -> dict[str, Any]:
    """Inspect current simulated quote values."""
    simulator: MarketSimulator = app.state.simulator
    return {"quotes": list(simulator.quotes.values())}


async def _handle_forced_move(
    direction: Literal["spike", "drop"],
    payload: SimulateMoveRequest,
) -> dict[str, Any]:
    simulator: MarketSimulator = app.state.simulator
    try:
        event = simulator.force_move(
            ticker=payload.ticker,
            direction=direction,
            price_pct=payload.price_pct,
            target_price=payload.target_price,
            volume_multiplier=payload.volume_multiplier,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown watchlist ticker '{payload.ticker}'",
        ) from exc

    await simulator.sync_and_publish([event])
    logger.info(
        "Simulated %s for %s (price=%.2f, volume=%s)",
        direction,
        event["ticker"],
        event["price"],
        event["volume"],
    )
    return {"status": "published", "direction": direction, "event": event}


@app.post("/simulate/spike")
async def simulate_spike(payload: SimulateMoveRequest) -> dict[str, Any]:
    """Force an immediate upward price spike and optional volume surge for a ticker."""
    return await _handle_forced_move("spike", payload)


@app.post("/simulate/drop")
async def simulate_drop(payload: SimulateMoveRequest) -> dict[str, Any]:
    """Force an immediate downward price drop and optional volume surge for a ticker."""
    return await _handle_forced_move("drop", payload)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
