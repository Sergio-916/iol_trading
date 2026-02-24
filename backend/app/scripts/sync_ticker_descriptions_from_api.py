"""
Sync full ticker descriptions from IOL API into PostgreSQL table "tickers-arg".

This script reads all symbols from "tickers-arg", requests description from API
for each symbol, and updates "tickers-arg.description".

Usage:
    uv run app/scripts/sync_ticker_descriptions_from_api.py
    python -m app.scripts.sync_ticker_descriptions_from_api
"""

import argparse
import asyncio
import sys
from pathlib import Path

# Add project root so "app" imports work when script is run by file path.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import asyncpg

from app.config import Settings, load_settings
from app.db import connect
from app.iol_client import IOLClient
from app.token_service import TokenService

TICKERS_TABLE = "tickers-arg"

DEFAULT_MARKETS = [
    "bCBA",
    "BCBA",
    "bcba",
    "bCS",
    "BCS",
    "bcs",
]


async def ensure_tickers_table(conn: asyncpg.Connection) -> None:
    """Create tickers table if it does not exist (defensive for standalone run)."""
    await conn.execute(
        f'''
        CREATE TABLE IF NOT EXISTS "{TICKERS_TABLE}" (
            symbol TEXT PRIMARY KEY,
            description TEXT,
            titulo_id TEXT,
            mercado TEXT DEFAULT 'bCBA'
        )
        '''
    )


async def load_tickers(
    conn: asyncpg.Connection,
    *,
    limit: int | None,
    symbols_filter: list[str] | None,
) -> list[dict[str, str]]:
    """Load symbols+market+current description from DB."""
    if symbols_filter:
        rows = await conn.fetch(
            f'''
            SELECT
                symbol,
                COALESCE(NULLIF(TRIM(mercado), ''), 'bCBA') AS market,
                COALESCE(description, '') AS description
            FROM "{TICKERS_TABLE}"
            WHERE symbol = ANY($1::text[])
            ORDER BY symbol
            ''',
            symbols_filter,
        )
    else:
        rows = await conn.fetch(
            f'''
            SELECT
                symbol,
                COALESCE(NULLIF(TRIM(mercado), ''), 'bCBA') AS market,
                COALESCE(description, '') AS description
            FROM "{TICKERS_TABLE}"
            ORDER BY symbol
            '''
        )
    if limit is not None:
        rows = rows[:limit]
    return [
        {
            "symbol": str(row["symbol"]).strip(),
            "market": str(row["market"]).strip(),
            "description": str(row["description"]).strip(),
        }
        for row in rows
        if str(row["symbol"]).strip()
    ]


def _parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    items = [part.strip() for part in value.split(",")]
    return [item for item in items if item]


def _build_market_candidates(primary: str, fallback_markets: list[str]) -> list[str]:
    candidates: list[str] = []
    if primary:
        candidates.append(primary)
    for market in fallback_markets:
        if market not in candidates:
            candidates.append(market)
    return candidates


