import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import asyncpg
import redis.asyncio as aioredis
from aio_pika.exceptions import AMQPException
from cache import close_redis_client, init_redis_client
from config import get_settings
from db import (
    close_mongo_client,
    close_postgres_pool,
    ensure_mongo_indexes,
    ensure_postgres_schema,
    init_mongo_client,
    init_postgres_pool,
    seed_all,
)
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from logging_config import configure_logging
from prometheus_fastapi_instrumentator import Instrumentator
from pymongo.errors import PyMongoError
from routers import (
    alerts_router,
    earnings_router,
    news_router,
    portfolio_router,
    watchlist_router,
    ws_alerts_router,
)
from schemas import HealthResponse
from ws import AlertWebSocketManager

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.common_events import ALERT_TRIGGERED_QUEUE, EventPublisher, consume_events

logger = configure_logging()


async def _consume_alerts_loop(
    rabbitmq_url: str,
    manager: AlertWebSocketManager,
    stop_event: asyncio.Event,
) -> None:
    """Keep consuming alert.triggered events and broadcasting them over WebSockets."""
    while not stop_event.is_set():
        try:
            await consume_events(
                rabbitmq_url=rabbitmq_url,
                queue_name=ALERT_TRIGGERED_QUEUE,
                on_message=manager.broadcast_alert,
                logger=logger,
                stop_event=stop_event,
            )
        except asyncio.CancelledError:
            raise
        except (AMQPException, ConnectionError, OSError, TimeoutError) as exc:
            logger.warning("BFF RabbitMQ alert consumer interrupted (%s); retrying in 5s", exc)
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=5.0)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize and tear down database, cache, and RabbitMQ WebSocket consumer."""
    settings = get_settings()
    app.state.pg_pool = None
    app.state.mongo_client = None
    app.state.mongo_db = None
    app.state.redis_client = None
    app.state.alert_manager = AlertWebSocketManager()
    app.state.rabbitmq_stop_event = asyncio.Event()
    app.state.rabbitmq_consumer_task = None
    app.state.event_publisher = None

    if settings.postgres_dsn:
        try:
            pg_pool = await init_postgres_pool(settings.postgres_dsn)
            await ensure_postgres_schema(pg_pool)
            app.state.pg_pool = pg_pool
        except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
            logger.warning("PostgreSQL initialization skipped/failed: %s", exc)

    if settings.mongo_uri:
        try:
            mongo_client, mongo_db = init_mongo_client(settings.mongo_uri, settings.mongo_db)
            await mongo_db.command("ping")
            await ensure_mongo_indexes(mongo_db)
            app.state.mongo_client = mongo_client
            app.state.mongo_db = mongo_db
        except (PyMongoError, OSError, TimeoutError) as exc:
            logger.warning("MongoDB initialization skipped/failed: %s", exc)

    if settings.redis_url:
        try:
            redis_client = init_redis_client(settings.redis_url)
            await redis_client.ping()
            app.state.redis_client = redis_client
        except (aioredis.RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis initialization skipped/failed: %s", exc)

    if (
        settings.auto_seed_on_startup
        and app.state.pg_pool is not None
        and app.state.mongo_db is not None
    ):
        try:
            await seed_all(app.state.pg_pool, app.state.mongo_db)
            logger.info("Database seeding completed")
        except (asyncpg.PostgresError, PyMongoError, OSError, TimeoutError) as exc:
            logger.warning("Database seeding skipped/failed: %s", exc)

    if settings.rabbitmq_url:
        publisher = EventPublisher(settings.rabbitmq_url, logger=logger)
        try:
            await publisher.connect(max_attempts=5)
            app.state.event_publisher = publisher
        except (ConnectionError, AMQPException, OSError, TimeoutError) as exc:
            logger.warning("BFF RabbitMQ publisher init skipped/failed: %s", exc)
            app.state.event_publisher = publisher

        app.state.rabbitmq_consumer_task = asyncio.create_task(
            _consume_alerts_loop(
                settings.rabbitmq_url,
                app.state.alert_manager,
                app.state.rabbitmq_stop_event,
            )
        )

    try:
        yield
    finally:
        app.state.rabbitmq_stop_event.set()
        task: asyncio.Task[None] | None = app.state.rabbitmq_consumer_task
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if app.state.event_publisher is not None:
            await app.state.event_publisher.close()
        await close_postgres_pool(app.state.pg_pool)
        close_mongo_client(app.state.mongo_client)
        await close_redis_client(app.state.redis_client)


app = FastAPI(
    title="Stock Pulse BFF",
    description="Backend-for-Frontend REST API for Stock Pulse Watchlist, Portfolio & Earnings MFEs",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Cache", "X-Cache-Latency-Ms"],
)

app.include_router(watchlist_router)
app.include_router(alerts_router)
app.include_router(news_router)
app.include_router(portfolio_router)
app.include_router(earnings_router)
app.include_router(ws_alerts_router)

Instrumentator().instrument(app).expose(app, endpoint="/metrics")


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check() -> HealthResponse:
    """Return service health and connection readiness for backing stores."""
    consumer_task: asyncio.Task[None] | None = getattr(
        app.state,
        "rabbitmq_consumer_task",
        None,
    )
    rabbitmq_status = (
        "ok"
        if consumer_task is not None and not consumer_task.done()
        else "unavailable"
    )
    deps = {
        "postgres": "ok" if getattr(app.state, "pg_pool", None) is not None else "unavailable",
        "mongodb": "ok" if getattr(app.state, "mongo_db", None) is not None else "unavailable",
        "redis": "ok" if getattr(app.state, "redis_client", None) is not None else "unavailable",
        "rabbitmq": rabbitmq_status,
    }
    overall = "ok" if all(state == "ok" for state in deps.values()) else "degraded"
    return HealthResponse(status=overall, service="bff-server", dependencies=deps)
