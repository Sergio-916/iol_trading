"""
Backtest all tickers from DB, then optionally run live alerts for qualified ones.

Uses config from app.utils (config/config.yaml), OHLCV and tickers from PostgreSQL.
Run from backend root: uv run python -m app.main_stocks
Or by path: uv run app/main_stocks.py (from backend root)
"""

import sys
import warnings
import os
from pathlib import Path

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

from app.services.stocks_qualification_service import collect_qualified_backtests
from app.services.stocks_signals_persistence import persist_qualified_stock_signals
from app.services.stocks_signals_service import build_qualified_stock_signals
from app.signal_prep.data_loader import load_ohlcv_stock
from app.signal_prep.live_alert_func import live_alert
from app.utils import config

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
