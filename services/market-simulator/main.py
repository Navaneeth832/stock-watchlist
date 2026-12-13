import asyncio
import json
import secrets
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
import redis.asyncio as aioredis
import uvicorn
from aio_pika.exceptions import AMQPException
from fastapi import FastAPI, HTTPException, status
from prometheus_client import Counter, Histogram
from prometheus_fastapi_instrumentator import Instrumentator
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

from services.common_events import (
    NEWS_PUBLISHED_ROUTING_KEY,
    PRICE_UPDATED_ROUTING_KEY,
    EventPublisher,
)
from services.news_analyzer import analyze_news_dip_risk

TICK_INTERVAL_SECONDS = 2.5
logger = configure_logging()

SIMULATOR_TICK_PUBLISH_DURATION = Histogram(
    "simulator_tick_publish_duration_seconds",
    "Latency of syncing market-simulator quotes to Redis and RabbitMQ in seconds",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
SIMULATOR_TICKS_PUBLISHED_TOTAL = Counter(
    "simulator_ticks_published_total",
    "Total number of simulated market ticks published",
)

SIMULATED_NEWS_CATALOG: dict[str, tuple[str, ...]] = {
    "AAPL": (
        "Apple warns on Foxconn assembly bottlenecks and cuts Q4 iPhone shipment outlook",
        "EU antitrust regulators open formal App Store fee probe against Apple",
        "Apple Services bookings hit record monthly run-rate ahead of holiday quarter",
    ),
    "NVDA": (
        "US expands AI accelerator export controls, clouding NVIDIA Q4 data center revenue",
        "NVIDIA flags tighter Blackwell packaging yields and near-term gross margin pressure",
        "Hyperscalers raise annual GPU capex guidance, lifting NVIDIA backlog visibility",
    ),
    "MSFT": (
        "Enterprise cloud seat optimizations weigh on Microsoft Azure growth guidance",
        "Microsoft faces EU licensing scrutiny over Teams bundling practices",
        "Microsoft Copilot enterprise adoption accelerates across Fortune 500 renewals",
    ),
    "GOOGL": (
        "DOJ seeks structural ad-tech remedies against Google, raising margin risk",
        "Rising AI search compute costs pressure Alphabet operating margins this quarter",
        "Google Cloud signs multi-year sovereign AI infrastructure agreement",
    ),
    "AMZN": (
        "Amazon warns on higher logistics fuel costs and softer European retail demand",
        "AWS faces intensifying enterprise price competition in cloud storage",
        "Amazon Prime Video ad tier outperforms advertiser spend forecasts",
    ),
    "RELIANCE": (
        "Refining margin compression weighs on Reliance O2C quarterly earnings outlook",
        "Higher telecom spectrum capex delays free cash flow inflection at Reliance Jio",
        "Reliance Retail reports steady festive footfall across tier-2 store expansion",
    ),
    "TCS": (
        "North American BFSI clients defer discretionary IT deals, slowing TCS ramp-ups",
        "TCS flags wage-hike margin headwind ahead of Q4 deal pipeline conversion",
        "TCS wins multi-year European core banking cloud modernization mandate",
    ),
    "INFY": (
        "Infosys trims upper-end FY revenue guidance amid sluggish US retail tech spend",
        "Higher subcontracting costs squeeze Infosys quarterly operating margins",
        "Infosys expands generative AI enterprise deal wins across manufacturing clients",
    ),
    "HDFCBANK": (
        "Elevated deposit competition pressures HDFC Bank net interest margins",
        "RBI tightened unsecured lending norms slow HDFC Bank retail credit growth",
        "HDFC Bank asset quality remains stable with sequential CASA ratio recovery",
    ),
    "JPM": (
        "JPMorgan raises credit-loss provisions as commercial real estate delinquencies rise",
        "Expected Fed rate cuts weigh on JPMorgan net interest income guidance",
        "JPMorgan investment banking advisory fees rebound strongly on M&A pipeline",
    ),
}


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


class SimulateNewsRequest(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=16, examples=["AAPL"])
    headline: str | None = Field(
        default=None,
        min_length=5,
        max_length=500,
        examples=["Apple warns on supply chain delays and cuts Q4 shipment guidance"],
    )

    @field_validator("ticker")
    @classmethod
    def normalize_news_ticker(cls, value: str) -> str:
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
        self._pending_bias: dict[str, tuple[float, int]] = {}
        self._recent_headlines: dict[str, str] = {}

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

    def register_news_bias(
        self,
        ticker: str,
        dip_risk_score: float,
        predicted_direction: str,
    ) -> None:
        """Apply subtle multi-tick price drift after high-conviction breaking news."""
        normalized = ticker.strip().upper()
        if normalized not in self.quotes:
            return
        if predicted_direction == "down" and dip_risk_score >= 0.65:
            # Gentle bearish drift (-0.9% avg per tick for 3 ticks) after predictive alert fires.
            self._pending_bias[normalized] = (-0.9, 3)
        elif predicted_direction == "up" and dip_risk_score <= 0.30:
            self._pending_bias[normalized] = (0.6, 2)

    def pick_simulated_news(self) -> tuple[str, str]:
        """Pick a random watchlist ticker and dataset-relevant headline without immediate repeat."""
        ticker = secrets.choice(WATCHLIST_TICKERS)
        candidates = SIMULATED_NEWS_CATALOG.get(
            ticker,
            (f"{ticker} faces near-term margin uncertainty ahead of quarterly update",),
        )
        last_headline = self._recent_headlines.get(ticker)
        filtered = [h for h in candidates if h != last_headline] or list(candidates)
        headline = secrets.choice(filtered)
        self._recent_headlines[ticker] = headline
        return ticker, headline

    def tick_all(self) -> list[dict[str, Any]]:
        """Advance all 10 tickers by one simulated market tick and return event payloads."""
        now_iso = datetime.now(UTC).isoformat()
        events: list[dict[str, Any]] = []

        for ticker in WATCHLIST_TICKERS:
            current = self.quotes[ticker]
            prev_volume = int(current["volume"])
            delta_pct = (_random_unit() - 0.48) * 1.4  # Slight upward drift, +/- ~0.7%
            bias = self._pending_bias.get(ticker)
            if bias is not None:
                bias_pct, remaining = bias
                delta_pct += bias_pct
                if remaining <= 1:
                    self._pending_bias.pop(ticker, None)
                else:
                    self._pending_bias[ticker] = (bias_pct, remaining - 1)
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
        start = time.perf_counter()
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

        SIMULATOR_TICK_PUBLISH_DURATION.observe(max(0.0, time.perf_counter() - start))
        SIMULATOR_TICKS_PUBLISHED_TOTAL.inc(len(events))


async def _simulation_loop(simulator: MarketSimulator, stop_event: asyncio.Event) -> None:
    """Publish simulated market ticks every 2-3 seconds until stopped."""
    while not stop_event.is_set():
        events = simulator.tick_all()
        await simulator.sync_and_publish(events)
        logger.info("Published simulated tick batch for %s tickers", len(events))
        with suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=TICK_INTERVAL_SECONDS)


