"""Qualified stock signals snapshot storage (for frontend consumption)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
import json

import asyncpg

QUALIFIED_STOCK_SIGNALS_TABLE = "qualified_stock_signals"
MARKET_SCOPE_ARGENTINA = "argentina"
MARKET_SCOPE_EEUU = "eeuu"
_EEUU_MARKET_CODES = {"nyse", "nasdaq", "amex", "2", "3", "4"}

_QUALIFIED_STOCK_SIGNALS_DDL = [
    f'''
    CREATE TABLE IF NOT EXISTS "{QUALIFIED_STOCK_SIGNALS_TABLE}" (
        symbol TEXT NOT NULL,
        market TEXT NOT NULL,
        market_scope TEXT NOT NULL DEFAULT 'argentina' CHECK (market_scope IN ('argentina', 'eeuu')),
        timeframe TEXT NOT NULL,
        currency TEXT NOT NULL,
        signal_state TEXT NOT NULL DEFAULT 'none' CHECK (signal_state IN ('buy', 'sell', 'none')),
        signal_event TEXT NOT NULL DEFAULT 'none' CHECK (signal_event IN ('buy', 'sell', 'none')),
        signal TEXT NOT NULL CHECK (signal IN ('buy', 'sell', 'none')),
        has_buy_signal BOOLEAN NOT NULL DEFAULT FALSE,
        has_sell_signal BOOLEAN NOT NULL DEFAULT FALSE,
        signal_date DATE,
        last_close DOUBLE PRECISION,
        stats JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (symbol, market, timeframe, currency)
    );
    ''',
    f'''
    CREATE INDEX IF NOT EXISTS qualified_stock_signals_updated_idx
        ON "{QUALIFIED_STOCK_SIGNALS_TABLE}" (updated_at);
    ''',
    f'''
    ALTER TABLE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    ADD COLUMN IF NOT EXISTS signal_state TEXT;
    ''',
    f'''
    ALTER TABLE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    ADD COLUMN IF NOT EXISTS signal_event TEXT;
    ''',
    f'''
    ALTER TABLE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    ALTER COLUMN signal_state SET DEFAULT 'none';
    ''',
    f'''
    ALTER TABLE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    ALTER COLUMN signal_event SET DEFAULT 'none';
    ''',
    f'''
    ALTER TABLE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    ADD COLUMN IF NOT EXISTS market_scope TEXT;
    ''',
    f'''
    ALTER TABLE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    ALTER COLUMN market_scope SET DEFAULT 'argentina';
    ''',
    f'''
    UPDATE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    SET market_scope = CASE
        WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(market_scope, '')), '-', ''), '_', '')) IN ('eeuu', 'usa', 'us', 'unitedstates') THEN 'eeuu'
        WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(market_scope, '')), '-', ''), '_', '')) IN ('argentina', 'arg', 'ar') THEN 'argentina'
        WHEN LOWER(REPLACE(REPLACE(TRIM(COALESCE(market, '')), '-', ''), '_', '')) IN ('nyse', 'nasdaq', 'amex', '2', '3', '4') THEN 'eeuu'
        ELSE 'argentina'
    END
    WHERE market_scope IS NULL
       OR TRIM(market_scope) = ''
       OR LOWER(REPLACE(REPLACE(TRIM(COALESCE(market_scope, '')), '-', ''), '_', '')) NOT IN ('eeuu', 'usa', 'us', 'unitedstates', 'argentina', 'arg', 'ar');
    ''',
    f'''
    ALTER TABLE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    ALTER COLUMN market_scope SET NOT NULL;
    ''',
    f'''
    CREATE INDEX IF NOT EXISTS qualified_stock_signals_market_scope_idx
        ON "{QUALIFIED_STOCK_SIGNALS_TABLE}" (market_scope);
    ''',
    f'''
    UPDATE "{QUALIFIED_STOCK_SIGNALS_TABLE}"
    SET
        signal_state = COALESCE(signal_state, signal, 'none'),
        signal_event = COALESCE(signal_event, signal, 'none'),
        signal = COALESCE(signal, signal_event, 'none')
    WHERE signal_state IS NULL OR signal_event IS NULL OR signal IS NULL;
    ''',
]


@dataclass(frozen=True)
class QualifiedStockSignalSnapshot:
    symbol: str
    market: str
    market_scope: str
    timeframe: str
    currency: str
    signal_state: str
    signal_event: str
    signal: str
    has_buy_signal: bool
    has_sell_signal: bool
    signal_date: date | None
    last_close: float | None
    stats: dict[str, Any]
    updated_at: datetime


async def ensure_qualified_stock_signals_schema(conn: asyncpg.Connection) -> None:
    """Create qualified_stock_signals table and indexes if they do not exist."""
    for stmt in _QUALIFIED_STOCK_SIGNALS_DDL:
        await conn.execute(stmt)


async def upsert_qualified_stock_signals(
    conn: asyncpg.Connection,
    items: list[dict[str, Any]],
    *,
    clear_missing: bool = True,
    market_scope: str | None = None,
) -> tuple[int, int]:
    """
    Upsert qualified stock signals snapshot.
    Returns (upserted_count, removed_count).
    """
    default_scope = _normalize_market_scope(market_scope)
    if market_scope is not None and default_scope is None:
        raise ValueError(f"Unsupported market_scope: {market_scope!r}")

    keys: list[tuple[str, str, str, str, str]] = []
    upserted = 0

    for item in items:
        symbol = str(item.get("symbol", "")).strip()
        if not symbol:
            continue
        market = str(item.get("market", "")).strip()
        row_scope = _resolve_market_scope(item, market, default_scope=default_scope)
        timeframe = str(item.get("timeframe", "")).strip()
        currency = str(item.get("currency", "")).strip()
        signal_state = str(item.get("signal_state", item.get("signal", "none"))).strip().lower()
        if signal_state not in ("buy", "sell", "none"):
            signal_state = "none"
        signal_event = str(item.get("signal_event", item.get("signal", "none"))).strip().lower()
        if signal_event not in ("buy", "sell", "none"):
            signal_event = "none"
        signal = str(item.get("signal", signal_event)).strip().lower()
        if signal not in ("buy", "sell", "none"):
            signal = "none"
        has_buy_signal = bool(item.get("has_buy_signal", signal_event == "buy"))
        has_sell_signal = bool(item.get("has_sell_signal", signal_event == "sell"))
        signal_date = _coerce_signal_date(item.get("signal_date"))
        last_close = item.get("last_close")
        stats_json = json.dumps(
            item.get("stats", {}),
            ensure_ascii=False,
            default=_json_default,
        )

        keys.append((row_scope, symbol, market, timeframe, currency))

        await conn.execute(
            f'''
            INSERT INTO "{QUALIFIED_STOCK_SIGNALS_TABLE}" (
                symbol, market, market_scope, timeframe, currency,
                signal_state, signal_event, signal,
                has_buy_signal, has_sell_signal,
                signal_date, last_close, stats, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::date, $12, $13::jsonb, now())
            ON CONFLICT (symbol, market, timeframe, currency) DO UPDATE SET
                market_scope = EXCLUDED.market_scope,
                signal_state = EXCLUDED.signal_state,
                signal_event = EXCLUDED.signal_event,
                signal = EXCLUDED.signal,
                has_buy_signal = EXCLUDED.has_buy_signal,
                has_sell_signal = EXCLUDED.has_sell_signal,
                signal_date = EXCLUDED.signal_date,
                last_close = EXCLUDED.last_close,
                stats = EXCLUDED.stats,
                updated_at = now()
            ''',
            symbol,
            market,
            row_scope,
            timeframe,
            currency,
            signal_state,
            signal_event,
            signal,
            has_buy_signal,
            has_sell_signal,
            signal_date,
            float(last_close) if last_close is not None else None,
            stats_json,
        )
        upserted += 1

    removed = 0
    if clear_missing:
        scopes_to_clear = [default_scope] if default_scope is not None else sorted({k[0] for k in keys})
        for scope in scopes_to_clear:
            scope_keys = [k for k in keys if k[0] == scope]
            if not scope_keys:
                res = await conn.execute(
                    f'''
                    DELETE FROM "{QUALIFIED_STOCK_SIGNALS_TABLE}"
                    WHERE market_scope = $1
                    ''',
                    scope,
                )
                try:
                    removed += int(str(res).split()[-1])
                except Exception:
                    pass
                continue

            symbols = [k[1] for k in scope_keys]
            markets = [k[2] for k in scope_keys]
            timeframes = [k[3] for k in scope_keys]
            currencies = [k[4] for k in scope_keys]
            res = await conn.execute(
                f'''
                DELETE FROM "{QUALIFIED_STOCK_SIGNALS_TABLE}"
                WHERE market_scope = $1
                  AND (symbol, market, timeframe, currency) NOT IN (
                      SELECT * FROM UNNEST($2::text[], $3::text[], $4::text[], $5::text[])
                  )
                ''',
                scope,
                symbols,
                markets,
                timeframes,
                currencies,
            )
            try:
                removed += int(str(res).split()[-1])
            except Exception:
                pass

    return upserted, removed


def _json_default(value: Any) -> str:
    """Fallback JSON serializer for non-primitive values (e.g. pandas.Timestamp)."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()  # type: ignore[no-any-return]
        except Exception:
            pass
    return str(value)


