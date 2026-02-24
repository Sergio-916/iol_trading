"""Persistent linked orders monitor storage (DB-backed reconciler state)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Literal

import asyncpg

LINKED_ORDER_MONITORS_TABLE = "linked_order_monitors"
_STATUS_CHECK_CONSTRAINT = "linked_order_monitors_status_check"
_EEUU_MARKET_CODES = ("nyse", "nasdaq", "amex", "2", "3", "4")

LinkedOrderMonitorStatus = Literal["scheduled", "monitoring", "completed", "timeout", "error"]
LinkedOrderPrimarySide = Literal["buy", "sell"]

_CREATE_TABLE_SQL = f'''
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
'''

_INDEX_STATEMENTS = (
    f'''
    CREATE INDEX IF NOT EXISTS linked_order_monitors_status_next_idx
        ON "{LINKED_ORDER_MONITORS_TABLE}" (status, next_check_at);
    ''',
    f'''
    CREATE INDEX IF NOT EXISTS linked_order_monitors_lock_until_idx
        ON "{LINKED_ORDER_MONITORS_TABLE}" (lock_until);
    ''',
)

_LEGACY_COLUMNS: dict[str, str] = {
    "source": "TEXT",
    "primary_side": "TEXT",
    "quantity": "INTEGER",
    "id_fuente": "INTEGER",
    "stop_loss_enabled": "BOOLEAN",
    "take_profit_enabled": "BOOLEAN",
    "stop_loss_price": "DOUBLE PRECISION",
    "take_profit_price": "DOUBLE PRECISION",
    "stop_loss_operation_id": "BIGINT",
    "take_profit_operation_id": "BIGINT",
    "triggered_operation_id": "BIGINT",
    "status": "TEXT",
    "next_check_at": "TIMESTAMPTZ",
    "timeout_at": "TIMESTAMPTZ",
    "poll_seconds": "INTEGER",
    "delay_seconds": "INTEGER",
    "attempts": "INTEGER",
    "last_error": "TEXT",
    "lock_owner": "TEXT",
    "lock_until": "TIMESTAMPTZ",
    "created_at": "TIMESTAMPTZ",
    "updated_at": "TIMESTAMPTZ",
}

_COLUMN_DEFAULTS: dict[str, str] = {
    "source": "'unknown'",
    "primary_side": "'buy'",
    "quantity": "1",
    "id_fuente": "0",
    "stop_loss_enabled": "FALSE",
    "take_profit_enabled": "FALSE",
    "status": "'scheduled'",
    "next_check_at": "now()",
    "poll_seconds": "7",
    "delay_seconds": "5",
    "attempts": "0",
    "created_at": "now()",
    "updated_at": "now()",
}

_UNSET = object()
logger = logging.getLogger(__name__)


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
    for stmt in _build_schema_statements():
        await conn.execute(stmt)


def _build_schema_statements() -> list[str]:
    statements: list[str] = [_CREATE_TABLE_SQL, *_INDEX_STATEMENTS]

    for column, column_type in _LEGACY_COLUMNS.items():
        statements.append(
            f'''
            ALTER TABLE "{LINKED_ORDER_MONITORS_TABLE}"
            ADD COLUMN IF NOT EXISTS {column} {column_type};
            '''
        )

    set_clause = ",\n        ".join(
        f"{column} = COALESCE({column}, {default_value})"
        for column, default_value in _COLUMN_DEFAULTS.items()
    )
    where_clause = "\n        OR ".join(f"{column} IS NULL" for column in _COLUMN_DEFAULTS)
    statements.append(
        f'''
        UPDATE "{LINKED_ORDER_MONITORS_TABLE}"
        SET
            {set_clause}
        WHERE
            {where_clause};
        '''
    )

    for column, default_value in _COLUMN_DEFAULTS.items():
        statements.append(
            f'''
            ALTER TABLE "{LINKED_ORDER_MONITORS_TABLE}"
            ALTER COLUMN {column} SET DEFAULT {default_value};
            '''
        )
        statements.append(
            f'''
            ALTER TABLE "{LINKED_ORDER_MONITORS_TABLE}"
            ALTER COLUMN {column} SET NOT NULL;
            '''
        )

    statements.append(
        f'''
        DO $$
        DECLARE
            c RECORD;
        BEGIN
            FOR c IN
                SELECT conname
                FROM pg_constraint
                WHERE conrelid = '"{LINKED_ORDER_MONITORS_TABLE}"'::regclass
                  AND contype = 'c'
                  AND pg_get_constraintdef(oid) ILIKE '%status%'
            LOOP
                EXECUTE format(
                    'ALTER TABLE "{LINKED_ORDER_MONITORS_TABLE}" DROP CONSTRAINT %I',
                    c.conname
                );
            END LOOP;

            BEGIN
                EXECUTE '
                    ALTER TABLE "{LINKED_ORDER_MONITORS_TABLE}"
                    ADD CONSTRAINT {_STATUS_CHECK_CONSTRAINT}
                    CHECK (status IN (''scheduled'', ''monitoring'', ''completed'', ''timeout'', ''error''))
                ';
            EXCEPTION
                WHEN duplicate_object THEN
                    NULL;
            END;
        END $$;
        '''
    )
    return statements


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
    Uses lock columns and atomic UPDATE claim to avoid duplicate processing.
    """
    base_limit = max(1, limit)
    lock_ttl = max(10, lock_seconds)
    scan_limit = max(base_limit * 8, 64)
    pick_query = f'''
    SELECT id
    FROM "{LINKED_ORDER_MONITORS_TABLE}"
    WHERE status IN ('scheduled', 'monitoring')
      AND next_check_at <= now()
    ORDER BY next_check_at, id
    LIMIT $1
    '''
    claim_query = f'''
    WITH claimed AS (
        UPDATE "{LINKED_ORDER_MONITORS_TABLE}" m
        SET
            lock_owner = $2,
            lock_until = now() + ($3::int * interval '1 second'),
            updated_at = now()
        WHERE m.id = ANY($1::bigint[])
          AND m.status IN ('scheduled', 'monitoring')
          AND (
                m.lock_until IS NULL
                OR m.lock_until < now()
                OR m.lock_owner = $2
          )
        RETURNING m.*
    )
    SELECT *
    FROM claimed
    ORDER BY next_check_at, id
    LIMIT $4
    '''

    async def _claim_rows() -> list[asyncpg.Record]:
        candidate_rows = await conn.fetch(
            pick_query,
            scan_limit,
        )
        candidate_ids = [int(row["id"]) for row in candidate_rows]
        if not candidate_ids:
            return []
        return await conn.fetch(
            claim_query,
            candidate_ids,
            owner,
            lock_ttl,
            base_limit,
        )

    try:
        rows = await _claim_rows()
    except asyncpg.UndefinedColumnError:
        # Auto-heal old schema revisions that miss lock/status columns.
        await ensure_linked_order_monitors_schema(conn)
        rows = await _claim_rows()
    except (TimeoutError, asyncio.TimeoutError, asyncpg.exceptions.QueryCanceledError):
        logger.warning(
            "claim_due_linked_order_monitors timed out; owner=%s limit=%s scan_limit=%s",
            owner,
            base_limit,
            scan_limit,
        )
        return []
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


