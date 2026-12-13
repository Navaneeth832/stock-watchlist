import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import redis.asyncio as aioredis
from aio_pika.exceptions import AMQPException
from config import get_settings
from db import get_earnings_and_news, insert_market_news
from dependencies import get_mongo
from fastapi import APIRouter, Depends, Request, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import PyMongoError
from schemas import MarketNewsItem, NewsIngestRequest, NewsIngestResponse

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.common_events import NEWS_PUBLISHED_ROUTING_KEY, EventPublisher
from services.news_analyzer import analyze_news_dip_risk

router = APIRouter(prefix="/api/v1/news", tags=["News"])
logger = logging.getLogger("stockpulse.bff.news")


async def _load_quote_context(
    redis_client: aioredis.Redis | None,
    ticker: str,
) -> dict[str, Any] | None:
    if redis_client is None:
        return None
    try:
        raw = await redis_client.get(f"quote:{ticker}")
    except (aioredis.RedisError, AttributeError, OSError, TimeoutError):
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


@router.post("", response_model=NewsIngestResponse, status_code=status.HTTP_201_CREATED)
async def ingest_breaking_news(
    payload: NewsIngestRequest,
    request: Request,
    mongo_db: Annotated[AsyncIOMotorDatabase, Depends(get_mongo)],
) -> NewsIngestResponse:
    """Score breaking news for dip risk (Groq LLM + fallback), store in MongoDB, and emit event."""
    settings = get_settings()
    ticker = payload.ticker

    earnings_context: dict[str, Any] | None = None
    try:
        earnings_context, _ = await get_earnings_and_news(mongo_db, ticker)
    except (PyMongoError, AttributeError, OSError, TimeoutError):
        earnings_context = None

    redis_client: aioredis.Redis | None = getattr(request.app.state, "redis_client", None)
    quote_context = await _load_quote_context(redis_client, ticker)

    analysis, analyzer_source = await analyze_news_dip_risk(
        ticker=ticker,
        headline=payload.headline,
        groq_api_key=settings.groq_api_key,
        earnings_context=earnings_context,
        quote_context=quote_context,
        logger=logger,
    )

    published_at = datetime.now(UTC).isoformat()
    news_doc: dict[str, Any] = {
        "ticker": ticker,
        "headline": payload.headline,
        "sentiment": analysis.sentiment,
        "published_at": published_at,
        "dip_risk_score": analysis.dip_risk_score,
        "analysis_reason": analysis.reason,
        "analyzer_source": analyzer_source,
    }
    await insert_market_news(mongo_db, news_doc)

    published_to_bus = False
    publisher: EventPublisher | None = getattr(request.app.state, "event_publisher", None)
    if publisher is not None:
        event_payload = {
            "ticker": ticker,
            "headline": payload.headline,
            "sentiment": analysis.sentiment,
            "dip_risk_score": analysis.dip_risk_score,
            "predicted_direction": analysis.predicted_direction,
            "reason": analysis.reason,
            "analyzer_source": analyzer_source,
            "published_at": published_at,
        }
        try:
            await publisher.publish(NEWS_PUBLISHED_ROUTING_KEY, event_payload)
            published_to_bus = True
        except (AMQPException, ConnectionError, OSError, TimeoutError, RuntimeError) as exc:
            logger.warning("Failed to publish news.published event for %s: %s", ticker, exc)

    logger.info(
        "Scored breaking news for %s (dip_risk=%.2f, source=%s, published=%s)",
        ticker,
        analysis.dip_risk_score,
        analyzer_source,
        published_to_bus,
        extra={"endpoint": "/api/v1/news", "ticker": ticker},
    )

    return NewsIngestResponse(
        status="analyzed",
        news=MarketNewsItem(**news_doc),
        dip_risk_score=analysis.dip_risk_score,
        predicted_direction=analysis.predicted_direction,
        reason=analysis.reason,
        analyzer_source=analyzer_source,
        published_to_bus=published_to_bus,
    )
