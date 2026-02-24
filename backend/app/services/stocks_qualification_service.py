"""Backtest qualification service for stock tickers."""

from app.model import BacktestResult
from app.signal_prep.backtest import backtest
from app.signal_prep.data_loader import get_ticker_objects, load_ohlcv_stock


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