def _coerce_signal_date(value: Any) -> date | None:
    """Convert incoming signal_date to python date for asyncpg DATE binding."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, "to_pydatetime"):
        try:
            dt = value.to_pydatetime()
            if isinstance(dt, datetime):
                return dt.date()
            if isinstance(dt, date):
                return dt
        except Exception:
            pass
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            if len(raw) >= 10:
                return date.fromisoformat(raw[:10])
            return date.fromisoformat(raw)
        except ValueError:
            try:
                normalized = raw.replace("Z", "+00:00")
                return datetime.fromisoformat(normalized).date()
            except ValueError:
                return None
    return None


async def load_qualified_stock_signals(
    conn: asyncpg.Connection,
    *,
    market_scope: str | None = None,
) -> list[QualifiedStockSignalSnapshot]:
    """Load current qualified stock signals from the database."""
    normalized_scope = _normalize_market_scope(market_scope)
    if market_scope is not None and normalized_scope is None:
        raise ValueError(f"Unsupported market_scope: {market_scope!r}")

    where_clause = ""
    params: list[Any] = []
    if normalized_scope is not None:
        where_clause = "WHERE market_scope = $1"
        params.append(normalized_scope)

    rows = await conn.fetch(
        f'''
        SELECT
            symbol, market, market_scope, timeframe, currency,
            COALESCE(signal_state, signal, 'none') AS signal_state,
            COALESCE(signal_event, signal, 'none') AS signal_event,
            signal, has_buy_signal, has_sell_signal,
            signal_date, last_close, stats, updated_at
        FROM "{QUALIFIED_STOCK_SIGNALS_TABLE}"
        {where_clause}
        ORDER BY
            CASE COALESCE(signal_event, signal, 'none') WHEN 'buy' THEN 0 WHEN 'sell' THEN 1 ELSE 2 END,
            CASE COALESCE(signal_state, signal, 'none') WHEN 'buy' THEN 0 WHEN 'sell' THEN 1 ELSE 2 END,
            symbol, market, timeframe, currency
        ''',
        *params,
    )
    return [
        QualifiedStockSignalSnapshot(
            symbol=row["symbol"],
            market=row["market"],
            market_scope=row["market_scope"] or MARKET_SCOPE_ARGENTINA,
            timeframe=row["timeframe"],
            currency=row["currency"],
            signal_state=row["signal_state"],
            signal_event=row["signal_event"],
            signal=row["signal"],
            has_buy_signal=row["has_buy_signal"],
            has_sell_signal=row["has_sell_signal"],
            signal_date=row["signal_date"],
            last_close=row["last_close"],
            stats=_coerce_stats(row["stats"]),
            updated_at=row["updated_at"],
        )
        for row in rows
    ]


def _coerce_stats(value: Any) -> dict[str, Any]:
    """Ensure stats is always a dict for API response serialization."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
            if isinstance(decoded, dict):
                return decoded
        except json.JSONDecodeError:
            return {}
    return {}


def _normalize_market_scope(value: str | None) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().lower().replace("-", "_")
    if raw in {"argentina", "arg", "ar"}:
        return MARKET_SCOPE_ARGENTINA
    if raw in {"eeuu", "usa", "us", "united_states", "unitedstates"}:
        return MARKET_SCOPE_EEUU
    return None


def _infer_market_scope_from_market(market: str) -> str:
    normalized_market = (
        str(market or "")
        .strip()
        .lower()
        .replace("_", "")
        .replace("-", "")
    )
    if normalized_market in _EEUU_MARKET_CODES:
        return MARKET_SCOPE_EEUU
    return MARKET_SCOPE_ARGENTINA


def _resolve_market_scope(
    item: dict[str, Any],
    market: str,
    *,
    default_scope: str | None,
) -> str:
    explicit_scope = _normalize_market_scope(item.get("market_scope"))
    if explicit_scope is not None:
        return explicit_scope
    if default_scope is not None:
        return default_scope
    return _infer_market_scope_from_market(market)