async def _publish_simulated_news_once(
    simulator: MarketSimulator,
    bff_internal_url: str,
    groq_api_key: str,
) -> dict[str, Any]:
    """Generate one dataset-relevant headline, route via BFF /api/v1/news (or local fallback)."""
    ticker, headline = simulator.pick_simulated_news()
    target_url = f"{bff_internal_url.rstrip('/')}/api/v1/news"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                target_url,
                json={"ticker": ticker, "headline": headline},
            )
            resp.raise_for_status()
            body = resp.json()

        dip_risk = float(body.get("dip_risk_score", 0.5))
        direction = str(body.get("predicted_direction", "flat"))
        source = str(body.get("analyzer_source", "fallback"))
        simulator.register_news_bias(ticker, dip_risk, direction)
        logger.info(
            "Background simulated news for %s via BFF (dip_risk=%.2f, source=%s)",
            ticker,
            dip_risk,
            source,
        )
        return body
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        logger.warning(
            "BFF news ingest unavailable for simulated news (%s); publishing directly",
            exc,
        )

    analysis, analyzer_source = await analyze_news_dip_risk(
        ticker=ticker,
        headline=headline,
        groq_api_key=groq_api_key,
        quote_context=simulator.quotes.get(ticker),
        logger=logger,
    )
    simulator.register_news_bias(ticker, analysis.dip_risk_score, analysis.predicted_direction)
    event = {
        "ticker": ticker,
        "headline": headline,
        "sentiment": analysis.sentiment,
        "dip_risk_score": analysis.dip_risk_score,
        "predicted_direction": analysis.predicted_direction,
        "reason": analysis.reason,
        "analyzer_source": analyzer_source,
        "published_at": datetime.now(UTC).isoformat(),
    }
    if simulator.publisher is not None:
        try:
            await simulator.publisher.publish(NEWS_PUBLISHED_ROUTING_KEY, event)
        except (AMQPException, ConnectionError, OSError, TimeoutError) as exc:
            logger.warning("RabbitMQ publish failed for background news %s: %s", ticker, exc)
    return {"status": "published", "analyzer_source": analyzer_source, "event": event}


