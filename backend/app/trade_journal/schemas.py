"""Pydantic schemas for trade journal API."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TradeEventAppendRequest(BaseModel):
    """Append an event to a trade stream."""

    event_type: str = Field(..., description="Event name, e.g. TradeOpened")
    payload: dict[str, Any] = Field(default_factory=dict, description="Event data")
    metadata: dict[str, Any] | None = Field(default=None, description="Optional metadata")
    expected_version: int | None = Field(
        default=None,
        ge=0,
        description="Optimistic concurrency check against current stream version",
    )


class TradeEventAppendResponse(BaseModel):
    """Append result: new stream version."""

    stream_id: str
    stream_version: int


class TradeEventResponse(BaseModel):
    """Single event in the trade stream."""

    id: int
    stream_id: str
    stream_version: int
    event_type: str
    event_time: datetime
    payload: dict[str, Any]
    metadata: dict[str, Any]

    @classmethod
    def from_event(cls, event) -> "TradeEventResponse":
        return cls(
            id=event.id,
            stream_id=event.stream_id,
            stream_version=event.stream_version,
            event_type=event.event_type,
            event_time=event.event_time,
            payload=event.payload,
            metadata=event.metadata,
        )


class TradeEventListResponse(BaseModel):
    """Event list response."""

    stream_id: str
    from_version: int
    count: int
    events: list[TradeEventResponse] = Field(default_factory=list)