async def run(
    conn: asyncpg.Connection,
    iol_client: IOLClient,
    *,
    limit: int | None,
    symbols_filter: list[str] | None,
    fallback_markets: list[str],
    lookback_days: int,
    sleep_seconds: float,
    update_market: bool,
) -> int:
    """
    Sync descriptions for all selected tickers.

    Returns exit code (0 on success).
    """
    await ensure_tickers_table(conn)
    tickers = await load_tickers(conn, limit=limit, symbols_filter=symbols_filter)
    if not tickers:
        print("No tickers found in table.", file=sys.stderr)
        return 0

    updated = 0
    unchanged = 0
    missing = 0
    failed = 0

    total = len(tickers)
    for idx, ticker in enumerate(tickers, start=1):
        symbol = ticker["symbol"]
        primary_market = ticker["market"]
        old_description = ticker["description"]

        description: str | None = None
        used_market = primary_market
        markets = _build_market_candidates(primary_market, fallback_markets)

        for market in markets:
            try:
                description = await iol_client.get_ticker_description(
                    market=market,
                    symbol=symbol,
                    lookback_days=lookback_days,
                )
            except Exception:
                description = None
            if description:
                used_market = market
                break

        if description is None:
            missing += 1
            print(f"[{idx}/{total}] {symbol}: description not found", file=sys.stderr)
            await asyncio.sleep(max(sleep_seconds, 0.0))
            continue

        description = description.strip()
        if not description:
            missing += 1
            print(f"[{idx}/{total}] {symbol}: empty description", file=sys.stderr)
            await asyncio.sleep(max(sleep_seconds, 0.0))
            continue

        should_update_description = description != old_description
        should_update_market = update_market and used_market != primary_market
        if should_update_description or should_update_market:
            try:
                if should_update_market:
                    await conn.execute(
                        f'''
                        UPDATE "{TICKERS_TABLE}"
                        SET description = $1, mercado = $2
                        WHERE symbol = $3
                        ''',
                        description,
                        used_market,
                        symbol,
                    )
                else:
                    await conn.execute(
                        f'''
                        UPDATE "{TICKERS_TABLE}"
                        SET description = $1
                        WHERE symbol = $2
                        ''',
                        description,
                        symbol,
                    )
            except Exception:
                failed += 1
                print(f"[{idx}/{total}] {symbol}: DB update failed", file=sys.stderr)
                await asyncio.sleep(max(sleep_seconds, 0.0))
                continue

            updated += 1
            print(
                f"[{idx}/{total}] {symbol}: updated"
                + (f" (market {primary_market} -> {used_market})" if should_update_market else ""),
                file=sys.stderr,
            )
        else:
            unchanged += 1
            print(f"[{idx}/{total}] {symbol}: unchanged", file=sys.stderr)

        await asyncio.sleep(max(sleep_seconds, 0.0))

    print(
        "Done: "
        f"total={total}, updated={updated}, unchanged={unchanged}, missing={missing}, failed={failed}",
        file=sys.stderr,
    )
    return 0 if failed == 0 else 2


async def main_async(
    settings: Settings,
    *,
    limit: int | None,
    symbols_filter: list[str] | None,
    fallback_markets: list[str],
    lookback_days: int,
    sleep_seconds: float,
    update_market: bool,
) -> int:
    conn = await connect(settings)
    try:
        token_service = TokenService(settings)
        iol_client = IOLClient(settings, token_service)
        return await run(
            conn,
            iol_client,
            limit=limit,
            symbols_filter=symbols_filter,
            fallback_markets=fallback_markets,
            lookback_days=lookback_days,
            sleep_seconds=sleep_seconds,
            update_market=update_market,
        )
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=f'Sync ticker descriptions from IOL API into "{TICKERS_TABLE}".'
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Process only first N tickers from table",
    )
    parser.add_argument(
        "--symbols",
        default=None,
        metavar="CSV",
        help="Process only these symbols (comma-separated), e.g. GGAL,PAMP,YPFD",
    )
    parser.add_argument(
        "--markets",
        default=None,
        metavar="CSV",
        help="Fallback markets list (comma-separated). Default: common BCBA aliases",
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=45,
        metavar="DAYS",
        help="Lookback for seriehistorica fallback when quote endpoint lacks description",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.35,
        metavar="SEC",
        help="Delay between symbols to reduce API pressure",
    )
    parser.add_argument(
        "--update-market",
        action="store_true",
        help="Also persist successful market value back into tickers table",
    )
    args = parser.parse_args()

    settings = load_settings(project_root=_PROJECT_ROOT)
    if not settings.db_user or not settings.db_password:
        print(
            "DB_USER and DB_PASSWORD must be set. Check .env in project root:",
            _PROJECT_ROOT / ".env",
            file=sys.stderr,
        )
        return 1
    if not settings.iol_username or not settings.iol_password:
        print(
            "IOL_USERNAME and IOL_PASSWORD must be set for API access.",
            file=sys.stderr,
        )
        return 1

    symbols_filter = _parse_csv(args.symbols)
    fallback_markets = _parse_csv(args.markets) or list(DEFAULT_MARKETS)
    return asyncio.run(
        main_async(
            settings,
            limit=args.limit,
            symbols_filter=symbols_filter or None,
            fallback_markets=fallback_markets,
            lookback_days=max(args.lookback_days, 1),
            sleep_seconds=max(args.sleep, 0.0),
            update_market=bool(args.update_market),
        )
    )


if __name__ == "__main__":
    sys.exit(main())
