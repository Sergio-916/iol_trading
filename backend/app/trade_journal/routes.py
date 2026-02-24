"""Trade journal endpoints (event sourcing)."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.db import get_connection
from app.schemas import TradeJournalOperationsResponse
from app.trade_journal.operations import load_trade_journal_operations
from app.trade_journal.repository import (
    ConcurrencyError,
    append_trade_event,
    load_trade_events,
)
from app.trade_journal.schemas import (
    TradeEventAppendRequest,
    TradeEventAppendResponse,
    TradeEventListResponse,
    TradeEventResponse,
)

router = APIRouter(tags=["trade_journal"])


@router.post(
    "/trade-journal/{stream_id}/events",
    response_model=TradeEventAppendResponse,
    status_code=status.HTTP_201_CREATED,
)
async def append_event(
    stream_id: str,
    body: TradeEventAppendRequest,
    conn=Depends(get_connection),
) -> TradeEventAppendResponse:
    """Append a new event to the trade journal stream."""
    try:
        stream_version = await append_trade_event(
            conn=conn,
            stream_id=stream_id,
            event_type=body.event_type,
            payload=body.payload,
            metadata=body.metadata,
            expected_version=body.expected_version,
        )
    except ConcurrencyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return TradeEventAppendResponse(stream_id=stream_id, stream_version=stream_version)


@router.get(
    "/trade-journal/{stream_id}/events",
    response_model=TradeEventListResponse,
)
async def list_events(
    stream_id: str,
    from_version: int = Query(1, ge=1),
    limit: int | None = Query(None, ge=1, le=1000),
    conn=Depends(get_connection),
) -> TradeEventListResponse:
    """List events from a trade stream."""
    events = await load_trade_events(
        conn=conn,
        stream_id=stream_id,
        from_version=from_version,
        limit=limit,
    )
    return TradeEventListResponse(
        stream_id=stream_id,
        from_version=from_version,
        events=[TradeEventResponse.from_event(event) for event in events],
        count=len(events),
    )


@router.get(
    "/stocks/trade-journal/operations",
    response_model=TradeJournalOperationsResponse,
)
async def list_trade_operations(
    market_scope: Literal["argentina", "eeuu"] | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=2000),
    lookback_days: int = Query(default=365, ge=1, le=3650),
    commission_rate: float = Query(default=0.006, ge=0, le=0.05),
    conn=Depends(get_connection),
) -> TradeJournalOperationsResponse:
    """List buy/sell operations with estimated commission and realized PnL."""
    data = await load_trade_journal_operations(
        conn,
        market_scope=market_scope,
        limit=limit,
        lookback_days=lookback_days,
        commission_rate=commission_rate,
    )
    return TradeJournalOperationsResponse(**data)
