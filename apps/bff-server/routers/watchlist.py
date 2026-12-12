import logging
from typing import Annotated

import redis.asyncio as aioredis
from cache import get_watchlist_quotes
from db import WATCHLIST_TICKERS
from dependencies import get_redis
from fastapi import APIRouter, Depends, Response
from schemas import WatchlistResponse

router = APIRouter(prefix="/api/v1/watchlist", tags=["Watchlist"])
logger = logging.getLogger("stockpulse.bff.watchlist")


@router.get("", response_model=WatchlistResponse)
async def get_watchlist(
    response: Response,
    redis_client: Annotated[aioredis.Redis, Depends(get_redis)],
) -> WatchlistResponse:
    """Return live watchlist quotes and top movers with Redis cache status headers."""
    quotes, top_movers, cache_status, latency_ms = await get_watchlist_quotes(
        redis_client,
        WATCHLIST_TICKERS,
    )
    response.headers["X-Cache"] = cache_status
    response.headers["X-Cache-Latency-Ms"] = str(latency_ms)

    logger.info(
        "Served watchlist quotes",
        extra={
            "endpoint": "/api/v1/watchlist",
            "cache_status": cache_status,
            "latency_ms": latency_ms,
        },
    )
    return WatchlistResponse(
        quotes=quotes,
        top_movers=top_movers,
        cache_status=cache_status,
        cache_latency_ms=latency_ms,
    )
