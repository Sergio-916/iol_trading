"""
Sync USA tickers from IOL API into PostgreSQL table "tickers-eeuu".

The script:
1) Creates table if missing (same structure as "tickers-arg").
2) Reads instrument list for country from API (or uses --instruments).
3) Pulls all symbols from /api/v2/Cotizaciones/{Instrumento}/{Pais}/Todos.
4) Upserts symbols with best available description and market.

Usage:
    python -m app.scripts.sync_tickers_eeuu_from_api
    uv run app/scripts/sync_tickers_eeuu_from_api.py
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

# Add project root so "app" imports work when script is run by file path.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import Settings, load_settings
from app.db import connect
from app.iol_client import IOLClient
from app.token_service import TokenService

TICKERS_TABLE = "tickers-eeuu"
DEFAULT_COUNTRY = "estados_Unidos"
DEFAULT_INSTRUMENTS = ["acciones"]
PREFERRED_MARKETS = ("nYSE", "nASDAQ", "aMEX")
DEFAULT_SP500_INSTRUMENT = "acciones"
DEFAULT_SP500_PANEL = "sp500"


def _parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    items = [part.strip() for part in value.split(",")]
    return [item for item in items if item]


def _normalize_market(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return "nYSE"
    aliases = {
        "2": "nYSE",
        "3": "nASDAQ",
        "4": "aMEX",
        "NYSE": "nYSE",
        "NASDAQ": "nASDAQ",
        "AMEX": "aMEX",
        "BCBA": "bCBA",
        "BCS": "bCS",
        "ROFX": "rOFX",
    }
    if raw in aliases.values():
        return raw
    key = raw.upper()
    return aliases.get(key, raw)


def _description_score(value: str) -> int:
    text = (value or "").strip()
    if not text:
        return 0
    return 1000 + len(text)


def _market_score(value: str) -> int:
    market = _normalize_market(value)
    if market in PREFERRED_MARKETS:
        return 100 - PREFERRED_MARKETS.index(market)
    return 0


def _pick_best(existing: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    existing_total = _description_score(existing["description"]) + _market_score(existing["mercado"])
    candidate_total = _description_score(candidate["description"]) + _market_score(candidate["mercado"])
    if candidate_total > existing_total:
        return candidate
    return existing


def _market_candidates(primary: str) -> list[str]:
    out: list[str] = []
    first = _normalize_market(primary)
    if first:
        out.append(first)
    for market in PREFERRED_MARKETS:
        if market not in out:
            out.append(market)
    return out


async def ensure_tickers_table(conn) -> None:
    """Create tickers table if missing."""
    await conn.execute(
        f'''
        CREATE TABLE IF NOT EXISTS "{TICKERS_TABLE}" (
            symbol TEXT PRIMARY KEY,
            description TEXT,
            titulo_id TEXT,
            mercado TEXT DEFAULT 'nYSE',
            sp500 BOOLEAN NOT NULL DEFAULT FALSE
        )
        '''
    )
    await conn.execute(
        f"""
        DO $$ BEGIN
            ALTER TABLE "{TICKERS_TABLE}" ADD COLUMN mercado TEXT DEFAULT 'nYSE';
        EXCEPTION WHEN duplicate_column THEN NULL;
        END $$;
        """
    )
    await conn.execute(
        f"""
        DO $$ BEGIN
            ALTER TABLE "{TICKERS_TABLE}" ADD COLUMN sp500 BOOLEAN NOT NULL DEFAULT FALSE;
        EXCEPTION WHEN duplicate_column THEN NULL;
        END $$;
        """
    )


async def _resolve_instruments(
    iol_client: IOLClient,
    *,
    country: str,
    forced_instruments: list[str] | None,
) -> list[str]:
    if forced_instruments:
        unique: list[str] = []
        for value in forced_instruments:
            if value not in unique:
                unique.append(value)
        return unique

    try:
        instruments = await iol_client.get_cotizacion_instrumentos(pais=country)
    except Exception:
        instruments = []

    if not instruments:
        return list(DEFAULT_INSTRUMENTS)
    return instruments


async def _collect_rows_from_api(
    iol_client: IOLClient,
    *,
    country: str,
    instruments: list[str],
    sleep_seconds: float,
) -> dict[str, dict[str, Any]]:
    rows_by_symbol: dict[str, dict[str, Any]] = {}

    for idx, instrument in enumerate(instruments, start=1):
        try:
            titles = await iol_client.get_cotizaciones_todos(instrumento=instrument, pais=country)
        except Exception as exc:
            print(f"[{idx}/{len(instruments)}] {instrument}: API error ({exc})", file=sys.stderr)
            await asyncio.sleep(max(sleep_seconds, 0.0))
            continue

        print(f"[{idx}/{len(instruments)}] {instrument}: fetched {len(titles)}", file=sys.stderr)
        for item in titles:
            symbol = str(item.get("simbolo") or "").strip().upper()
            if not symbol:
                continue
            description = str(item.get("descripcion") or item.get("descripcionTitulo") or "").strip()
            market = _normalize_market(str(item.get("mercado") or ""))

            candidate = {
                "symbol": symbol,
                "description": description,
                "titulo_id": None,
                "mercado": market,
                "sp500": False,
                "instrumento": instrument,
            }
            existing = rows_by_symbol.get(symbol)
            if existing is None:
                rows_by_symbol[symbol] = candidate
            else:
                rows_by_symbol[symbol] = _pick_best(existing, candidate)

        await asyncio.sleep(max(sleep_seconds, 0.0))

    return rows_by_symbol


async def _load_sp500_symbols(
    iol_client: IOLClient,
    *,
    country: str,
    instrument: str,
    panel: str,
) -> set[str]:
    """Fetch S&P500 panel symbols from IOL API."""
    try:
        titles = await iol_client.get_cotizaciones_panel(
            instrumento=instrument,
            panel=panel,
            pais=country,
        )
    except Exception as exc:
        print(f"S&P500 panel fetch failed ({instrument}/{panel}): {exc}", file=sys.stderr)
        return set()

    symbols: set[str] = set()
    for item in titles:
        symbol = str(item.get("simbolo") or "").strip().upper()
        if symbol:
            symbols.add(symbol)
    return symbols


async def _enrich_missing_descriptions(
    iol_client: IOLClient,
    rows_by_symbol: dict[str, dict[str, Any]],
    *,
    lookback_days: int,
    sleep_seconds: float,
) -> int:
    missing_symbols = [
        symbol
        for symbol, row in rows_by_symbol.items()
        if not str(row.get("description") or "").strip()
    ]
    if not missing_symbols:
        return 0

    updated = 0
    total = len(missing_symbols)
    for idx, symbol in enumerate(missing_symbols, start=1):
        row = rows_by_symbol[symbol]
        for market in _market_candidates(str(row.get("mercado") or "")):
            try:
                description = await iol_client.get_ticker_description(
                    market=market,
                    symbol=symbol,
                    lookback_days=lookback_days,
                )
            except Exception:
                description = None
            if description:
                row["description"] = description.strip()
                row["mercado"] = market
                updated += 1
                break

        print(f"[desc {idx}/{total}] {symbol}: {'updated' if row.get('description') else 'missing'}", file=sys.stderr)
        await asyncio.sleep(max(sleep_seconds, 0.0))

    return updated


async def _upsert_rows(conn, rows_by_symbol: dict[str, dict[str, Any]]) -> int:
    count = 0
    for symbol in sorted(rows_by_symbol.keys()):
        row = rows_by_symbol[symbol]
        await conn.execute(
            f'''
            INSERT INTO "{TICKERS_TABLE}" (symbol, description, titulo_id, mercado, sp500)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (symbol) DO UPDATE SET
                description = EXCLUDED.description,
                titulo_id = EXCLUDED.titulo_id,
                mercado = EXCLUDED.mercado,
                sp500 = EXCLUDED.sp500
            ''',
            row["symbol"],
            row["description"],
            row["titulo_id"],
            row["mercado"],
            bool(row.get("sp500", False)),
        )
        count += 1
    return count


async def run(
    conn,
    iol_client: IOLClient,
    *,
    country: str,
    forced_instruments: list[str] | None,
    lookback_days: int,
    sleep_seconds: float,
    limit: int | None,
    skip_description_fallback: bool,
    sp500_instrument: str,
    sp500_panel: str,
    dry_run: bool,
) -> int:
    await ensure_tickers_table(conn)
    instruments = await _resolve_instruments(
        iol_client,
        country=country,
        forced_instruments=forced_instruments,
    )
    if not instruments:
        print("No instruments resolved for country.", file=sys.stderr)
        return 1

    print(
        f'Using country="{country}", instruments={",".join(instruments)}',
        file=sys.stderr,
    )
    rows_by_symbol = await _collect_rows_from_api(
        iol_client,
        country=country,
        instruments=instruments,
        sleep_seconds=sleep_seconds,
    )
    if not rows_by_symbol:
        print("No symbols fetched from API.", file=sys.stderr)
        return 2

    if limit is not None and limit > 0:
        selected_symbols = sorted(rows_by_symbol.keys())[:limit]
        rows_by_symbol = {symbol: rows_by_symbol[symbol] for symbol in selected_symbols}

    sp500_symbols = await _load_sp500_symbols(
        iol_client,
        country=country,
        instrument=sp500_instrument,
        panel=sp500_panel,
    )
    if sp500_symbols:
        for symbol, row in rows_by_symbol.items():
            row["sp500"] = symbol in sp500_symbols
    sp500_count = sum(1 for row in rows_by_symbol.values() if bool(row.get("sp500", False)))

    missing_before = sum(
        1 for row in rows_by_symbol.values() if not str(row.get("description") or "").strip()
    )
    fallback_updates = 0
    if missing_before and not skip_description_fallback:
        fallback_updates = await _enrich_missing_descriptions(
            iol_client,
            rows_by_symbol,
            lookback_days=max(lookback_days, 1),
            sleep_seconds=sleep_seconds,
        )

    missing_after = sum(
        1 for row in rows_by_symbol.values() if not str(row.get("description") or "").strip()
    )

    if dry_run:
        print(
            "Dry run summary: "
            f"symbols={len(rows_by_symbol)}, missing_before={missing_before}, "
            f"fallback_updates={fallback_updates}, missing_after={missing_after}, "
            f"sp500={sp500_count}",
            file=sys.stderr,
        )
        return 0

    await conn.execute(f'UPDATE "{TICKERS_TABLE}" SET sp500 = FALSE')
    upserted = await _upsert_rows(conn, rows_by_symbol)
    print(
        "Done: "
        f"symbols={len(rows_by_symbol)}, upserted={upserted}, "
        f"missing_before={missing_before}, fallback_updates={fallback_updates}, "
        f"missing_after={missing_after}, sp500={sp500_count}",
        file=sys.stderr,
    )
    return 0


async def main_async(
    settings: Settings,
    *,
    country: str,
    forced_instruments: list[str] | None,
    lookback_days: int,
    sleep_seconds: float,
    limit: int | None,
    skip_description_fallback: bool,
    sp500_instrument: str,
    sp500_panel: str,
    dry_run: bool,
) -> int:
    conn = await connect(settings)
    try:
        token_service = TokenService(settings)
        iol_client = IOLClient(settings, token_service)
        return await run(
            conn,
            iol_client,
            country=country,
            forced_instruments=forced_instruments,
            lookback_days=lookback_days,
            sleep_seconds=sleep_seconds,
            limit=limit,
            skip_description_fallback=skip_description_fallback,
            sp500_instrument=sp500_instrument,
            sp500_panel=sp500_panel,
            dry_run=dry_run,
        )
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=f'Sync USA tickers from IOL API into "{TICKERS_TABLE}".'
    )
    parser.add_argument(
        "--country",
        default=DEFAULT_COUNTRY,
        metavar="COUNTRY",
        help=f'Country value for IOL API (default: "{DEFAULT_COUNTRY}")',
    )
    parser.add_argument(
        "--instruments",
        default=None,
        metavar="CSV",
        help="Override instruments list, e.g. acciones,aDRs",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Process only first N symbols after collection (for testing)",
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=45,
        metavar="DAYS",
        help="Lookback window for description fallback by quote/seriehistorica",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.25,
        metavar="SEC",
        help="Delay between API calls to reduce API pressure",
    )
    parser.add_argument(
        "--skip-description-fallback",
        action="store_true",
        help="Do not call extra per-symbol fallback for missing descriptions",
    )
    parser.add_argument(
        "--sp500-instrument",
        default=DEFAULT_SP500_INSTRUMENT,
        metavar="INSTRUMENT",
        help=f'S&P500 panel instrument (default: "{DEFAULT_SP500_INSTRUMENT}")',
    )
    parser.add_argument(
        "--sp500-panel",
        default=DEFAULT_SP500_PANEL,
        metavar="PANEL",
        help=f'S&P500 panel id (default: "{DEFAULT_SP500_PANEL}")',
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Collect and print summary without DB upsert",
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

    forced_instruments = _parse_csv(args.instruments) or None
    return asyncio.run(
        main_async(
            settings,
            country=args.country,
            forced_instruments=forced_instruments,
            lookback_days=max(args.lookback_days, 1),
            sleep_seconds=max(args.sleep, 0.0),
            limit=args.limit if args.limit and args.limit > 0 else None,
            skip_description_fallback=bool(args.skip_description_fallback),
            sp500_instrument=str(args.sp500_instrument).strip() or DEFAULT_SP500_INSTRUMENT,
            sp500_panel=str(args.sp500_panel).strip() or DEFAULT_SP500_PANEL,
            dry_run=bool(args.dry_run),
        )
    )


if __name__ == "__main__":
    sys.exit(main())
