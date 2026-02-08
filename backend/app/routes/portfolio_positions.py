"""Portfolio positions endpoints (DB snapshot + sync)."""

import logging

from fastapi import APIRouter, Depends, status

from app.db import get_connection
from app.deps import get_iol_client
from app.iol_client import IOLClient
from app.trade_journal.available_funds import refresh_available_funds_snapshot
from app.trade_journal.portfolio_positions import (
    ensure_portfolio_positions_schema,
    load_portfolio_positions,
    upsert_portfolio_positions,
)
from app.schemas import PortfolioPositionsResponse, PortfolioPositionResponse, PortfolioSyncResponse

router = APIRouter(tags=["portfolio_positions"])
logger = logging.getLogger(__name__)


@router.get("/portfolio/positions", response_model=PortfolioPositionsResponse)
@router.get("/stocks/portfolio/positions", response_model=PortfolioPositionsResponse)
async def list_positions(
    conn=Depends(get_connection),
) -> PortfolioPositionsResponse:
    """Return current portfolio positions from DB."""
    positions = await load_portfolio_positions(conn)
    return PortfolioPositionsResponse(
        count=len(positions),
        positions=[PortfolioPositionResponse.from_row(p) for p in positions],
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
    portfolio = await iol_client.get_portafolio()
    upserted, removed = await upsert_portfolio_positions(conn, portfolio, clear_missing=True)
    try:
        await refresh_available_funds_snapshot(
            conn,
            iol_client,
            source="portfolio/positions/sync",
        )
    except Exception:
        logger.exception("Failed to refresh available funds snapshot after portfolio sync")
    return PortfolioSyncResponse(upserted=upserted, removed=removed)