async def _news_simulation_loop(
    simulator: MarketSimulator,
    stop_event: asyncio.Event,
    bff_internal_url: str,
    interval_seconds: float,
    groq_api_key: str,
) -> None:
    """Periodically generate dataset-relevant breaking news for Groq risk evaluation."""
    initial_delay = min(12.0, max(1.0, interval_seconds))
    with suppress(TimeoutError):
        await asyncio.wait_for(stop_event.wait(), timeout=initial_delay)

    while not stop_event.is_set():
        await _publish_simulated_news_once(
            simulator=simulator,
            bff_internal_url=bff_internal_url,
            groq_api_key=groq_api_key,
        )
        with suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=max(5.0, interval_seconds))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize Redis + RabbitMQ connections and run the background tick and news loops."""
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
    news_task: asyncio.Task[None] | None = None
    if settings.news_sim_enabled:
        news_task = asyncio.create_task(
            _news_simulation_loop(
                simulator=simulator,
                stop_event=stop_event,
                bff_internal_url=settings.bff_internal_url,
                interval_seconds=settings.news_sim_interval_seconds,
                groq_api_key=settings.groq_api_key,
            )
        )

    app.state.simulator = simulator
    app.state.stop_event = stop_event
    app.state.sim_task = task
    app.state.news_sim_task = news_task

    try:
        yield
    finally:
        stop_event.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if news_task is not None:
            news_task.cancel()
            with suppress(asyncio.CancelledError):
                await news_task
        if publisher is not None:
            await publisher.close()
        await close_redis_client(redis_client)


app = FastAPI(
    title="Stock Pulse Market Simulator",
    description="Simulated stock market tick generator with live demo spike/drop controls",
    version="1.0.0",
    lifespan=lifespan,
)

Instrumentator().instrument(app).expose(app, endpoint="/metrics")


@app.get("/health")
async def health() -> dict[str, Any]:
    """Return simulator health and connection status."""
    simulator: MarketSimulator = app.state.simulator
    settings = get_settings()
    return {
        "status": "ok",
        "service": "market-simulator",
        "tick_interval_seconds": TICK_INTERVAL_SECONDS,
        "news_sim_enabled": settings.news_sim_enabled,
        "news_sim_interval_seconds": settings.news_sim_interval_seconds,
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


@app.post("/simulate/news")
async def simulate_news(payload: SimulateNewsRequest) -> dict[str, Any]:
    """Score a simulated breaking headline with Groq/fallback and publish news.published."""
    simulator: MarketSimulator = app.state.simulator
    ticker = payload.ticker
    if ticker not in simulator.quotes:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown watchlist ticker '{ticker}'",
        )

    headline = (
        payload.headline.strip()
        if payload.headline
        else f"{ticker} faces regulatory probe and warns on near-term margin pressure"
    )
    settings = get_settings()
    analysis, analyzer_source = await analyze_news_dip_risk(
        ticker=ticker,
        headline=headline,
        groq_api_key=settings.groq_api_key,
        quote_context=simulator.quotes[ticker],
        logger=logger,
    )
    published_at = datetime.now(UTC).isoformat()
    simulator.register_news_bias(ticker, analysis.dip_risk_score, analysis.predicted_direction)
    event = {
        "ticker": ticker,
        "headline": headline,
        "sentiment": analysis.sentiment,
        "dip_risk_score": analysis.dip_risk_score,
        "predicted_direction": analysis.predicted_direction,
        "reason": analysis.reason,
        "analyzer_source": analyzer_source,
        "published_at": published_at,
    }

    if simulator.publisher is not None:
        try:
            await simulator.publisher.publish(NEWS_PUBLISHED_ROUTING_KEY, event)
        except (AMQPException, ConnectionError, OSError, TimeoutError) as exc:
            logger.warning("RabbitMQ publish failed for news %s: %s", ticker, exc)

    logger.info(
        "Simulated breaking news for %s (dip_risk=%.2f, source=%s)",
        ticker,
        analysis.dip_risk_score,
        analyzer_source,
    )
    return {
        "status": "published",
        "analyzer_source": analyzer_source,
        "analysis": analysis.model_dump(),
        "event": event,
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
