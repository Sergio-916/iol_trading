import yaml
import pandas as pd
from backtesting import Backtest, Strategy
from backtesting.lib import SignalStrategy, TrailingStrategy

from app.signal_prep.indicators import add_indicators
from app.model import BacktestResult
from app.signal_prep.signals import trend_signals
from app.utils import CONFIG_YAML_PATH, is_qualified
from app.utils import ConfigData

stats_params = [
    "Start", "End", "Equity Final [$]", "Return [%]", "CAGR [%]", "Sharpe Ratio",
    "Max. Drawdown [%]", "Win Rate [%]", "SQN",
]

config = ConfigData(str(CONFIG_YAML_PATH))

def backtest(df, crypto=False, ticker=None):
    """Run backtest. ticker: Ticker. Returns BacktestResult if qualified else None."""
    df = df.copy()
    # Use config.start as backtest start date (only bars on or after this date)
    start_str = getattr(config, "start", None)
    if start_str:
        start_ts = pd.Timestamp(start_str)
        if df.index.tz is not None:
            start_ts = start_ts.tz_localize(df.index.tz)
        df = df[df.index >= start_ts]
    if df.empty or len(df) < 2:
        return None

    sig_cfg = config.signal
    if crypto:
        ema_fast = sig_cfg.crypto_ema_fast
        ema_slow = sig_cfg.crypto_ema_slow
        rsi_period = sig_cfg.crypto_rsi_period
        adx_period = sig_cfg.crypto_adx_period
        vol_sma = sig_cfg.crypto_vol_sma
        macd_fast = sig_cfg.crypto_macd_fast
        macd_slow = sig_cfg.crypto_macd_slow
        macd_signal = sig_cfg.crypto_macd_signal
        atr_period = sig_cfg.crypto_atr_period
        min_adx = sig_cfg.crypto_min_adx
        vol_mult = sig_cfg.crypto_vol_mult
        use_rsi = sig_cfg.crypto_use_rsi
        use_macd = sig_cfg.crypto_use_macd
    else:
        ema_fast = sig_cfg.ema_fast
        ema_slow = sig_cfg.ema_slow
        rsi_period = sig_cfg.rsi_period
        adx_period = sig_cfg.adx_period
        vol_sma = sig_cfg.vol_sma
        macd_fast = sig_cfg.macd_fast
        macd_slow = sig_cfg.macd_slow
        macd_signal = sig_cfg.macd_signal
        atr_period = sig_cfg.atr_period
        min_adx = sig_cfg.min_adx
        vol_mult = sig_cfg.vol_mult
        use_rsi = sig_cfg.use_rsi
        use_macd = sig_cfg.use_macd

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

    # Backtest expects columns Open, High, Low, Close, (Volume); normalize from lowercase
    column_map = {
        "open": "Open",
        "high": "High",
        "low": "Low",
        "close": "Close",
        "volume": "Volume",
    }
    df = df.rename(columns={k: v for k, v in column_map.items() if k in df.columns})

    # Backtesting lib requires 0 < sl/tp < inf; clamp to avoid negative or zero
    MIN_PRICE = 1e-6

    class TrendStrategy(Strategy):
        sl_mult = config.risk.sl_atr_mult
        tp_rr = config.risk.tp_rr
        short_enabled = config.risk.short_enabled
        risk_per_trade = config.risk.risk_per_trade

        def init(self):
            self.signal = self.I(lambda: df["signal"].values)

        def _calc_size(self, close: float, atr: float) -> int:
            if atr is None or atr <= 0:
                return 0
            risk_cash = self.equity * self.risk_per_trade
            sl_dist = atr * self.sl_mult
            if sl_dist <= 0:
                return 0
            size_by_risk = int(risk_cash / sl_dist)
            available_cash = self._broker.margin_available
            size_by_cash = int(available_cash / close) if close > 0 else 0
            return max(0, min(size_by_risk, size_by_cash))

        def next(self):
            if self.signal[-1] == 1 and not self.position.is_long:
                self.position.close()
                atr = self.data.ATR[-1]
                close = self.data.Close[-1]
                size = self._calc_size(close, atr)
                if size < 1:
                    return
                sl = max(close - atr * self.sl_mult, MIN_PRICE)
                tp = max(close + atr * self.sl_mult * self.tp_rr, close * 1.001)
                self.buy(size=size, sl=sl, tp=tp)

            if self.short_enabled:
                if self.signal[-1] == -1 and not self.position.is_short:
                    self.position.close()
                    atr = self.data.ATR[-1]
                    close = self.data.Close[-1]
                    size = self._calc_size(close, atr)
                    if size < 1:
                        return
                    sl = close + atr * self.sl_mult
                    tp = max(close - atr * self.sl_mult * self.tp_rr, MIN_PRICE)
                    self.sell(size=size, sl=sl, tp=tp)

    # Timezone-naive index avoids Bokeh serialization warning (np.datetime64 and tz)
    df_bt = df.copy()
    if df_bt.index.tz is not None:
        df_bt.index = df_bt.index.tz_localize(None)

    base_cash = 500_000
    if getattr(ticker, "currency", "ARS") == "USD":
        base_cash = 200
    bt = Backtest(
        df_bt, TrendStrategy, cash=base_cash, commission=0.0005, finalize_trades=True
    )  # 5 bps

    stats = bt.run()

    # print(stats["_trades"])

    if ticker and is_qualified(stats, currency=getattr(ticker, "currency", None)):
        symbol = getattr(ticker, "symbol", str(ticker))
        print(f"  -> Qualified")
        print(f"=== {symbol} ===")
        print(stats[stats_params])
        # bt.plot(filename=f"backtest_{symbol}")
        return BacktestResult(
            ticker=ticker,
            stats=dict(stats[stats_params]),
            is_qualified=True,
        )
    return None
    # bt.plot(open_browser=False)  # включить при необходимости
