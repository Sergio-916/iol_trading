"""
Fetch historical OHLCV from IOL API for all symbols in tickers-arg and store in PostgreSQL ohlcv table.

Date range: from 5 years ago to today (YTD). Uses seriehistorica endpoint.
Run after load_tickers_to_db.py. Safe to run multiple times (upsert by symbol, market, timeframe, date).

Usage:
    uv run app/scripts/fetch_ohlcv_to_db.py
    python -m app.scripts.fetch_ohlcv_to_db
"""

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

# Add project root so "from app.config" works when run as script
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import asyncpg

from app.config import Settings, load_settings
from app.db import connect
from app.iol_client import IOLClient
from app.token_service import TokenService

TICKERS_TABLE = "tickers-arg"
OHLCV_TABLE = "ohlcv"
TIMEFRAME = "daily"
DATE_FMT = "%Y-%m-%d"
# Default adjusted mode for IOL API. Some tickers return data only with sinAjustar.
AJUSTADA = "ajustada"
AJUSTADA_FALLBACK = "sinAjustar"

# Fallback markets to try if the configured market returns no data.
# This list can be overridden via --markets.
DEFAULT_MARKETS = [
    "bCBA",
    "BCBA",
    "bcba",
    "bCS",
    "BCS",
    "bcs",
    "rOFX",
    "ROFX",
    "rofx",
    "nASDAQ",
    "NASDAQ",
    "nasdaq",
    "aMEX",
    "AMEX",
    "amex",
]

OHLCV_SCHEMA = f'''
CREATE TABLE IF NOT EXISTS "{OHLCV_TABLE}" (
    symbol TEXT NOT NULL,
    market TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    date TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    cantidad_operaciones INTEGER,
    PRIMARY KEY (symbol, market, timeframe, date)
);
'''


def _date_from_fecha_hora(fecha_hora: str) -> str | None:
    """Extract YYYY-MM-DD from IOL fechaHora (e.g. 2026-02-04T14:43:46.741Z)."""
    if not fecha_hora:
        return None
    try:
        if "T" in fecha_hora:
            date_part = fecha_hora.split("T")[0]
        else:
            date_part = fecha_hora.strip()[:10]
        if len(date_part) == 10 and date_part[4] == "-" and date_part[7] == "-":
            return date_part
    except Exception:
        pass
    return None


