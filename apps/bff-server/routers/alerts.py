import logging
from typing import Annotated

import asyncpg
from db import create_alert_rule, list_alert_rules
from dependencies import get_postgres
from fastapi import APIRouter, Depends, status
from schemas import AlertRuleCreate, AlertRuleResponse

router = APIRouter(prefix="/api/v1/alerts", tags=["Alerts"])
logger = logging.getLogger("stockpulse.bff.alerts")


@router.get("", response_model=list[AlertRuleResponse])
async def get_alerts(
    pg_pool: Annotated[asyncpg.Pool, Depends(get_postgres)],
) -> list[AlertRuleResponse]:
    """Retrieve all configured price/volume alert rules from PostgreSQL."""
    rows = await list_alert_rules(pg_pool)
    return [AlertRuleResponse(**row) for row in rows]


@router.post("", response_model=AlertRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_alert(
    payload: AlertRuleCreate,
    pg_pool: Annotated[asyncpg.Pool, Depends(get_postgres)],
) -> AlertRuleResponse:
    """Create a new alert rule in PostgreSQL (triggers CDC NOTIFY event)."""
    row = await create_alert_rule(
        pg_pool,
        ticker=payload.ticker,
        condition_type=payload.condition_type,
        target_value=payload.target_value,
    )
    logger.info(
        "Created alert rule",
        extra={"endpoint": "/api/v1/alerts", "ticker": payload.ticker},
    )
    return AlertRuleResponse(**row)
