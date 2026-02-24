"""Portfolio positions endpoints (DB snapshot + sync)."""

import logging
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, status

from app.db import get_connection
from app.deps import get_iol_client
from app.iol_client import IOLClient, IOLClientError
from app.trade_journal.available_funds import refresh_available_funds_snapshot
from app.trade_journal.linked_order_monitors import (
    reactivate_timed_out_linked_order_monitors_for_open_positions,
    update_active_linked_order_monitor_limits,
)
from app.trade_journal.portfolio_positions import (
    ensure_portfolio_positions_schema,
    load_portfolio_positions,
    upsert_portfolio_positions,
)
from app.schemas import (
    PortfolioPositionLimitsUpdateRequest,
    PortfolioPositionLimitsUpdateResponse,
    PortfolioPositionsResponse,
    PortfolioPositionResponse,
    PortfolioSyncResponse,
)

router = APIRouter(tags=["portfolio_positions"])
logger = logging.getLogger(__name__)


def _normalize_currency_key(value: str) -> str:
    raw = (value or "").strip().lower().replace("-", "").replace("_", "")
    if raw in {"ars", "pesoargentino", "pesosargentinos", "peso"}:
        return "ARS"
    if raw in {"usd", "dolarestadounidense", "dolaresestadounidenses", "usdolars"}:
        return "USD"
    return (value or "").strip().upper()


def _position_limits_key(*, symbol: str, market: str, plazo: str, currency: str) -> tuple[str, str, str, str]:
    return (
        (symbol or "").strip().upper(),
        (market or "").strip().lower(),
        (plazo or "").strip().lower(),
        _normalize_currency_key(currency),
    )


async def _load_active_linked_limits(conn) -> dict[tuple[str, str, str, str], tuple[float | None, float | None]]:
    """Load latest active SL/TP limits per normalized position key."""
    rows = await conn.fetch(
        '''
        WITH ranked AS (
            SELECT
                UPPER(symbol) AS symbol_key,
                LOWER(market) AS market_key,
                LOWER(plazo) AS plazo_key,
                CASE
                    WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(currency, '')), '-', ''), '_', ''))
                        IN ('ars', 'pesoargentino', 'pesosargentinos', 'peso') THEN 'ARS'
                    WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(currency, '')), '-', ''), '_', ''))
                        IN ('usd', 'dolarestadounidense', 'dolaresestadounidenses', 'usdolars') THEN 'USD'
                    ELSE UPPER(TRIM(COALESCE(currency, '')))
                END AS currency_key,
                stop_loss_price,
                take_profit_price,
                ROW_NUMBER() OVER (
                    PARTITION BY UPPER(symbol), LOWER(market), LOWER(plazo), UPPER(currency)
                    ORDER BY
                        CASE status WHEN 'monitoring' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,
                        updated_at DESC,
                        id DESC
                ) AS rn
            FROM linked_order_monitors
            WHERE status IN ('scheduled', 'monitoring')
        )
        SELECT
            symbol_key,
            market_key,
            plazo_key,
            currency_key,
            stop_loss_price,
            take_profit_price
        FROM ranked
        WHERE rn = 1
        '''
    )
    result: dict[tuple[str, str, str, str], tuple[float | None, float | None]] = {}
    for row in rows:
        key = (
            str(row["symbol_key"]),
            str(row["market_key"]),
            str(row["plazo_key"]),
            str(row["currency_key"]),
        )
        result[key] = (row["stop_loss_price"], row["take_profit_price"])
    return result


