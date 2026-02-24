"""Signal computation service for qualified stock tickers."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import asyncpg

from app.config import load_settings
from app.db import connect
from app.model import BacktestResult, Ticker
from app.signal_prep.backtest import backtest
from app.services.stocks_qualification_service import collect_qualified_backtests
from app.signal_prep.data_loader import load_ohlcv_stock
from app.signal_prep.pipeline import (
    SignalDirection,
    apply_signal_pipeline,
    detect_signal_state_and_event,
    resolve_signal_pipeline_params,
)
from app.services.stocks_helpers import signals_to_upsert_rows
from app.trade_journal import (
    ensure_qualified_stock_signals_schema,
    upsert_qualified_stock_signals,
)
from app.utils import config

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
US_TICKERS_TABLE = "tickers-eeuu"


@dataclass(frozen=True)
class QualifiedStockSignal:
    symbol: str
    market: str
    timeframe: str
    currency: str
    signal_state: SignalDirection
    signal_event: SignalDirection
    # Backward-compatible alias (equals signal_event).
    signal: SignalDirection
    has_buy_signal: bool
    has_sell_signal: bool
    signal_date: str | None
    last_close: float | None
    stats: dict


@dataclass(frozen=True)
class QualifiedSignalsSyncResult:
    items: list[QualifiedStockSignal]
    processed: int
    skipped_empty: int
    upserted: int
    removed: int


def build_qualified_stock_signals(qualified: list[BacktestResult]) -> list[QualifiedStockSignal]:
    """Build signal snapshot for already qualified backtest results."""
    result: list[QualifiedStockSignal] = []
    params = resolve_signal_pipeline_params(config.signal, crypto=False)

    for item in qualified:
        ticker = item.ticker
        df = load_ohlcv_stock(ticker.symbol, ticker.market, ticker.timeframe)
        if df is None or df.empty:
            signal_state, signal_event, signal_date, last_close = "none", "none", None, None
        else:
            df_signals = apply_signal_pipeline(df, params)
            signal_state, signal_event, signal_date, last_close = detect_signal_state_and_event(
                df_signals,
                params=params,
            )

        result.append(
            QualifiedStockSignal(
                symbol=ticker.symbol,
                market=ticker.market,
                timeframe=ticker.timeframe,
                currency=ticker.currency,
                signal_state=signal_state,
                signal_event=signal_event,
                signal=signal_event,
                has_buy_signal=signal_event == "buy",
                has_sell_signal=signal_event == "sell",
                signal_date=signal_date,
                last_close=last_close,
                stats=item.stats,
            )
        )

    return result


def collect_qualified_stock_signals() -> tuple[list[QualifiedStockSignal], int, int]:
    """
    Build qualified stocks snapshot with current buy/sell/none signal.
    Signal logic follows app.main_stocks pipeline used by live mode.
    """
    qualified, processed, skipped_empty = collect_qualified_backtests()
    result = build_qualified_stock_signals(qualified)
    return result, processed, skipped_empty


async def _load_us_tickers_with_ohlcv(
    *,
    limit: int | None = None,
    sp500_only: bool = False,
) -> list[Ticker]:
    """Load US tickers with existing daily OHLCV rows from tickers-eeuu."""
    settings = load_settings(project_root=_PROJECT_ROOT)
    timeframe = getattr(config, "timeframe", "1d")
    conn = await connect(settings)
    try:
        limit_clause = "LIMIT $1" if limit is not None else ""
        sp500_clause = "AND COALESCE(t.sp500, FALSE) = TRUE" if sp500_only else ""
        query_with_currency = f'''
            SELECT
                t.symbol,
                COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE') AS market,
                COALESCE(NULLIF(TRIM(t.currency), ''), 'USD') AS currency
            FROM "{US_TICKERS_TABLE}" t
            WHERE EXISTS (
                SELECT 1
                FROM "ohlcv" o
                WHERE o.symbol = t.symbol
                  AND o.market = COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE')
                  AND o.timeframe = 'daily'
            )
            {sp500_clause}
            ORDER BY t.symbol
            {limit_clause}
        '''
        query_without_currency = f'''
            SELECT
                t.symbol,
                COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE') AS market
            FROM "{US_TICKERS_TABLE}" t
            WHERE EXISTS (
                SELECT 1
                FROM "ohlcv" o
                WHERE o.symbol = t.symbol
                  AND o.market = COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE')
                  AND o.timeframe = 'daily'
            )
            {sp500_clause}
            ORDER BY t.symbol
            {limit_clause}
        '''
        try:
            rows = (
                await conn.fetch(query_with_currency, limit)
                if limit is not None
                else await conn.fetch(query_with_currency)
            )
        except asyncpg.UndefinedColumnError:
            rows = (
                await conn.fetch(query_without_currency, limit)
                if limit is not None
                else await conn.fetch(query_without_currency)
            )
    finally:
        await conn.close()

    return [
        Ticker(
            symbol=str(row["symbol"]).strip().upper(),
            market=str(row["market"]).strip(),
            timeframe=str(timeframe),
            currency=str(row.get("currency") or "USD").strip().upper(),
        )
        for row in rows
        if str(row["symbol"]).strip()
    ]


def collect_qualified_stock_signals_eeuu(
    *,
    limit: int | None = None,
    sp500_only: bool = False,
) -> tuple[list[QualifiedStockSignal], int, int]:
    """
    Build qualified stocks snapshot for US market from tickers-eeuu.
    Returns (signals, processed_count, skipped_empty_count).
    """
    us_tickers = asyncio.run(_load_us_tickers_with_ohlcv(limit=limit, sp500_only=sp500_only))
    if not us_tickers:
        return [], 0, 0

    qualified: list[BacktestResult] = []
    processed = 0
    skipped_empty = 0

    for ticker in us_tickers:
        df = load_ohlcv_stock(ticker.symbol, ticker.market, ticker.timeframe)
        if df is None or df.empty:
            skipped_empty += 1
            continue
        processed += 1
        result = backtest(df, ticker=ticker)
        if result:
            qualified.append(result)

    signals = build_qualified_stock_signals(qualified)
    return signals, processed, skipped_empty


async def sync_qualified_signals_snapshot(
    *,
    market_scope: Literal["argentina", "eeuu"],
    conn: asyncpg.Connection | None = None,
    limit: int | None = None,
    sp500_only: bool = False,
) -> QualifiedSignalsSyncResult:
    """
    Recalculate + persist qualified signals snapshot in one place.
    Used by both API endpoints and CLI scripts to avoid logic drift.
    """
    if market_scope == "eeuu":
        items, processed, skipped_empty = await asyncio.to_thread(
            lambda: collect_qualified_stock_signals_eeuu(
                limit=limit if (limit is None or limit > 0) else None,
                sp500_only=sp500_only,
            )
        )
    else:
        items, processed, skipped_empty = await asyncio.to_thread(collect_qualified_stock_signals)

    own_conn = False
    db_conn = conn
    if db_conn is None:
        settings = load_settings(project_root=_PROJECT_ROOT)
        db_conn = await connect(settings)
        own_conn = True

    try:
        await ensure_qualified_stock_signals_schema(db_conn)
        upserted, removed = await upsert_qualified_stock_signals(
            db_conn,
            signals_to_upsert_rows(items),
            clear_missing=True,
            market_scope=market_scope,
        )
    finally:
        if own_conn:
            await db_conn.close()

    return QualifiedSignalsSyncResult(
        items=items,
        processed=processed,
        skipped_empty=skipped_empty,
        upserted=upserted,
        removed=removed,
    )
