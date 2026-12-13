import asyncio
from datetime import UTC, date, datetime
from typing import Any

import asyncpg
from config import get_settings
from motor.motor_asyncio import AsyncIOMotorDatabase

from .mongo import close_mongo_client, ensure_mongo_indexes, init_mongo_client
from .postgres import close_postgres_pool, ensure_postgres_schema, init_postgres_pool

WATCHLIST_TICKERS: list[str] = [
    "AAPL",
    "NVDA",
    "MSFT",
    "GOOGL",
    "AMZN",
    "RELIANCE",
    "TCS",
    "INFY",
    "HDFCBANK",
    "JPM",
]

SEED_QUOTES: dict[str, dict[str, Any]] = {
    "AAPL": {"price": 228.45, "volume": 48_210_300, "change_pct": 1.34},
    "NVDA": {"price": 138.90, "volume": 65_140_900, "change_pct": 2.85},
    "MSFT": {"price": 424.15, "volume": 22_904_100, "change_pct": 0.72},
    "GOOGL": {"price": 182.60, "volume": 19_480_200, "change_pct": -0.45},
    "AMZN": {"price": 212.30, "volume": 31_770_500, "change_pct": 1.12},
    "RELIANCE": {"price": 35.80, "volume": 12_450_000, "change_pct": -0.92},
    "TCS": {"price": 49.40, "volume": 6_320_400, "change_pct": 0.61},
    "INFY": {"price": 22.75, "volume": 8_910_000, "change_pct": -1.28},
    "HDFCBANK": {"price": 20.65, "volume": 14_620_800, "change_pct": 0.44},
    "JPM": {"price": 218.90, "volume": 9_512_600, "change_pct": 1.67},
}

SEED_HOLDINGS: list[tuple[str, str, float, float]] = [
    ("AAPL", "Technology", 10.0, 220.00),
    ("NVDA", "Technology", 15.0, 130.00),
    ("MSFT", "Technology", 4.0, 410.00),
    ("TCS", "Technology", 20.0, 48.00),
    ("HDFCBANK", "Banking", 80.0, 20.00),
    ("JPM", "Banking", 7.0, 210.00),
    ("RELIANCE", "Energy", 70.0, 35.00),
]

SEED_DIVIDENDS: list[tuple[str, date, date, float]] = [
    ("AAPL", date(2026, 12, 22), date(2027, 1, 5), 0.25),
    ("MSFT", date(2027, 1, 14), date(2027, 1, 30), 0.83),
    ("JPM", date(2027, 1, 28), date(2027, 2, 12), 1.25),
    ("TCS", date(2027, 2, 6), date(2027, 2, 20), 0.42),
    ("NVDA", date(2027, 2, 18), date(2027, 3, 4), 0.04),
    ("HDFCBANK", date(2027, 3, 2), date(2027, 3, 18), 0.31),
    ("RELIANCE", date(2027, 3, 15), date(2027, 3, 29), 0.18),
]

SEED_ALERTS: list[tuple[str, str, float]] = [
    ("AAPL", "PRICE_ABOVE", 232.00),
    ("NVDA", "PRICE_BELOW", 132.00),
    ("RELIANCE", "VOLUME_SPIKE", 25_000_000.0),
    ("AAPL", "NEWS_DIP_RISK", 0.70),
]

