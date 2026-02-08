from app.signal_prep.indicators import add_indicators
from app.signal_prep.signals import trend_signals
from app.utils import config



def live_alert(df, ticker, crypto=False):
    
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

    df = add_indicators(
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
    df = trend_signals(
        df,
        min_adx=min_adx,
        vol_mult=vol_mult,
        use_rsi=use_rsi,
        use_macd=use_macd,
    )

    # Alert only on trend-change event (signal_raw just flipped), not on every bar with same trend (state)
    if len(df) < 2:
        return
    last = df.iloc[-1]
    curr_raw = int(last["signal_raw"])
    prev_raw = int(df.iloc[-2]["signal_raw"])
    msg = None
    if curr_raw == 1 and prev_raw != 1:
        msg = f"[{ticker}] БЫЧИЙ смена тренда на {last.name.date()}: close={last['close']:.2f}"
    elif curr_raw == -1 and prev_raw != -1:
        msg = f"[{ticker}] МЕДВЕЖИЙ смена тренда на {last.name.date()}: close={last['close']:.2f}"

    if msg:
        print(msg)
    # else:
    #     print(f'{ticker} has no signal')


        
    

    
      
    
    
