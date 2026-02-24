from app.signal_prep.pipeline import (
    apply_signal_pipeline,
    detect_trend_change_signal,
    resolve_signal_pipeline_params,
)
from app.utils import config


def print_live_alert(
    signal: str,
    ticker: str,
    signal_date: str | None = None,
    last_close: float | None = None,
) -> None:
    """Print live alert message for already computed signal."""
    if signal == "none":
        return

    date_label = signal_date or "n/a"
    close_label = "n/a" if last_close is None else f"{last_close:.2f}"

    if signal == "buy":
        msg = f"[{ticker}] БЫЧИЙ смена тренда на {date_label}: close={close_label}"
    else:
        msg = f"[{ticker}] МЕДВЕЖИЙ смена тренда на {date_label}: close={close_label}"
    print(msg)


def live_alert(df, ticker, crypto=False):
    params = resolve_signal_pipeline_params(config.signal, crypto=crypto)
    df = apply_signal_pipeline(df, params)

    signal, signal_date, last_close = detect_trend_change_signal(df)
    print_live_alert(signal, ticker, signal_date, last_close)