SEED_EARNINGS: list[dict[str, Any]] = [
    {
        "ticker": "AAPL",
        "quarter": "Q3 2026",
        "revenue": 94.9,
        "prev_revenue": 89.5,
        "net_profit": 24.7,
        "prev_net_profit": 22.9,
        "margin_pct": 26.0,
        "prev_margin_pct": 25.6,
        "highlights": [
            "Services revenue hit an all-time quarterly high of $25.0B.",
            "Installed base of active devices reached a new peak across all segments.",
        ],
    },
    {
        "ticker": "NVDA",
        "quarter": "Q3 2026",
        "revenue": 35.1,
        "prev_revenue": 18.1,
        "net_profit": 19.3,
        "prev_net_profit": 9.2,
        "margin_pct": 55.0,
        "prev_margin_pct": 50.8,
        "highlights": [
            "Data Center revenue grew 94% YoY driven by Blackwell architecture ramp.",
            "Gross margin remained above 74% on strong enterprise AI demand.",
        ],
    },
    {
        "ticker": "MSFT",
        "quarter": "Q3 2026",
        "revenue": 65.6,
        "prev_revenue": 56.5,
        "net_profit": 24.7,
        "prev_net_profit": 22.3,
        "margin_pct": 37.7,
        "prev_margin_pct": 39.5,
        "highlights": [
            "Azure and cloud services revenue grew 33% YoY.",
            "AI services contributed 12 percentage points to Azure growth.",
        ],
    },
    {
        "ticker": "GOOGL",
        "quarter": "Q3 2026",
        "revenue": 88.3,
        "prev_revenue": 76.7,
        "net_profit": 26.3,
        "prev_net_profit": 19.7,
        "margin_pct": 29.8,
        "prev_margin_pct": 25.7,
        "highlights": [
            "Google Cloud revenue jumped 35% YoY with expanding operating margins.",
            "Search and YouTube ad revenue outperformed consensus estimates.",
        ],
    },
    {
        "ticker": "AMZN",
        "quarter": "Q3 2026",
        "revenue": 158.9,
        "prev_revenue": 143.1,
        "net_profit": 15.3,
        "prev_net_profit": 9.9,
        "margin_pct": 9.6,
        "prev_margin_pct": 6.9,
        "highlights": [
            "AWS operating margin expanded to 38% on custom silicon adoption.",
            "North America retail fulfillment costs declined for the seventh straight quarter.",
        ],
    },
    {
        "ticker": "RELIANCE",
        "quarter": "Q3 2026",
        "revenue": 28.4,
        "prev_revenue": 26.8,
        "net_profit": 2.3,
        "prev_net_profit": 2.1,
        "margin_pct": 8.1,
        "prev_margin_pct": 7.8,
        "highlights": [
            "Digital services ARPU climbed 7% YoY with steady 5G subscriber additions.",
            "Retail footprint surpassed 19,000 stores nationwide.",
        ],
    },
    {
        "ticker": "TCS",
        "quarter": "Q3 2026",
        "revenue": 7.67,
        "prev_revenue": 7.21,
        "net_profit": 1.44,
        "prev_net_profit": 1.36,
        "margin_pct": 18.8,
        "prev_margin_pct": 18.9,
        "highlights": [
            "Total contract value (TCV) order book closed at $8.6B for the quarter.",
            "BFSI vertical returned to sequential constant-currency growth.",
        ],
    },
    {
        "ticker": "INFY",
        "quarter": "Q3 2026",
        "revenue": 4.91,
        "prev_revenue": 4.66,
        "net_profit": 0.78,
        "prev_net_profit": 0.74,
        "margin_pct": 15.9,
        "prev_margin_pct": 15.9,
        "highlights": [
            "Raised full-year constant-currency revenue guidance for the second time.",
            "Large deal wins totaled $2.4B with 41% net new business.",
        ],
    },
    {
        "ticker": "HDFCBANK",
        "quarter": "Q3 2026",
        "revenue": 9.12,
        "prev_revenue": 8.20,
        "net_profit": 2.04,
        "prev_net_profit": 1.91,
        "margin_pct": 22.4,
        "prev_margin_pct": 23.3,
        "highlights": [
            "Retail deposit growth outpaced industry average by 320 bps.",
            "Gross NPA ratio remained stable at 1.33%.",
        ],
    },
    {
        "ticker": "JPM",
        "quarter": "Q3 2026",
        "revenue": 42.7,
        "prev_revenue": 39.9,
        "net_profit": 12.9,
        "prev_net_profit": 13.2,
        "margin_pct": 30.2,
        "prev_margin_pct": 33.1,
        "highlights": [
            "Investment banking fees surged 31% YoY on debt underwriting activity.",
            "CET1 capital ratio strengthened to 15.3%.",
        ],
    },
]


