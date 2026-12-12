import json
import time
from datetime import UTC, datetime
from typing import Any, Literal

import redis.asyncio as aioredis
from db.seed import SEED_QUOTES
from prometheus_client import Counter

QUOTE_TTL_SECONDS = 10
TOP_MOVERS_TTL_SECONDS = 15

CACHE_HITS_TOTAL = Counter(
    "bff_redis_cache_hits_total",
    "Total number of watchlist Redis cache hits",
)
CACHE_MISSES_TOTAL = Counter(
    "bff_redis_cache_misses_total",
    "Total number of watchlist Redis cache misses",
)


def init_redis_client(redis_url: str) -> aioredis.Redis:
    """Create an async Redis client."""
    return aioredis.from_url(redis_url, encoding="utf-8", decode_responses=True)


async def close_redis_client(client: aioredis.Redis | None) -> None:
    """Close the async Redis client."""
    if client is not None:
        await client.aclose()


def compute_top_movers(quotes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sorted_by_change = sorted(quotes, key=lambda q: q["change_pct"], reverse=True)
    gainers = [
        {
            "ticker": q["ticker"],
            "price": q["price"],
            "change_pct": q["change_pct"],
            "direction": "gainer",
        }
        for q in sorted_by_change[:2]
    ]
    losers = [
        {
            "ticker": q["ticker"],
            "price": q["price"],
            "change_pct": q["change_pct"],
            "direction": "loser",
        }
        for q in sorted_by_change[-2:][::-1]
    ]
    return gainers + losers


async def get_watchlist_quotes(
    client: aioredis.Redis,
    tickers: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Literal["HIT", "MISS"], float]:
    """Read watchlist quotes from Redis using cache-aside with seed fallback."""
    start = time.perf_counter()
    quote_keys = [f"quote:{ticker}" for ticker in tickers]
    cached_values = await client.mget([*quote_keys, "top_movers"])

    raw_quotes = cached_values[:-1]
    raw_movers = cached_values[-1]

    quotes: list[dict[str, Any]] = []
    missing_quotes: dict[str, dict[str, Any]] = {}
    now_iso = datetime.now(UTC).isoformat()

    for ticker, raw_value in zip(tickers, raw_quotes):
        if raw_value is not None:
            parsed = json.loads(raw_value)
            parsed["ticker"] = ticker
            quotes.append(parsed)
        else:
            baseline = SEED_QUOTES.get(
                ticker,
                {"price": 100.0, "volume": 1_000_000, "change_pct": 0.0},
            )
            fallback_quote = {
                "ticker": ticker,
                "price": baseline["price"],
                "volume": baseline["volume"],
                "change_pct": baseline["change_pct"],
                "updated_at": now_iso,
            }
            quotes.append(fallback_quote)
            missing_quotes[ticker] = fallback_quote

    if missing_quotes:
        cache_status: Literal["HIT", "MISS"] = "MISS"
        CACHE_MISSES_TOTAL.inc()
    else:
        cache_status = "HIT"
        CACHE_HITS_TOTAL.inc()

    top_movers: list[dict[str, Any]]
    if raw_movers is not None and not missing_quotes:
        top_movers = json.loads(raw_movers)
    else:
        top_movers = compute_top_movers(quotes)

    if missing_quotes or raw_movers is None:
        async with client.pipeline(transaction=False) as pipe:
            for ticker, quote in missing_quotes.items():
                pipe.set(f"quote:{ticker}", json.dumps(quote), ex=QUOTE_TTL_SECONDS)
            if raw_movers is None or missing_quotes:
                pipe.set("top_movers", json.dumps(top_movers), ex=TOP_MOVERS_TTL_SECONDS)
            await pipe.execute()

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    return quotes, top_movers, cache_status, latency_ms