async def update_active_linked_order_monitor_limits(
    conn: asyncpg.Connection,
    *,
    symbol: str,
    market: str,
    plazo: str,
    currency: str,
    stop_loss_enabled: bool,
    take_profit_enabled: bool,
    stop_loss_price: float | None,
    take_profit_price: float | None,
) -> LinkedOrderMonitor | None:
    """
    Update latest active (scheduled/monitoring) monitor limits for a position key.
    If both limits are disabled, monitor is marked completed and will stop processing.
    """
    row = await conn.fetchrow(
        f'''
        WITH picked AS (
            SELECT id, status
            FROM "{LINKED_ORDER_MONITORS_TABLE}"
            WHERE UPPER(symbol) = UPPER($1)
              AND LOWER(market) = LOWER($2)
              AND LOWER(plazo) = LOWER($3)
              AND UPPER(currency) = UPPER($4)
              AND status IN ('scheduled', 'monitoring')
            ORDER BY
                CASE status WHEN 'monitoring' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,
                updated_at DESC,
                id DESC
            LIMIT 1
            FOR UPDATE
        )
        UPDATE "{LINKED_ORDER_MONITORS_TABLE}" AS m
        SET
            stop_loss_enabled = $5,
            take_profit_enabled = $6,
            stop_loss_price = CASE WHEN $5 THEN $7 ELSE NULL END,
            take_profit_price = CASE WHEN $6 THEN $8 ELSE NULL END,
            status = CASE
                WHEN NOT $5 AND NOT $6 THEN 'completed'
                WHEN (SELECT status FROM picked) = 'monitoring' THEN 'monitoring'
                ELSE 'scheduled'
            END,
            next_check_at = now(),
            last_error = NULL,
            lock_owner = NULL,
            lock_until = NULL,
            updated_at = now()
        FROM picked
        WHERE m.id = picked.id
        RETURNING m.*
        ''',
        symbol,
        market,
        plazo,
        currency,
        stop_loss_enabled,
        take_profit_enabled,
        stop_loss_price,
        take_profit_price,
    )
    return _from_row(row) if row is not None else None


def _normalize_market_scope(value: str | None) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().lower().replace("-", "_")
    if raw in {"argentina", "arg", "ar"}:
        return "argentina"
    if raw in {"eeuu", "usa", "us", "united_states", "unitedstates"}:
        return "eeuu"
    return None


