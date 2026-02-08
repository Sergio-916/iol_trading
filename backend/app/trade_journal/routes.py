"""Trade journal endpoints (event sourcing)."""

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.db import get_connection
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
