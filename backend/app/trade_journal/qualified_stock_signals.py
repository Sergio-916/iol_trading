"""Qualified stock signals snapshot storage (for frontend consumption)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
import json

import asyncpg

QUALIFIED_STOCK_SIGNALS_TABLE = "qualified_stock_signals"

_QUALIFIED_STOCK_SIGNALS_DDL = [
    f'''
    CREATE TABLE IF NOT EXISTS "{QUALIFIED_STOCK_SIGNALS_TABLE}" (
        symbol TEXT NOT NULL,
        market TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        currency TEXT NOT NULL,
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
]


@dataclass(frozen=True)
class QualifiedStockSignalSnapshot:
    symbol: str
    market: str
    timeframe: str
    currency: str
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
) -> tuple[int, int]:
    """
    Upsert qualified stock signals snapshot.
    Returns (upserted_count, removed_count).
    """
    keys: list[tuple[str, str, str, str]] = []
    upserted = 0

    for item in items:
        symbol = str(item.get("symbol", "")).strip()
        if not symbol:
            continue
        market = str(item.get("market", "")).strip()
        timeframe = str(item.get("timeframe", "")).strip()
        currency = str(item.get("currency", "")).strip()
        signal = str(item.get("signal", "none")).strip().lower()
        if signal not in ("buy", "sell", "none"):
            signal = "none"
        has_buy_signal = bool(item.get("has_buy_signal", False))
        has_sell_signal = bool(item.get("has_sell_signal", False))
        signal_date = _coerce_signal_date(item.get("signal_date"))
        last_close = item.get("last_close")
        stats_json = json.dumps(
            item.get("stats", {}),
            ensure_ascii=False,
            default=_json_default,
        )

        keys.append((symbol, market, timeframe, currency))

        await conn.execute(
            f'''
            INSERT INTO "{QUALIFIED_STOCK_SIGNALS_TABLE}" (
                symbol, market, timeframe, currency,
                signal, has_buy_signal, has_sell_signal,
                signal_date, last_close, stats, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::date, $9, $10::jsonb, now())
            ON CONFLICT (symbol, market, timeframe, currency) DO UPDATE SET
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
            timeframe,
            currency,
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
        if not keys:
            res = await conn.execute(f'DELETE FROM "{QUALIFIED_STOCK_SIGNALS_TABLE}"')
            try:
                removed = int(str(res).split()[-1])
            except Exception:
                removed = 0
        else:
            symbols = [k[0] for k in keys]
            markets = [k[1] for k in keys]
            timeframes = [k[2] for k in keys]
            currencies = [k[3] for k in keys]
            res = await conn.execute(
                f'''
                DELETE FROM "{QUALIFIED_STOCK_SIGNALS_TABLE}"
                WHERE (symbol, market, timeframe, currency) NOT IN (
                    SELECT * FROM UNNEST($1::text[], $2::text[], $3::text[], $4::text[])
                )
                ''',
                symbols,
                markets,
                timeframes,
                currencies,
            )
            try:
                removed = int(str(res).split()[-1])
            except Exception:
                removed = 0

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
) -> list[QualifiedStockSignalSnapshot]:
    """Load current qualified stock signals from the database."""
    rows = await conn.fetch(
        f'''
        SELECT
            symbol, market, timeframe, currency,
            signal, has_buy_signal, has_sell_signal,
            signal_date, last_close, stats, updated_at
        FROM "{QUALIFIED_STOCK_SIGNALS_TABLE}"
        ORDER BY
            CASE signal WHEN 'buy' THEN 0 WHEN 'sell' THEN 1 ELSE 2 END,
            symbol, market, timeframe, currency
        '''
    )
    return [
        QualifiedStockSignalSnapshot(
            symbol=row["symbol"],
            market=row["market"],
            timeframe=row["timeframe"],
            currency=row["currency"],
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
