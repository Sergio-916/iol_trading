"""
Backtest all tickers from DB, then optionally run live alerts for qualified ones.

Uses config from app.utils (config/config.yaml), OHLCV and tickers from PostgreSQL.
Run from backend root: uv run python -m app.main_stocks
Or by path: uv run app/main_stocks.py (from backend root)
"""

import asyncio
import sys
import warnings
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

# Bokeh (used by backtesting) warns when serializing timezone-aware datetimes to numpy
warnings.filterwarnings(
    "ignore",
    message="no explicit representation of timezones available for np.datetime64",
    category=UserWarning,
    module="bokeh.util.serialization",
)

# Ensure project root is on path when script is run by full path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


def _ensure_backend_venv_python() -> None:
    """
    Re-exec script with backend .venv python when launched outside project env.
    This keeps absolute-path launches from repository root working.
    """
    venv_python = _PROJECT_ROOT / ".venv" / "bin" / "python"
    current_python = Path(sys.executable).resolve()

    try:
        import yaml  # noqa: F401
        return
    except ModuleNotFoundError:
        if not venv_python.exists():
            raise
        if current_python == venv_python.resolve():
            raise
        os.execv(
            str(venv_python),
            [str(venv_python), str(Path(__file__).resolve()), *sys.argv[1:]],
        )


_ensure_backend_venv_python()

from app.model import BacktestResult
from app.config import load_settings
from app.db import connect
from app.signal_prep.backtest import backtest
from app.signal_prep.data_loader import get_ticker_objects, load_ohlcv_stock
from app.signal_prep.live_alert_func import live_alert
from app.signal_prep.indicators import add_indicators
from app.signal_prep.signals import trend_signals
from app.trade_journal import (
    ensure_qualified_stock_signals_schema,
    upsert_qualified_stock_signals,
)
from app.utils import config


SignalDirection = Literal["buy", "sell", "none"]


@dataclass(frozen=True)
class QualifiedStockSignal:
    symbol: str
    market: str
    timeframe: str
    currency: str
    signal: SignalDirection
    has_buy_signal: bool
    has_sell_signal: bool
    signal_date: str | None
    last_close: float | None
    stats: dict


def collect_qualified_backtests() -> tuple[list[BacktestResult], int, int]:
    """Run backtest on all tickers and return only qualified results."""
    qualified: list[BacktestResult] = []
    processed = 0
    skipped_empty = 0

    for ticker in get_ticker_objects():
        df = load_ohlcv_stock(ticker.symbol, ticker.market, ticker.timeframe)
        if df is None or df.empty:
            skipped_empty += 1
            continue
        processed += 1
        result = backtest(df, ticker=ticker)
        if result:
            qualified.append(result)

    return qualified, processed, skipped_empty


def _apply_signal_pipeline(df, crypto: bool = False):
    """Apply indicators + trend signal logic exactly like live mode."""
    if crypto:
        ema_fast = config.signal.crypto_ema_fast
        ema_slow = config.signal.crypto_ema_slow
        rsi_period = config.signal.crypto_rsi_period
        adx_period = config.signal.crypto_adx_period
        vol_sma = config.signal.crypto_vol_sma
        macd_fast = config.signal.crypto_macd_fast
        macd_slow = config.signal.crypto_macd_slow
        macd_signal = config.signal.crypto_macd_signal
        atr_period = config.signal.crypto_atr_period
        min_adx = config.signal.crypto_min_adx
        vol_mult = config.signal.crypto_vol_mult
        use_rsi = config.signal.crypto_use_rsi
        use_macd = config.signal.crypto_use_macd
    else:
        ema_fast = config.signal.ema_fast
        ema_slow = config.signal.ema_slow
        rsi_period = config.signal.rsi_period
        adx_period = config.signal.adx_period
        vol_sma = config.signal.vol_sma
        macd_fast = config.signal.macd_fast
        macd_slow = config.signal.macd_slow
        macd_signal = config.signal.macd_signal
        atr_period = config.signal.atr_period
        min_adx = config.signal.min_adx
        vol_mult = config.signal.vol_mult
        use_rsi = config.signal.use_rsi
        use_macd = config.signal.use_macd

    df_signals = add_indicators(
        df,
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        rsi_period=rsi_period,
        adx_period=adx_period,
        vol_sma=vol_sma,
        macd_fast=macd_fast,
        macd_slow=macd_slow,
        macd_signal=macd_signal,
        atr_period=atr_period,
    )
    return trend_signals(
        df_signals,
        min_adx=min_adx,
        vol_mult=vol_mult,
        use_rsi=use_rsi,
        use_macd=use_macd,
    )


