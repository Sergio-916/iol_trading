import pandas as pd


def trend_signals(
    df: pd.DataFrame,
    min_adx: float = 20,
    vol_mult: float = 1.0,
    use_rsi: bool = True,
    use_macd: bool = False,
) -> pd.DataFrame:
    if use_rsi and use_macd:
        raise ValueError("Choose either RSI or MACD filter, not both.")
    s = df.copy()
    vol = s["Volume"] if "Volume" in s.columns else s["volume"]

    bull_conds = [
        (s["EMA_fast"] > s["EMA_slow"]),
        (s["ADX"] > min_adx),
        (vol > s["VolSMA"] * vol_mult),
    ]
    bear_conds = [
        (s["EMA_fast"] < s["EMA_slow"]),
        (s["ADX"] > min_adx),
        (vol > s["VolSMA"] * vol_mult),
    ]
    if use_rsi:
        bull_conds.append(s["RSI"] > 50)
        bear_conds.append(s["RSI"] < 50)
    if use_macd:
        bull_conds.append(s["MACD_hist"] > 0)
        bear_conds.append(s["MACD_hist"] < 0)

    bull = bull_conds[0]
    for cond in bull_conds[1:]:
        bull = bull & cond
    bear = bear_conds[0]
    for cond in bear_conds[1:]:
        bear = bear & cond
    s["signal_raw"] = 0
    s.loc[bull, "signal_raw"] = 1
    s.loc[bear, "signal_raw"] = -1

    # Смена тренда = пересечение signal_raw (с учётом закрытия свечи)
    s["signal"] = s["signal_raw"].shift(1)  # действия на следующей свече
    s.dropna(inplace=True)
    return s

