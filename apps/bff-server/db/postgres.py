from typing import Any

import asyncpg

POSTGRES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS holdings (
    id SERIAL PRIMARY KEY,
    ticker VARCHAR(16) NOT NULL,
    sector VARCHAR(64) NOT NULL,
    shares NUMERIC(12, 4) NOT NULL,
    avg_buy_price NUMERIC(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_rules (
    id SERIAL PRIMARY KEY,
    ticker VARCHAR(16) NOT NULL,
    condition_type VARCHAR(32) NOT NULL,
    target_value NUMERIC(12, 4) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    triggered_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dividends (
    id SERIAL PRIMARY KEY,
    ticker VARCHAR(16) NOT NULL,
    ex_date DATE NOT NULL,
    pay_date DATE NOT NULL,
    amount_per_share NUMERIC(10, 4) NOT NULL
);

CREATE OR REPLACE FUNCTION notify_alert_rule_change()
RETURNS TRIGGER AS $$
BEGIN
    PERFORM pg_notify('alert_rules_changed', row_to_json(NEW)::text);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS alert_rules_cdc_trigger ON alert_rules;
CREATE TRIGGER alert_rules_cdc_trigger
AFTER INSERT OR UPDATE ON alert_rules
FOR EACH ROW
EXECUTE FUNCTION notify_alert_rule_change();
"""


async def init_postgres_pool(dsn: str) -> asyncpg.Pool:
    """Create an asyncpg connection pool."""
    return await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=10)


async def close_postgres_pool(pool: asyncpg.Pool | None) -> None:
    """Close the asyncpg connection pool."""
    if pool is not None:
        await pool.close()


async def ensure_postgres_schema(pool: asyncpg.Pool) -> None:
    """Create relational tables and CDC notify triggers if missing."""
    async with pool.acquire() as conn:
        await conn.execute(POSTGRES_SCHEMA_SQL)


async def list_alert_rules(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Return all alert rules ordered by newest first."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, ticker, condition_type, target_value::float AS target_value,
                   is_active, triggered_at, created_at
            FROM alert_rules
            ORDER BY id DESC
            """
        )
    return [dict(row) for row in rows]


async def create_alert_rule(
    pool: asyncpg.Pool,
    ticker: str,
    condition_type: str,
    target_value: float,
) -> dict[str, Any]:
    """Insert a new alert rule and return the created record."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO alert_rules (ticker, condition_type, target_value)
            VALUES ($1, $2, $3)
            RETURNING id, ticker, condition_type, target_value::float AS target_value,
                      is_active, triggered_at, created_at
            """,
            ticker,
            condition_type,
            target_value,
        )
    return dict(row)


async def get_portfolio_summary_data(
    pool: asyncpg.Pool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return sector totals and chronological dividend payout rows."""
    async with pool.acquire() as conn:
        sector_rows = await conn.fetch(
            """
            SELECT sector,
                   SUM(shares * avg_buy_price)::float AS market_value
            FROM holdings
            GROUP BY sector
            ORDER BY market_value DESC
            """
        )
        dividend_rows = await conn.fetch(
            """
            SELECT d.ticker,
                   d.ex_date,
                   d.pay_date,
                   SUM(h.shares)::float AS shares,
                   d.amount_per_share::float AS amount_per_share
            FROM dividends d
            INNER JOIN holdings h ON h.ticker = d.ticker
            GROUP BY d.id, d.ticker, d.ex_date, d.pay_date, d.amount_per_share
            ORDER BY d.ex_date ASC
            """
        )
    return [dict(row) for row in sector_rows], [dict(row) for row in dividend_rows]
