"""Persistent linked orders monitor storage (DB-backed reconciler state)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import asyncpg

LINKED_ORDER_MONITORS_TABLE = "linked_order_monitors"

LinkedOrderMonitorStatus = Literal["scheduled", "monitoring", "completed", "timeout", "error"]
LinkedOrderPrimarySide = Literal["buy", "sell"]

_LINKED_ORDER_MONITORS_DDL = [
    f'''
    CREATE TABLE IF NOT EXISTS "{LINKED_ORDER_MONITORS_TABLE}" (
        id BIGSERIAL PRIMARY KEY,
        stream_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        market TEXT NOT NULL,
        plazo TEXT NOT NULL,
        currency TEXT NOT NULL,
        source TEXT NOT NULL,
        primary_side TEXT NOT NULL CHECK (primary_side IN ('buy', 'sell')),
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        id_fuente INTEGER NOT NULL DEFAULT 0,
        stop_loss_enabled BOOLEAN NOT NULL DEFAULT FALSE,
        take_profit_enabled BOOLEAN NOT NULL DEFAULT FALSE,
        stop_loss_price DOUBLE PRECISION,
        take_profit_price DOUBLE PRECISION,
        stop_loss_operation_id BIGINT,
        take_profit_operation_id BIGINT,
        triggered_operation_id BIGINT,
        status TEXT NOT NULL DEFAULT 'scheduled'
            CHECK (status IN ('scheduled', 'monitoring', 'completed', 'timeout', 'error')),
        next_check_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        timeout_at TIMESTAMPTZ,
        poll_seconds INTEGER NOT NULL DEFAULT 7 CHECK (poll_seconds > 0),
        delay_seconds INTEGER NOT NULL DEFAULT 5 CHECK (delay_seconds >= 0),
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        lock_owner TEXT,
        lock_until TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    ''',
    f'''
    CREATE INDEX IF NOT EXISTS linked_order_monitors_status_next_idx
        ON "{LINKED_ORDER_MONITORS_TABLE}" (status, next_check_at);
    ''',
    f'''
    CREATE INDEX IF NOT EXISTS linked_order_monitors_lock_until_idx
        ON "{LINKED_ORDER_MONITORS_TABLE}" (lock_until);
    ''',
]

_UNSET = object()


@dataclass(frozen=True)
class LinkedOrderMonitor:
    id: int
    stream_id: str
    symbol: str
    market: str
    plazo: str
    currency: str
    source: str
    primary_side: LinkedOrderPrimarySide
    quantity: int
    id_fuente: int
    stop_loss_enabled: bool
    take_profit_enabled: bool
    stop_loss_price: float | None
    take_profit_price: float | None
    stop_loss_operation_id: int | None
    take_profit_operation_id: int | None
    triggered_operation_id: int | None
    status: LinkedOrderMonitorStatus
    next_check_at: datetime
    timeout_at: datetime | None
    poll_seconds: int
    delay_seconds: int
    attempts: int
    last_error: str | None
    lock_owner: str | None
    lock_until: datetime | None
    created_at: datetime
    updated_at: datetime


def _from_row(row: asyncpg.Record) -> LinkedOrderMonitor:
    return LinkedOrderMonitor(
        id=int(row["id"]),
        stream_id=row["stream_id"],
        symbol=row["symbol"],
        market=row["market"],
        plazo=row["plazo"],
        currency=row["currency"],
        source=row["source"],
        primary_side=row["primary_side"],
        quantity=int(row["quantity"]),
        id_fuente=int(row["id_fuente"]),
        stop_loss_enabled=bool(row["stop_loss_enabled"]),
        take_profit_enabled=bool(row["take_profit_enabled"]),
        stop_loss_price=row["stop_loss_price"],
        take_profit_price=row["take_profit_price"],
        stop_loss_operation_id=row["stop_loss_operation_id"],
        take_profit_operation_id=row["take_profit_operation_id"],
        triggered_operation_id=row["triggered_operation_id"],
        status=row["status"],
        next_check_at=row["next_check_at"],
        timeout_at=row["timeout_at"],
        poll_seconds=int(row["poll_seconds"]),
        delay_seconds=int(row["delay_seconds"]),
        attempts=int(row["attempts"]),
        last_error=row["last_error"],
        lock_owner=row["lock_owner"],
        lock_until=row["lock_until"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def ensure_linked_order_monitors_schema(conn: asyncpg.Connection) -> None:
    """Create linked_order_monitors table and indexes if they do not exist."""
    for stmt in _LINKED_ORDER_MONITORS_DDL:
        await conn.execute(stmt)


async def schedule_linked_order_monitor(
    conn: asyncpg.Connection,
    *,
    stream_id: str,
    symbol: str,
    market: str,
    plazo: str,
    currency: str,
    source: str,
    primary_side: LinkedOrderPrimarySide,
    quantity: int,
    id_fuente: int,
    stop_loss_enabled: bool,
    take_profit_enabled: bool,
    stop_loss_price: float | None,
    take_profit_price: float | None,
    delay_seconds: int,
    poll_seconds: int,
    timeout_seconds: int,
) -> LinkedOrderMonitor:
    """Create persistent linked-order monitor record."""
    now = datetime.now(timezone.utc)
    next_check_at = now + timedelta(seconds=max(0, delay_seconds))
    timeout_at = now + timedelta(seconds=max(1, timeout_seconds))

    row = await conn.fetchrow(
        f'''
        INSERT INTO "{LINKED_ORDER_MONITORS_TABLE}" (
            stream_id, symbol, market, plazo, currency,
            source, primary_side, quantity, id_fuente,
            stop_loss_enabled, take_profit_enabled,
            stop_loss_price, take_profit_price,
            status, next_check_at, timeout_at,
            poll_seconds, delay_seconds
        )
        VALUES (
            $1, $2, $3, $4, $5,
            $6, $7, $8, $9,
            $10, $11,
            $12, $13,
            'scheduled', $14, $15,
            $16, $17
        )
        RETURNING *
        ''',
        stream_id,
        symbol,
        market,
        plazo,
        currency,
        source,
        primary_side,
        quantity,
        id_fuente,
        stop_loss_enabled,
        take_profit_enabled,
        stop_loss_price,
        take_profit_price,
        next_check_at,
        timeout_at,
        poll_seconds,
        delay_seconds,
    )
    if row is None:
        raise RuntimeError("Failed to schedule linked order monitor")
    return _from_row(row)


async def claim_due_linked_order_monitors(
    conn: asyncpg.Connection,
    *,
    owner: str,
    limit: int,
    lock_seconds: int = 120,
) -> list[LinkedOrderMonitor]:
    """
    Claim due monitor rows for processing.
    Uses lock columns and SKIP LOCKED to avoid duplicate processing.
    """
    rows = await conn.fetch(
        f'''
        WITH picked AS (
            SELECT id
            FROM "{LINKED_ORDER_MONITORS_TABLE}"
            WHERE status IN ('scheduled', 'monitoring')
              AND next_check_at <= now()
              AND (
                    lock_until IS NULL
                    OR lock_until < now()
                    OR lock_owner = $2
              )
            ORDER BY next_check_at, id
            LIMIT $1
            FOR UPDATE SKIP LOCKED
        )
        UPDATE "{LINKED_ORDER_MONITORS_TABLE}" m
        SET
            lock_owner = $2,
            lock_until = now() + make_interval(secs => $3::int),
            updated_at = now()
        FROM picked
        WHERE m.id = picked.id
        RETURNING m.*
        ''',
        max(1, limit),
        owner,
        max(10, lock_seconds),
    )
    return [_from_row(row) for row in rows]


async def update_linked_order_monitor(
    conn: asyncpg.Connection,
    monitor_id: int,
    *,
    status: LinkedOrderMonitorStatus | object = _UNSET,
    next_check_at: datetime | None | object = _UNSET,
    timeout_at: datetime | None | object = _UNSET,
    attempts: int | object = _UNSET,
    last_error: str | None | object = _UNSET,
    stop_loss_operation_id: int | None | object = _UNSET,
    take_profit_operation_id: int | None | object = _UNSET,
    triggered_operation_id: int | None | object = _UNSET,
    lock_owner: str | None | object = _UNSET,
    lock_until: datetime | None | object = _UNSET,
) -> None:
    """Update monitor row fields atomically."""
    fields: list[str] = []
    params: list[Any] = []
    idx = 1

    def add_field(column: str, value: Any) -> None:
        nonlocal idx
        fields.append(f'{column} = ${idx}')
        params.append(value)
        idx += 1

    if status is not _UNSET:
        add_field("status", status)
    if next_check_at is not _UNSET:
        add_field("next_check_at", next_check_at)
    if timeout_at is not _UNSET:
        add_field("timeout_at", timeout_at)
    if attempts is not _UNSET:
        add_field("attempts", attempts)
    if last_error is not _UNSET:
        add_field("last_error", last_error)
    if stop_loss_operation_id is not _UNSET:
        add_field("stop_loss_operation_id", stop_loss_operation_id)
    if take_profit_operation_id is not _UNSET:
        add_field("take_profit_operation_id", take_profit_operation_id)
    if triggered_operation_id is not _UNSET:
        add_field("triggered_operation_id", triggered_operation_id)
    if lock_owner is not _UNSET:
        add_field("lock_owner", lock_owner)
    if lock_until is not _UNSET:
        add_field("lock_until", lock_until)

    fields.append("updated_at = now()")

    params.append(monitor_id)
    await conn.execute(
        f'''
        UPDATE "{LINKED_ORDER_MONITORS_TABLE}"
        SET {", ".join(fields)}
        WHERE id = ${idx}
        ''',
        *params,
    )


async def load_active_linked_order_monitors(
    conn: asyncpg.Connection,
    *,
    limit: int = 500,
) -> list[LinkedOrderMonitor]:
    """Read currently active monitor rows (scheduled/monitoring)."""
    rows = await conn.fetch(
        f'''
        SELECT *
        FROM "{LINKED_ORDER_MONITORS_TABLE}"
        WHERE status IN ('scheduled', 'monitoring')
        ORDER BY next_check_at, id
        LIMIT $1
        ''',
        max(1, limit),
    )
    return [_from_row(row) for row in rows]
