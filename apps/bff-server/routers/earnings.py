from typing import Annotated

from db import get_earnings_and_news
from dependencies import get_mongo
from fastapi import APIRouter, Depends, HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from schemas import EarningsDetailResponse, EarningsSnapshot, MarketNewsItem

router = APIRouter(prefix="/api/v1/earnings", tags=["Earnings"])


def _pct_delta(current: float, previous: float) -> float:
    if previous == 0:
        return 0.0
    return round(((current - previous) / abs(previous)) * 100, 2)


@router.get("/{ticker}", response_model=EarningsDetailResponse)
async def get_ticker_earnings(
    ticker: str,
    mongo_db: Annotated[AsyncIOMotorDatabase, Depends(get_mongo)],
) -> EarningsDetailResponse:
    """Fetch quarterly result snapshot and recent news headlines from MongoDB."""
    raw_snapshot, raw_news = await get_earnings_and_news(mongo_db, ticker)
    if raw_snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No earnings data found for ticker '{ticker.upper()}'",
        )

    snapshot = EarningsSnapshot(
        ticker=raw_snapshot["ticker"],
        quarter=raw_snapshot["quarter"],
        revenue=raw_snapshot["revenue"],
        prev_revenue=raw_snapshot["prev_revenue"],
        revenue_delta_pct=_pct_delta(raw_snapshot["revenue"], raw_snapshot["prev_revenue"]),
        net_profit=raw_snapshot["net_profit"],
        prev_net_profit=raw_snapshot["prev_net_profit"],
        net_profit_delta_pct=_pct_delta(
            raw_snapshot["net_profit"],
            raw_snapshot["prev_net_profit"],
        ),
        margin_pct=raw_snapshot["margin_pct"],
        prev_margin_pct=raw_snapshot["prev_margin_pct"],
        margin_delta_pct=round(raw_snapshot["margin_pct"] - raw_snapshot["prev_margin_pct"], 2),
        highlights=raw_snapshot.get("highlights", []),
    )

    news = [MarketNewsItem(**item) for item in raw_news]
    return EarningsDetailResponse(snapshot=snapshot, news=news)
