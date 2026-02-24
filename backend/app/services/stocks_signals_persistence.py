"""Persistence service for qualified stock signals snapshot."""

import asyncio
from pathlib import Path
from typing import Any

from app.config import load_settings
from app.db import connect
from app.services.stocks_signals_service import QualifiedStockSignal
from app.trade_journal import (
    ensure_qualified_stock_signals_schema,
    upsert_qualified_stock_signals,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _signal_to_record(item: QualifiedStockSignal) -> dict[str, Any]:
    return {
        "symbol": item.symbol,
        "market": item.market,
        "timeframe": item.timeframe,
        "currency": item.currency,
        "signal_state": item.signal_state,
        "signal_event": item.signal_event,
        "signal": item.signal,
        "has_buy_signal": item.has_buy_signal,
        "has_sell_signal": item.has_sell_signal,
        "signal_date": item.signal_date,
        "last_close": item.last_close,
        "stats": item.stats,
    }


async def _persist_qualified_stock_signals_async(
    items: list[QualifiedStockSignal],
    *,
    market_scope: str | None = None,
) -> tuple[int, int]:
    settings = load_settings(project_root=_PROJECT_ROOT)
    conn = await connect(settings)
    try:
        await ensure_qualified_stock_signals_schema(conn)
        return await upsert_qualified_stock_signals(
            conn,
            [_signal_to_record(item) for item in items],
            clear_missing=True,
            market_scope=market_scope,
        )
    finally:
        await conn.close()


def persist_qualified_stock_signals(
    items: list[QualifiedStockSignal],
    *,
    market_scope: str | None = None,
) -> tuple[int, int]:
    """Persist qualified signals snapshot to DB table."""
    try:
        return asyncio.run(_persist_qualified_stock_signals_async(items, market_scope=market_scope))
    except Exception as exc:
        print(f"Failed to persist qualified signals snapshot: {exc}")
        return 0, 0
