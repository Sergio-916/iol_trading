"""Shared signal pipeline to keep backtest/live/services in sync."""

from dataclasses import dataclass
from typing import Literal

from app.signal_prep.indicators import add_indicators
from app.signal_prep.signals import trend_signals

SignalDirection = Literal["buy", "sell", "none"]


@dataclass(frozen=True)
class SignalPipelineParams:
    ema_fast: int
    ema_slow: int
    rsi_period: int
    adx_period: int
    vol_sma: int
    macd_fast: int
    macd_slow: int
    macd_signal: int
    atr_period: int
    min_adx: float
    vol_mult: float
    use_rsi: bool
    use_macd: bool


def resolve_signal_pipeline_params(signal_cfg, crypto: bool = False) -> SignalPipelineParams:
    """Read signal params from config section for stock/crypto mode."""
    prefix = "crypto_" if crypto else ""
    return SignalPipelineParams(
        ema_fast=getattr(signal_cfg, f"{prefix}ema_fast"),
        ema_slow=getattr(signal_cfg, f"{prefix}ema_slow"),
        rsi_period=getattr(signal_cfg, f"{prefix}rsi_period"),
        adx_period=getattr(signal_cfg, f"{prefix}adx_period"),
        vol_sma=getattr(signal_cfg, f"{prefix}vol_sma"),
        macd_fast=getattr(signal_cfg, f"{prefix}macd_fast"),
        macd_slow=getattr(signal_cfg, f"{prefix}macd_slow"),
        macd_signal=getattr(signal_cfg, f"{prefix}macd_signal"),
        atr_period=getattr(signal_cfg, f"{prefix}atr_period"),
        min_adx=getattr(signal_cfg, f"{prefix}min_adx"),
        vol_mult=getattr(signal_cfg, f"{prefix}vol_mult"),
        use_rsi=getattr(signal_cfg, f"{prefix}use_rsi"),
        use_macd=getattr(signal_cfg, f"{prefix}use_macd"),
    )


def apply_signal_pipeline(df, params: SignalPipelineParams):
    """Compute indicators and trading signals with explicit params."""
    df_signals = add_indicators(
        df,
        ema_fast=params.ema_fast,
        ema_slow=params.ema_slow,
        rsi_period=params.rsi_period,
        adx_period=params.adx_period,
        vol_sma=params.vol_sma,
        macd_fast=params.macd_fast,
        macd_slow=params.macd_slow,
        macd_signal=params.macd_signal,
        atr_period=params.atr_period,
    )
    return trend_signals(
        df_signals,
        min_adx=params.min_adx,
        vol_mult=params.vol_mult,
        use_rsi=params.use_rsi,
        use_macd=params.use_macd,
    )


def _raw_to_signal(raw_value: int) -> SignalDirection:
    if raw_value == 1:
        return "buy"
    if raw_value == -1:
        return "sell"
    return "none"


def _is_missing(value) -> bool:
    return value is None or value != value


def _detect_soft_signal_state(last, params: SignalPipelineParams | None) -> SignalDirection:
    """Soft state logic: EMA trend + optional RSI confirmation."""
    if "EMA_fast" not in last or "EMA_slow" not in last:
        return "none"
    ema_fast = last["EMA_fast"]
    ema_slow = last["EMA_slow"]
    if _is_missing(ema_fast) or _is_missing(ema_slow):
        return "none"

    bull = ema_fast > ema_slow
    bear = ema_fast < ema_slow

    # Keep state softer than event: no ADX/Volume gates.
    if params is not None and params.use_rsi and "RSI" in last and not _is_missing(last["RSI"]):
        rsi = last["RSI"]
        bull = bull and rsi > 50
        bear = bear and rsi < 50

    if bull:
        return "buy"
    if bear:
        return "sell"
    return "none"


def detect_signal_state_and_event(
    df,
    params: SignalPipelineParams | None = None,
) -> tuple[SignalDirection, SignalDirection, str | None, float | None]:
    """
    Detect both current signal state and fresh trend-change event.
    state: last closed bar direction by soft rules (EMA + optional RSI)
    event: fresh flip on last closed bar by strict signal_raw rules
    """
    if df is None or len(df) < 1:
        return "none", "none", None, None

    last = df.iloc[-1]
    curr_raw = int(last["signal_raw"])
    signal_state = _detect_soft_signal_state(last, params)

    signal_event: SignalDirection = "none"
    if len(df) >= 2:
        prev_raw = int(df.iloc[-2]["signal_raw"])
        if curr_raw == 1 and prev_raw != 1:
            signal_event = "buy"
        elif curr_raw == -1 and prev_raw != -1:
            signal_event = "sell"

    signal_date = None
    if signal_event != "none" and hasattr(last.name, "date"):
        signal_date = last.name.date().isoformat()

    last_close = None
    if "close" in last and last["close"] is not None:
        last_close = float(last["close"])
    elif "Close" in last and last["Close"] is not None:
        last_close = float(last["Close"])

    return signal_state, signal_event, signal_date, last_close


def detect_trend_change_signal(df) -> tuple[SignalDirection, str | None, float | None]:
    """Compatibility wrapper: return only fresh event signal."""
    _, signal_event, signal_date, last_close = detect_signal_state_and_event(df)
    return signal_event, signal_date, last_close