def _detect_trend_change_signal(df) -> tuple[SignalDirection, str | None, float | None]:
    """
    Detect live signal on the latest closed bar.
    buy: signal_raw flipped to 1
    sell: signal_raw flipped to -1
    none: no fresh trend-change signal
    """
    if df is None or len(df) < 2:
        return "none", None, None

    last = df.iloc[-1]
    curr_raw = int(last["signal_raw"])
    prev_raw = int(df.iloc[-2]["signal_raw"])

    signal: SignalDirection = "none"
    if curr_raw == 1 and prev_raw != 1:
        signal = "buy"
    elif curr_raw == -1 and prev_raw != -1:
        signal = "sell"

    signal_date = None
    if hasattr(last.name, "date"):
        signal_date = last.name.date().isoformat()

    last_close = None
    if "close" in last and last["close"] is not None:
        last_close = float(last["close"])
    elif "Close" in last and last["Close"] is not None:
        last_close = float(last["Close"])

    return signal, signal_date, last_close


def collect_qualified_stock_signals() -> tuple[list[QualifiedStockSignal], int, int]:
    """
    Build qualified stocks snapshot with current buy/sell/none signal.
    Signal logic follows app.main_stocks pipeline used by live mode.
    """
    qualified, processed, skipped_empty = collect_qualified_backtests()
    result = build_qualified_stock_signals(qualified)
    return result, processed, skipped_empty


def build_qualified_stock_signals(qualified: list[BacktestResult]) -> list[QualifiedStockSignal]:
    """Build signal snapshot for already qualified backtest results."""
    result: list[QualifiedStockSignal] = []

    for item in qualified:
        ticker = item.ticker
        df = load_ohlcv_stock(ticker.symbol, ticker.market, ticker.timeframe)
        if df is None or df.empty:
            signal, signal_date, last_close = "none", None, None
        else:
            df_signals = _apply_signal_pipeline(df)
            signal, signal_date, last_close = _detect_trend_change_signal(df_signals)

        result.append(
            QualifiedStockSignal(
                symbol=ticker.symbol,
                market=ticker.market,
                timeframe=ticker.timeframe,
                currency=ticker.currency,
                signal=signal,
                has_buy_signal=signal == "buy",
                has_sell_signal=signal == "sell",
                signal_date=signal_date,
                last_close=last_close,
                stats=item.stats,
            )
        )

    return result


def _signal_to_record(item: QualifiedStockSignal) -> dict[str, Any]:
    return {
        "symbol": item.symbol,
        "market": item.market,
        "timeframe": item.timeframe,
        "currency": item.currency,
        "signal": item.signal,
        "has_buy_signal": item.has_buy_signal,
        "has_sell_signal": item.has_sell_signal,
        "signal_date": item.signal_date,
        "last_close": item.last_close,
        "stats": item.stats,
    }


async def _persist_qualified_stock_signals_async(
    items: list[QualifiedStockSignal],
) -> tuple[int, int]:
    settings = load_settings(project_root=_PROJECT_ROOT)
    conn = await connect(settings)
    try:
        await ensure_qualified_stock_signals_schema(conn)
        return await upsert_qualified_stock_signals(
            conn,
            [_signal_to_record(item) for item in items],
            clear_missing=True,
        )
    finally:
        await conn.close()


def persist_qualified_stock_signals(items: list[QualifiedStockSignal]) -> tuple[int, int]:
    """Persist qualified signals snapshot to DB table."""
    try:
        return asyncio.run(_persist_qualified_stock_signals_async(items))
    except Exception as exc:
        print(f"Failed to persist qualified signals snapshot: {exc}")
        return 0, 0


def main() -> None:
    # Step 1: run backtest on all tickers from DB and collect qualified ones
    qualified, processed, skipped_empty = collect_qualified_backtests()

    print(
        f"Processed {processed} tickers, qualified {len(qualified)}, skipped {skipped_empty} (no data)"
    )

    qualified_signals = build_qualified_stock_signals(qualified)
    upserted, removed = persist_qualified_stock_signals(qualified_signals)
    print(
        f"Qualified signals snapshot persisted: upserted={upserted}, removed={removed}, total={len(qualified_signals)}"
    )

    # Step 2: if live mode, run live alert only on qualified tickers
    if config.run_mode == "live":
        for result in qualified:
            ticker = result.ticker
            df = load_ohlcv_stock(ticker.symbol, ticker.market, ticker.timeframe)
            if df is None or df.empty:
                continue
            live_alert(df, ticker.symbol)


if __name__ == "__main__":
    main()
