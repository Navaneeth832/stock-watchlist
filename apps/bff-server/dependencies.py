import asyncpg
import redis.asyncio as aioredis
from fastapi import HTTPException, Request, status
from motor.motor_asyncio import AsyncIOMotorDatabase


def get_postgres(request: Request) -> asyncpg.Pool:
    """Return the active PostgreSQL pool or raise 503 if unavailable."""
    pool: asyncpg.Pool | None = getattr(request.app.state, "pg_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL connection is not available",
        )
    return pool


def get_mongo(request: Request) -> AsyncIOMotorDatabase:
    """Return the active MongoDB database or raise 503 if unavailable."""
    db: AsyncIOMotorDatabase | None = getattr(request.app.state, "mongo_db", None)
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MongoDB connection is not available",
        )
    return db


def get_redis(request: Request) -> aioredis.Redis:
    """Return the active Redis client or raise 503 if unavailable."""
    client: aioredis.Redis | None = getattr(request.app.state, "redis_client", None)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis connection is not available",
        )
    return client
