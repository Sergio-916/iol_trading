"""Event-sourcing journal for trades (PostgreSQL)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
import json

import asyncpg

TRADE_EVENTS_TABLE = "trade_events"

_TRADE_EVENTS_DDL = [
    f'''
    CREATE TABLE IF NOT EXISTS "{TRADE_EVENTS_TABLE}" (
        id BIGSERIAL PRIMARY KEY,
        stream_id TEXT NOT NULL,
        stream_version INTEGER NOT NULL CHECK (stream_version > 0),
        event_type TEXT NOT NULL,
        event_time TIMESTAMPTZ NOT NULL DEFAULT now(),
        payload JSONB NOT NULL,
        metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb
    );
    ''',
    f'''
    CREATE UNIQUE INDEX IF NOT EXISTS trade_events_stream_version_uq
        ON "{TRADE_EVENTS_TABLE}" (stream_id, stream_version);
    ''',
    f'''
    CREATE INDEX IF NOT EXISTS trade_events_stream_time_idx
        ON "{TRADE_EVENTS_TABLE}" (stream_id, event_time);
    ''',
]


class ConcurrencyError(RuntimeError):
    """Raised when optimistic concurrency check fails while appending an event."""


@dataclass(frozen=True)
class TradeEvent:
    """Single event in the trade event stream."""

    id: int
    stream_id: str
    stream_version: int
    event_type: str
    event_time: datetime
    payload: dict[str, Any]
    metadata: dict[str, Any]


async def ensure_trade_journal_schema(conn: asyncpg.Connection) -> None:
    """Create trade_events table and indexes if they do not exist."""
    for stmt in _TRADE_EVENTS_DDL:
        await conn.execute(stmt)


async def append_trade_event(
    conn: asyncpg.Connection,
    stream_id: str,
    event_type: str,
    payload: dict[str, Any],
    metadata: dict[str, Any] | None = None,
    expected_version: int | None = None,
) -> int:
    """
    Append a new event to a trade stream and return the new stream version.

    If expected_version is provided, insertion succeeds only when the current
    max version equals expected_version (optimistic concurrency).
    """
    if expected_version is not None and expected_version < 0:
        raise ValueError("expected_version must be >= 0 or None")

    payload_json = json.dumps(payload, ensure_ascii=False)
    metadata_json = json.dumps(metadata or {}, ensure_ascii=False)

    query = f'''
    WITH current AS (
        SELECT COALESCE(MAX(stream_version), 0) AS v
        FROM "{TRADE_EVENTS_TABLE}"
        WHERE stream_id = $1
    ),
    inserted AS (
        INSERT INTO "{TRADE_EVENTS_TABLE}"
            (stream_id, stream_version, event_type, payload, metadata)
        SELECT $1, v + 1, $2, $3::jsonb, $4::jsonb
        FROM current
        WHERE ($5::int IS NULL OR v = $5)
        RETURNING stream_version
    )
    SELECT stream_version FROM inserted
    '''
    try:
        row = await conn.fetchrow(
            query,
            stream_id,
            event_type,
            payload_json,
            metadata_json,
            expected_version,
        )
    except asyncpg.exceptions.UniqueViolationError as exc:
        raise ConcurrencyError("Concurrent append detected; retry with new version") from exc

    if row is None:
        raise ConcurrencyError("Expected version does not match current stream version")
    return int(row["stream_version"])


async def load_trade_events(
    conn: asyncpg.Connection,
    stream_id: str,
    from_version: int = 1,
    limit: int | None = None,
) -> list[TradeEvent]:
    """Load trade events for a stream, ordered by version."""
    if from_version < 1:
        raise ValueError("from_version must be >= 1")

    base_query = f'''
    SELECT id, stream_id, stream_version, event_type, event_time, payload, metadata
    FROM "{TRADE_EVENTS_TABLE}"
    WHERE stream_id = $1 AND stream_version >= $2
    ORDER BY stream_version
    '''
    if limit is not None:
        base_query += " LIMIT $3"
        rows = await conn.fetch(base_query, stream_id, from_version, limit)
    else:
        rows = await conn.fetch(base_query, stream_id, from_version)

    return [
        TradeEvent(
            id=row["id"],
            stream_id=row["stream_id"],
            stream_version=row["stream_version"],
            event_type=row["event_type"],
            event_time=row["event_time"],
            payload=row["payload"],
            metadata=row["metadata"],
        )
        for row in rows
    ]
