import pandas as pd
import ta


def _ohlcv_series(df: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """Resolve OHLCV columns (accept both Open/High/... and open/high/...)."""
    o = df["Open"] if "Open" in df.columns else df["open"]
    h = df["High"] if "High" in df.columns else df["high"]
    l = df["Low"] if "Low" in df.columns else df["low"]
    c = df["Close"] if "Close" in df.columns else df["close"]
    v = df["Volume"] if "Volume" in df.columns else df["volume"]
    return o, h, l, c, v


def add_indicators(
    df: pd.DataFrame,
    ema_fast=20,
    ema_slow=50,
    rsi_period=14,
    adx_period=14,
    vol_sma=20,
    macd_fast=12,
    macd_slow=26,
    macd_signal=9,
    atr_period=14,
) -> pd.DataFrame:
    out = df.copy()
    open_s, high_s, low_s, close_s, volume_s = _ohlcv_series(out)
    out["EMA_fast"] = close_s.ewm(span=ema_fast, adjust=False).mean()
    out["EMA_slow"] = close_s.ewm(span=ema_slow, adjust=False).mean()
    out["RSI"] = ta.momentum.rsi(close_s, window=rsi_period)
    out["ADX"] = ta.trend.adx(high_s, low_s, close_s, window=adx_period)
    out["MACD_hist"] = ta.trend.macd_diff(
        close_s,
        window_fast=macd_fast,
        window_slow=macd_slow,
        window_sign=macd_signal,
    )
    out["ATR"] = ta.volatility.average_true_range(
        high_s, low_s, close_s, window=atr_period
    )
    out["VolSMA"] = volume_s.rolling(vol_sma).mean()
    # Drop warmup rows where indicators are NaN (EMA/ADX/RSI/MACD/VolSMA need N bars)
    indicator_cols = ["EMA_fast", "EMA_slow", "RSI", "ADX", "MACD_hist", "VolSMA", "ATR"]
    return out.dropna(subset=indicator_cols)