async def reactivate_timed_out_linked_order_monitors_for_open_positions(
    conn: asyncpg.Connection,
    *,
    limit: int = 50,
    market_scope: str | None = None,
) -> list[LinkedOrderMonitor]:
    """
    Reactivate timed-out monitors when matching position is still open in portfolio_positions.
    This self-heals monitors that timed out while the position remained open.
    """
    normalized_scope = _normalize_market_scope(market_scope)
    if market_scope is not None and normalized_scope is None:
        raise ValueError(f"Unsupported market_scope: {market_scope!r}")

    scope_clause = ""
    params: list[Any] = [max(1, limit)]
    if normalized_scope == "eeuu":
        scope_clause = "AND p.market_norm = ANY($2::text[])"
        params.append(list(_EEUU_MARKET_CODES))
    elif normalized_scope == "argentina":
        scope_clause = "AND p.market_norm <> ALL($2::text[])"
        params.append(list(_EEUU_MARKET_CODES))

    rows = await conn.fetch(
        f'''
        WITH portfolio AS (
            SELECT
                UPPER(symbol) AS symbol_key,
                LOWER(REPLACE(REPLACE(TRIM(COALESCE(market, '')), '-', ''), '_', '')) AS market_norm,
                LOWER(REPLACE(REPLACE(TRIM(COALESCE(plazo, '')), '-', ''), '_', '')) AS plazo_norm,
                CASE
                    WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(currency, '')), '-', ''), '_', ''))
                        IN ('ars', 'pesoargentino', 'pesosargentinos', 'peso') THEN 'ARS'
                    WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(currency, '')), '-', ''), '_', ''))
                        IN ('usd', 'dolarestadounidense', 'dolaresestadounidenses', 'usdolars') THEN 'USD'
                    ELSE UPPER(TRIM(COALESCE(currency, '')))
                END AS currency_norm
            FROM "portfolio_positions"
            WHERE quantity > 0
        ),
        candidate AS (
            SELECT
                m.id,
                GREATEST(
                    300,
                    LEAST(
                        21600,
                        COALESCE(EXTRACT(EPOCH FROM (m.timeout_at - m.created_at))::int, 600)
                    )
                ) AS timeout_window_seconds
            FROM "{LINKED_ORDER_MONITORS_TABLE}" m
            JOIN portfolio p
              ON UPPER(m.symbol) = p.symbol_key
             AND LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.market, '')), '-', ''), '_', '')) = p.market_norm
             AND LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.plazo, '')), '-', ''), '_', '')) = p.plazo_norm
             AND CASE
                    WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.currency, '')), '-', ''), '_', ''))
                        IN ('ars', 'pesoargentino', 'pesosargentinos', 'peso') THEN 'ARS'
                    WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.currency, '')), '-', ''), '_', ''))
                        IN ('usd', 'dolarestadounidense', 'dolaresestadounidenses', 'usdolars') THEN 'USD'
                    ELSE UPPER(TRIM(COALESCE(m.currency, '')))
                 END = p.currency_norm
            WHERE m.status = 'timeout'
              AND (m.stop_loss_enabled OR m.take_profit_enabled)
              {scope_clause}
              AND NOT EXISTS (
                    SELECT 1
                    FROM "{LINKED_ORDER_MONITORS_TABLE}" a
                    WHERE a.id <> m.id
                      AND a.status IN ('scheduled', 'monitoring')
                      AND UPPER(a.symbol) = UPPER(m.symbol)
                      AND LOWER(REPLACE(REPLACE(TRIM(COALESCE(a.market, '')), '-', ''), '_', ''))
                            = LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.market, '')), '-', ''), '_', ''))
                      AND LOWER(REPLACE(REPLACE(TRIM(COALESCE(a.plazo, '')), '-', ''), '_', ''))
                            = LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.plazo, '')), '-', ''), '_', ''))
                      AND CASE
                            WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(a.currency, '')), '-', ''), '_', ''))
                                IN ('ars', 'pesoargentino', 'pesosargentinos', 'peso') THEN 'ARS'
                            WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(a.currency, '')), '-', ''), '_', ''))
                                IN ('usd', 'dolarestadounidense', 'dolaresestadounidenses', 'usdolars') THEN 'USD'
                            ELSE UPPER(TRIM(COALESCE(a.currency, '')))
                          END
                            = CASE
                                WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.currency, '')), '-', ''), '_', ''))
                                    IN ('ars', 'pesoargentino', 'pesosargentinos', 'peso') THEN 'ARS'
                                WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(m.currency, '')), '-', ''), '_', ''))
                                    IN ('usd', 'dolarestadounidense', 'dolaresestadounidenses', 'usdolars') THEN 'USD'
                                ELSE UPPER(TRIM(COALESCE(m.currency, '')))
                              END
              )
            ORDER BY m.updated_at DESC, m.id DESC
            LIMIT $1
        ),
        updated AS (
            UPDATE "{LINKED_ORDER_MONITORS_TABLE}" m
            SET
                status = 'scheduled',
                next_check_at = now(),
                timeout_at = now() + (candidate.timeout_window_seconds * interval '1 second'),
                attempts = 0,
                last_error = NULL,
                lock_owner = NULL,
                lock_until = NULL,
                updated_at = now()
            FROM candidate
            WHERE m.id = candidate.id
            RETURNING m.*
        )
        SELECT *
        FROM updated
        ORDER BY id
        ''',
        *params,
    )
    return [_from_row(row) for row in rows]