async def run(
    conn: asyncpg.Connection,
    iol_client: IOLClient,
    fecha_desde: str,
    fecha_hasta: str,
    limit_symbols: int | None,
    markets: list[str],
    ajustada_modes: list[str],
) -> tuple[int, int]:
    """
    Fetch tickers from DB, call IOL for each, insert into ohlcv.
    Returns (tickers_processed, rows_inserted).
    """
    await conn.execute(OHLCV_SCHEMA)

    # Only tickers that have no rows in ohlcv yet (skip already filled)
    rows = await conn.fetch(
        f'''
        SELECT t.symbol, COALESCE(t.mercado, $1) AS market
        FROM "{TICKERS_TABLE}" t
        LEFT JOIN "{OHLCV_TABLE}" o
          ON o.symbol = t.symbol
         AND o.timeframe = $2
        WHERE o.symbol IS NULL
        ''',
        "bCBA",
        TIMEFRAME,
    )
    if limit_symbols is not None:
        rows = rows[:limit_symbols]

    if not rows:
        print("No tickers to fetch (all already have data in ohlcv).", file=sys.stderr)
        return 0, 0

    total_rows = 0
    for i, row in enumerate(rows):
        symbol = row["symbol"]
        row_market = (row["market"] or "").strip()
        market_candidates: list[str] = []
        if row_market:
            market_candidates.append(row_market)
        for m in markets:
            if m not in market_candidates:
                market_candidates.append(m)

        items: list = []
        market_used = None
        ajustada_used = None
        try:
            for market in market_candidates:
                for ajustada in ajustada_modes:
                    try:
                        items = await iol_client.get_serie_historica(
                            mercado=market,
                            simbolo=symbol,
                            fecha_desde=fecha_desde,
                            fecha_hasta=fecha_hasta,
                            ajustada=ajustada,
                        )
                    except Exception:
                        items = []
                    if items:
                        market_used = market
                        ajustada_used = ajustada
                        break
                if items:
                    break
        except Exception as e:
            print(f"[{i+1}/{len(rows)}] {symbol}: fetch error - {e}", file=sys.stderr)
            await asyncio.sleep(3)
            continue

        count = 0
        for item in items:
            date_str = _date_from_fecha_hora(item.fechaHora)
            if not date_str:
                continue
            await conn.execute(
                f'''
                INSERT INTO "{OHLCV_TABLE}"
                (symbol, market, timeframe, date, open, high, low, close, volume, cantidad_operaciones)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                ON CONFLICT (symbol, market, timeframe, date) DO UPDATE SET
                    open = EXCLUDED.open,
                    high = EXCLUDED.high,
                    low = EXCLUDED.low,
                    close = EXCLUDED.close,
                    volume = EXCLUDED.volume,
                    cantidad_operaciones = EXCLUDED.cantidad_operaciones
                ''',
                symbol,
                market_used or (row_market or "bCBA"),
                TIMEFRAME,
                date_str,
                float(item.apertura),
                float(item.maximo),
                float(item.minimo),
                float(item.ultimoPrecio),
                float(item.volumenNominal),
                item.cantidadOperaciones if item.cantidadOperaciones is not None else None,
            )
            count += 1
        total_rows += count
        market_label = market_used or "no-data"
        ajustada_label = ajustada_used or "no-data"
        print(
            f"[{i+1}/{len(rows)}] {symbol} ({market_label}, {ajustada_label}): {count} bars",
            file=sys.stderr,
        )
        await asyncio.sleep(2)

    return len(rows), total_rows


def _parse_markets(value: str | None) -> list[str]:
    if not value:
        return list(DEFAULT_MARKETS)
    parts = [p.strip() for p in value.split(",")]
    return [p for p in parts if p]


def _parse_ajustada_modes(value: str | None) -> list[str]:
    if not value:
        return [AJUSTADA, AJUSTADA_FALLBACK]
    parts = [p.strip() for p in value.split(",")]
    return [p for p in parts if p]


async def main_async(
    settings: Settings,
    limit_symbols: int | None,
    markets: list[str],
    ajustada_modes: list[str],
) -> int:
    conn = await connect(settings)

    token_service = TokenService(settings)
    iol_client = IOLClient(settings, token_service)

    now = datetime.now(timezone.utc)
    fecha_hasta = now.strftime(DATE_FMT)
    from_date = now.replace(year=now.year - 5)
    fecha_desde = from_date.strftime(DATE_FMT)

    try:
        tickers_ok, rows = await run(
            conn,
            iol_client,
            fecha_desde,
            fecha_hasta,
            limit_symbols,
            markets,
            ajustada_modes,
        )
        print(f"Done: {tickers_ok} tickers, {rows} OHLCV rows in \"{OHLCV_TABLE}\"", file=sys.stderr)
        return 0
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=f"Fetch IOL serie historica (YTD to -5y) into \"{OHLCV_TABLE}\"."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Process only first N symbols from tickers-arg (for testing)",
    )
    parser.add_argument(
        "--markets",
        type=str,
        default="",
        metavar="LIST",
        help="Comma-separated market codes to try (default: built-in fallback list)",
    )
    parser.add_argument(
        "--ajustada",
        type=str,
        default="",
        metavar="LIST",
        help="Comma-separated ajustada modes to try (default: ajustada,sinAjustar)",
    )
    args = parser.parse_args()

    settings = load_settings(project_root=_PROJECT_ROOT)

    if not settings.db_user or not settings.db_password:
        print("Set DB_USER and DB_PASSWORD in .env", file=sys.stderr)
        return 1

    markets = _parse_markets(args.markets)
    ajustada_modes = _parse_ajustada_modes(args.ajustada)
    return asyncio.run(main_async(settings, args.limit, markets, ajustada_modes))


if __name__ == "__main__":
    sys.exit(main())
