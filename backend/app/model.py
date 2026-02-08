"""Domain models for backtest and tickers."""

from dataclasses import dataclass


@dataclass
class Ticker:
    """Ticker identifier: symbol, market, timeframe."""

    symbol: str
    market: str
    timeframe: str
    currency: str = "ARS"


@dataclass
class BacktestResult:
    """Result of a qualified backtest for one ticker."""

    ticker: Ticker
    stats: dict
    is_qualified: bool = True