@router.get("/portfolio/positions", response_model=PortfolioPositionsResponse)
@router.get("/stocks/portfolio/positions", response_model=PortfolioPositionsResponse)
async def list_positions(
    market_scope: Literal["argentina", "eeuu"] | None = None,
    conn=Depends(get_connection),
) -> PortfolioPositionsResponse:
    """Return current portfolio positions from DB."""
    try:
        reactivated = await reactivate_timed_out_linked_order_monitors_for_open_positions(
            conn,
            limit=100,
            market_scope=market_scope,
        )
        if reactivated:
            logger.info(
                "Reactivated timed-out linked monitors on portfolio refresh: count=%s market_scope=%s",
                len(reactivated),
                market_scope or "all",
            )
    except Exception:
        logger.exception(
            "Failed to reactivate timed-out linked monitors on portfolio refresh: market_scope=%s",
            market_scope or "all",
        )

    try:
        positions = await load_portfolio_positions(conn, market_scope=market_scope)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    active_limits = await _load_active_linked_limits(conn)

    items: list[PortfolioPositionResponse] = []
    for p in positions:
        key = _position_limits_key(
            symbol=p.symbol,
            market=p.market,
            plazo=p.plazo,
            currency=p.currency,
        )
        stop_loss_limit, take_profit_limit = active_limits.get(key, (None, None))
        items.append(
            PortfolioPositionResponse.from_row(
                p,
                stop_loss_limit=stop_loss_limit,
                take_profit_limit=take_profit_limit,
            )
        )

    return PortfolioPositionsResponse(
        count=len(positions),
        positions=items,
    )


@router.post(
    "/portfolio/positions/sync",
    response_model=PortfolioSyncResponse,
    status_code=status.HTTP_200_OK,
)
@router.post(
    "/stocks/portfolio/positions/sync",
    response_model=PortfolioSyncResponse,
    status_code=status.HTTP_200_OK,
)
async def sync_positions(
    iol_client: IOLClient = Depends(get_iol_client),
    conn=Depends(get_connection),
) -> PortfolioSyncResponse:
    """Fetch portfolio from IOL and upsert into DB snapshot table."""
    await ensure_portfolio_positions_schema(conn)
    try:
        portfolio = await iol_client.get_portafolio()
    except IOLClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL API error: {exc.response.status_code}",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    upserted, removed = await upsert_portfolio_positions(conn, portfolio, clear_missing=True)

    try:
        reactivated = await reactivate_timed_out_linked_order_monitors_for_open_positions(
            conn,
            limit=100,
        )
        if reactivated:
            logger.info(
                "Reactivated timed-out linked monitors on portfolio sync: count=%s",
                len(reactivated),
            )
    except Exception:
        logger.exception("Failed to reactivate timed-out linked monitors on portfolio sync")

    try:
        await refresh_available_funds_snapshot(
            conn,
            iol_client,
            source="portfolio/positions/sync",
        )
    except Exception:
        logger.exception("Failed to refresh available funds snapshot after portfolio sync")
    return PortfolioSyncResponse(upserted=upserted, removed=removed)


@router.patch(
    "/portfolio/positions/limits",
    response_model=PortfolioPositionLimitsUpdateResponse,
    status_code=status.HTTP_200_OK,
)
@router.patch(
    "/stocks/portfolio/positions/limits",
    response_model=PortfolioPositionLimitsUpdateResponse,
    status_code=status.HTTP_200_OK,
)
async def update_position_limits(
    body: PortfolioPositionLimitsUpdateRequest,
    conn=Depends(get_connection),
) -> PortfolioPositionLimitsUpdateResponse:
    """Update active linked monitor SL/TP limits for one portfolio position."""
    if body.stop_loss_enabled and body.stop_loss_price is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="stop_loss_price must be set when stop_loss_enabled=true",
        )
    if body.take_profit_enabled and body.take_profit_price is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="take_profit_price must be set when take_profit_enabled=true",
        )

    monitor = await update_active_linked_order_monitor_limits(
        conn,
        symbol=body.symbol,
        market=body.market,
        plazo=body.plazo,
        currency=body.currency,
        stop_loss_enabled=body.stop_loss_enabled,
        take_profit_enabled=body.take_profit_enabled,
        stop_loss_price=body.stop_loss_price if body.stop_loss_enabled else None,
        take_profit_price=body.take_profit_price if body.take_profit_enabled else None,
    )
    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active linked monitor found for this portfolio position",
        )

    return PortfolioPositionLimitsUpdateResponse(
        monitor_id=monitor.id,
        status=monitor.status,
        symbol=monitor.symbol,
        market=monitor.market,
        plazo=monitor.plazo,
        currency=monitor.currency,
        stop_loss_enabled=monitor.stop_loss_enabled,
        take_profit_enabled=monitor.take_profit_enabled,
        stop_loss_price=monitor.stop_loss_price,
        take_profit_price=monitor.take_profit_price,
        updated_at=monitor.updated_at,
    )
