"""
Backtest US tickers from DB, then optionally run live alerts for qualified ones.

Uses config from app.utils (config/config.yaml), OHLCV and tickers-eeuu table.
US qualification thresholds are read from backtest.eeuu_market_* keys in config.yaml.

Run from backend root: uv run python -m app.main_stocks_eeuu
Or by path: uv run app/main_stocks_eeuu.py (from backend root)
"""

import argparse
import asyncio
import os
import sys
import warnings
from pathlib import Path

import asyncpg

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

US_TICKERS_TABLE = "tickers-eeuu"
DEFAULT_LIMIT = 200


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

from app.config import load_settings
from app.db import connect
from app.model import Ticker
from app.signal_prep.live_alert_func import print_live_alert
from app.services.stocks_signals_service import sync_qualified_signals_snapshot
from app.utils import config


async def _load_us_tickers(
    limit: int | None,
    sp500_only: bool,
) -> list[Ticker]:
    """Load US tickers from tickers-eeuu with existing daily OHLCV in DB."""
    settings = load_settings(project_root=_PROJECT_ROOT)
    timeframe = getattr(config, "timeframe", "1d")
    conn = await connect(settings)
    try:
        limit_clause = "LIMIT $1" if limit is not None else ""
        sp500_clause = "AND COALESCE(t.sp500, FALSE) = TRUE" if sp500_only else ""
        query_with_currency = f'''
            SELECT
                t.symbol,
                COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE') AS market,
                COALESCE(NULLIF(TRIM(t.currency), ''), 'USD') AS currency
            FROM "{US_TICKERS_TABLE}" t
            WHERE EXISTS (
                SELECT 1
                FROM "ohlcv" o
                WHERE o.symbol = t.symbol
                  AND o.market = COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE')
                  AND o.timeframe = 'daily'
            )
            {sp500_clause}
            ORDER BY t.symbol
            {limit_clause}
        '''
        query_without_currency = f'''
            SELECT
                t.symbol,
                COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE') AS market
            FROM "{US_TICKERS_TABLE}" t
            WHERE EXISTS (
                SELECT 1
                FROM "ohlcv" o
                WHERE o.symbol = t.symbol
                  AND o.market = COALESCE(NULLIF(TRIM(t.mercado), ''), 'nYSE')
                  AND o.timeframe = 'daily'
            )
            {sp500_clause}
            ORDER BY t.symbol
            {limit_clause}
        '''
        try:
            rows = (
                await conn.fetch(query_with_currency, limit)
                if limit is not None
                else await conn.fetch(query_with_currency)
            )
        except asyncpg.UndefinedColumnError:
            rows = (
                await conn.fetch(query_without_currency, limit)
                if limit is not None
                else await conn.fetch(query_without_currency)
            )
    finally:
        await conn.close()

    return [
        Ticker(
            symbol=str(row["symbol"]).strip().upper(),
            market=str(row["market"]).strip(),
            timeframe=str(timeframe),
            currency=str(row.get("currency") or "USD").strip().upper(),
        )
        for row in rows
        if str(row["symbol"]).strip()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run US stocks backtest flow.")
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        metavar="N",
        help=f"Process first N US tickers (default: {DEFAULT_LIMIT})",
    )
    parser.add_argument(
        "--sp500-only",
        action="store_true",
        help="Process only tickers marked as sp500=true in tickers-eeuu",
    )
    args = parser.parse_args()

    limit = args.limit if args.limit and args.limit > 0 else None
    us_tickers = asyncio.run(_load_us_tickers(limit=limit, sp500_only=bool(args.sp500_only)))
    if not us_tickers:
        print(f"No tickers found in table \"{US_TICKERS_TABLE}\".")
        return

    print(f"US mode: loaded {len(us_tickers)} tickers from \"{US_TICKERS_TABLE}\".")
    us_symbols = {ticker.symbol for ticker in us_tickers}
    sync_result = asyncio.run(
        sync_qualified_signals_snapshot(
            market_scope="eeuu",
            limit=limit,
            sp500_only=bool(args.sp500_only),
        )
    )
    filtered_items = [item for item in sync_result.items if item.symbol in us_symbols]
    processed = sync_result.processed
    skipped_empty = sync_result.skipped_empty
    print(
        f"Processed {processed} tickers, qualified {len(filtered_items)}, skipped {skipped_empty} (no data)"
    )
    print(
        f"Qualified signals snapshot persisted: upserted={sync_result.upserted}, "
        f"removed={sync_result.removed}, total={len(filtered_items)}"
    )

    if config.run_mode == "live":
        for item in filtered_items:
            print_live_alert(
                signal=item.signal_event,
                ticker=item.symbol,
                signal_date=item.signal_date,
                last_close=item.last_close,
            )


if __name__ == "__main__":
    main()
