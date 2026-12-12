from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

AlertConditionType = Literal["PRICE_ABOVE", "PRICE_BELOW", "VOLUME_SPIKE"]


class HealthResponse(BaseModel):
    status: str
    service: str
    dependencies: dict[str, str]


class WatchlistQuote(BaseModel):
    ticker: str
    price: float
    volume: int
    change_pct: float
    updated_at: str


class TopMover(BaseModel):
    ticker: str
    price: float
    change_pct: float
    direction: Literal["gainer", "loser"]


class WatchlistResponse(BaseModel):
    quotes: list[WatchlistQuote]
    top_movers: list[TopMover]
    cache_status: Literal["HIT", "MISS"]
    cache_latency_ms: float


class AlertRuleCreate(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=16, examples=["AAPL"])
    condition_type: AlertConditionType = Field(..., examples=["PRICE_ABOVE"])
    target_value: float = Field(..., gt=0, examples=[235.0])

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Ticker must not be blank")
        return cleaned


class AlertRuleResponse(BaseModel):
    id: int
    ticker: str
    condition_type: AlertConditionType
    target_value: float
    is_active: bool
    triggered_at: datetime | None = None
    created_at: datetime


class SectorAllocation(BaseModel):
    sector: str
    market_value: float
    weight_pct: float
    exceeds_limit: bool


class DividendCalendarItem(BaseModel):
    ticker: str
    ex_date: date
    pay_date: date
    shares: float
    amount_per_share: float
    expected_total_payout: float


class PortfolioSummaryResponse(BaseModel):
    total_portfolio_value: float
    concentration_warning: bool
    concentration_threshold_pct: float
    concentration_message: str | None = None
    sectors: list[SectorAllocation]
    dividend_calendar: list[DividendCalendarItem]
    total_expected_dividends: float


class EarningsSnapshot(BaseModel):
    ticker: str
    quarter: str
    revenue: float
    prev_revenue: float
    revenue_delta_pct: float
    net_profit: float
    prev_net_profit: float
    net_profit_delta_pct: float
    margin_pct: float
    prev_margin_pct: float
    margin_delta_pct: float
    highlights: list[str]


class MarketNewsItem(BaseModel):
    ticker: str
    headline: str
    sentiment: Literal["positive", "neutral", "negative"]
    published_at: str


class EarningsDetailResponse(BaseModel):
    snapshot: EarningsSnapshot
    news: list[MarketNewsItem]