def _build_seed_news() -> list[dict[str, Any]]:
    now = datetime.now(UTC).isoformat()
    news_templates: dict[str, list[tuple[str, str]]] = {
        "AAPL": [
            ("Apple expands on-device AI features ahead of holiday refresh cycle", "positive"),
            ("Supply chain checks show steady iPhone Pro lead times", "neutral"),
        ],
        "NVDA": [
            ("Hyperscalers raise AI capex forecasts for next four quarters", "positive"),
            ("New networking switch targets multi-cluster inference bottlenecks", "positive"),
        ],
        "MSFT": [
            ("Microsoft signs multi-year cloud modernization deal in healthcare", "positive"),
            ("Enterprise seat upgrades stabilize Office commercial growth", "neutral"),
        ],
        "GOOGL": [
            ("Regulatory review keeps ad-tech remedies in focus for investors", "negative"),
            ("Cloud AI workspace adoption climbs among mid-market teams", "positive"),
        ],
        "AMZN": [
            ("Same-day delivery expansion lifts Prime order frequency", "positive"),
            ("AWS introduces lower-latency inference instances", "positive"),
        ],
        "RELIANCE": [
            ("New energy gigafactory commissioning remains on schedule", "positive"),
            ("Refining margins soften slightly amid regional fuel inventory builds", "negative"),
        ],
        "TCS": [
            ("TCS secures five-year core banking transformation mandate", "positive"),
            ("Management flags steady discretionary spend recovery in North America", "neutral"),
        ],
        "INFY": [
            ("Infosys rolls out industry-specific GenAI accelerators for manufacturing", "positive"),
            ("European client ramp-ups face minor seasonal furloughs", "negative"),
        ],
        "HDFCBANK": [
            ("Credit-deposit ratio improves ahead of analyst expectations", "positive"),
            ("Branch expansion focuses on semi-urban wealth hubs", "neutral"),
        ],
        "JPM": [
            ("JPMorgan net interest income outlook nudged higher for year-end", "positive"),
            ("Consumer card delinquencies tick up modestly in line with normalization", "neutral"),
        ],
    }
    docs: list[dict[str, Any]] = []
    for ticker, items in news_templates.items():
        for headline, sentiment in items:
            docs.append(
                {
                    "ticker": ticker,
                    "headline": headline,
                    "sentiment": sentiment,
                    "published_at": now,
                }
            )
    return docs


async def seed_postgres(pool: asyncpg.Pool) -> None:
    """Idempotently populate PostgreSQL holdings, dividends, and alert rules."""
    async with pool.acquire() as conn:
        holdings_count = await conn.fetchval("SELECT COUNT(*) FROM holdings")
        if holdings_count == 0:
            await conn.executemany(
                "INSERT INTO holdings (ticker, sector, shares, avg_buy_price) VALUES ($1, $2, $3, $4)",
                SEED_HOLDINGS,
            )

        dividends_count = await conn.fetchval("SELECT COUNT(*) FROM dividends")
        if dividends_count == 0:
            await conn.executemany(
                "INSERT INTO dividends (ticker, ex_date, pay_date, amount_per_share) VALUES ($1, $2, $3, $4)",
                SEED_DIVIDENDS,
            )

        alerts_count = await conn.fetchval("SELECT COUNT(*) FROM alert_rules")
        if alerts_count == 0:
            await conn.executemany(
                "INSERT INTO alert_rules (ticker, condition_type, target_value) VALUES ($1, $2, $3)",
                SEED_ALERTS,
            )


async def seed_mongo(db: AsyncIOMotorDatabase) -> None:
    """Idempotently populate MongoDB earnings snapshots and market news."""
    if await db["earnings_snapshots"].count_documents({}) == 0:
        await db["earnings_snapshots"].insert_many([doc.copy() for doc in SEED_EARNINGS])

    if await db["market_news"].count_documents({}) == 0:
        await db["market_news"].insert_many(_build_seed_news())


async def seed_all(pg_pool: asyncpg.Pool, mongo_db: AsyncIOMotorDatabase) -> None:
    """Run all idempotent PostgreSQL and MongoDB seeders."""
    await seed_postgres(pg_pool)
    await seed_mongo(mongo_db)


async def _main() -> None:
    settings = get_settings()
    pg_pool = await init_postgres_pool(settings.postgres_dsn)
    mongo_client, mongo_db = init_mongo_client(settings.mongo_uri, settings.mongo_db)
    try:
        await ensure_postgres_schema(pg_pool)
        await ensure_mongo_indexes(mongo_db)
        await seed_all(pg_pool, mongo_db)
    finally:
        await close_postgres_pool(pg_pool)
        close_mongo_client(mongo_client)


if __name__ == "__main__":
    asyncio.run(_main())
