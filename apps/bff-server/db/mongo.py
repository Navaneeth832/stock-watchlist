from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase


def init_mongo_client(mongo_uri: str, db_name: str) -> tuple[AsyncIOMotorClient, AsyncIOMotorDatabase]:
    """Create a Motor MongoDB client and return (client, database)."""
    client = AsyncIOMotorClient(mongo_uri, serverSelectionTimeoutMS=3000)
    return client, client[db_name]


def close_mongo_client(client: AsyncIOMotorClient | None) -> None:
    """Close the Motor MongoDB client."""
    if client is not None:
        client.close()


async def ensure_mongo_indexes(db: AsyncIOMotorDatabase) -> None:
    """Create indexes on ticker for earnings snapshots and market news."""
    await db["earnings_snapshots"].create_index("ticker")
    await db["market_news"].create_index([("ticker", 1), ("published_at", -1)])


async def get_earnings_and_news(
    db: AsyncIOMotorDatabase,
    ticker: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Fetch the latest quarterly earnings snapshot and recent news for a ticker."""
    normalized = ticker.strip().upper()
    snapshot = await db["earnings_snapshots"].find_one(
        {"ticker": normalized},
        {"_id": 0},
    )
    news_cursor = (
        db["market_news"]
        .find({"ticker": normalized}, {"_id": 0})
        .sort("published_at", -1)
        .limit(10)
    )
    news = await news_cursor.to_list(length=10)
    return snapshot, news


async def insert_market_news(db: AsyncIOMotorDatabase, item: dict[str, Any]) -> None:
    """Persist a market news document into MongoDB without mutating the caller's dict."""
    await db["market_news"].insert_one(dict(item))
