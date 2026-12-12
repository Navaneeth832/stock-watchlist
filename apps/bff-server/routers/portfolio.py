from typing import Annotated

import asyncpg
from db import get_portfolio_summary_data
from dependencies import get_postgres
from fastapi import APIRouter, Depends
from schemas import (
    DividendCalendarItem,
    PortfolioSummaryResponse,
    SectorAllocation,
)

CONCENTRATION_THRESHOLD_PCT = 40.0

router = APIRouter(prefix="/api/v1/portfolio", tags=["Portfolio"])


@router.get("/summary", response_model=PortfolioSummaryResponse)
async def get_portfolio_summary(
    pg_pool: Annotated[asyncpg.Pool, Depends(get_postgres)],
) -> PortfolioSummaryResponse:
    """Aggregate sector concentration weights and upcoming dividend payouts."""
    sector_rows, dividend_rows = await get_portfolio_summary_data(pg_pool)

    total_value = sum(row["market_value"] for row in sector_rows)
    sectors: list[SectorAllocation] = []
    breached_sectors: list[str] = []

    for row in sector_rows:
        market_value = round(row["market_value"], 2)
        weight_pct = round((market_value / total_value) * 100, 2) if total_value > 0 else 0.0
        exceeds = weight_pct > CONCENTRATION_THRESHOLD_PCT
        if exceeds:
            breached_sectors.append(f"{row['sector']} ({weight_pct}%)")
        sectors.append(
            SectorAllocation(
                sector=row["sector"],
                market_value=market_value,
                weight_pct=weight_pct,
                exceeds_limit=exceeds,
            )
        )

    dividend_calendar: list[DividendCalendarItem] = []
    total_dividends = 0.0
    for row in dividend_rows:
        expected_payout = round(row["shares"] * row["amount_per_share"], 2)
        total_dividends += expected_payout
        dividend_calendar.append(
            DividendCalendarItem(
                ticker=row["ticker"],
                ex_date=row["ex_date"],
                pay_date=row["pay_date"],
                shares=round(row["shares"], 4),
                amount_per_share=round(row["amount_per_share"], 4),
                expected_total_payout=expected_payout,
            )
        )

    concentration_warning = len(breached_sectors) > 0
    concentration_message = (
        f"Sector concentration exceeds {CONCENTRATION_THRESHOLD_PCT:.0f}%: {', '.join(breached_sectors)}"
        if concentration_warning
        else None
    )

    return PortfolioSummaryResponse(
        total_portfolio_value=round(total_value, 2),
        concentration_warning=concentration_warning,
        concentration_threshold_pct=CONCENTRATION_THRESHOLD_PCT,
        concentration_message=concentration_message,
        sectors=sectors,
        dividend_calendar=dividend_calendar,
        total_expected_dividends=round(total_dividends, 2),
    )
