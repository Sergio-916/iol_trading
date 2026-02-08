"""
Load OHLCV stock data and ticker list from PostgreSQL for backtesting and live alerts.

When loading a symbol, if the latest date in DB is before today, fetches missing days
from IOL API and upserts them into the ohlcv table, then returns the full series.
"""

import asyncio
import yaml
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncpg
import pandas as pd

from app.config import Settings, load_settings
from app.db import connect
from app.iol_client import IOLClient
from app.model import Ticker
from app.token_service import TokenService
from app.utils import CONFIG_YAML_PATH

OHLCV_TABLE = "ohlcv"
TICKERS_TABLE = "tickers-arg"
DATE_FMT = "%Y-%m-%d"
AJUSTADA = "ajustada"

# Map config timeframe to DB value (fetch_ohlcv_to_db uses "daily")
TIMEFRAME_ALIASES = {"1d": "daily", "daily": "daily"}

# Project root for .env path when run as script
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _get_settings() -> Settings:
    """Load settings with .env from project root."""
    return load_settings(project_root=_PROJECT_ROOT)


def _normalize_timeframe(timeframe: str) -> str:
    """Map config timeframe (e.g. 1d) to DB value (daily)."""
    return TIMEFRAME_ALIASES.get(timeframe, timeframe)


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


async def _backfill_missing_from_iol(
    conn: asyncpg.Connection,
    symbol: str,
    market: str,
    timeframe: str,
    fecha_desde: str,
    fecha_hasta: str,
    settings: Settings,
) -> int:
    """Fetch date range from IOL API and upsert into ohlcv. Returns number of rows inserted."""
    token_service = TokenService(settings)
    iol_client = IOLClient(settings, token_service)
    count = 0
    try:
        items = await iol_client.get_serie_historica(
            mercado=market,
            simbolo=symbol,
            fecha_desde=fecha_desde,
            fecha_hasta=fecha_hasta,
            ajustada=AJUSTADA,
        )
    except Exception:
        return 0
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
            market,
            timeframe,
            date_str,
            float(item.apertura),
            float(item.maximo),
            float(item.minimo),
            float(item.ultimoPrecio),
            float(item.volumenNominal),
            item.cantidadOperaciones if item.cantidadOperaciones is not None else None,
        )
        count += 1
    return count


def _rows_to_dataframe(rows: list) -> pd.DataFrame | None:
    """Build DataFrame with DatetimeIndex from DB rows."""
    if not rows:
        return None
    df = pd.DataFrame(
        [dict(r) for r in rows],
        columns=["date", "open", "high", "low", "close", "volume"],
    )
    df["date"] = pd.to_datetime(df["date"], utc=True)
    df = df.set_index("date")
    return df


async def _load_ohlcv_async(symbol: str, market: str, timeframe: str) -> pd.DataFrame | None:
    """Fetch OHLCV from DB; if last date is before today, backfill missing days from IOL and re-query."""
    timeframe = _normalize_timeframe(timeframe)
    settings = _get_settings()
    conn = await connect(settings)
    try:
        rows = await conn.fetch(
            f'''
            SELECT date, open, high, low, close, volume
            FROM "{OHLCV_TABLE}"
            WHERE symbol = $1 AND market = $2 AND timeframe = $3
            ORDER BY date
            ''',
            symbol,
            market,
            timeframe,
        )

        if rows:
            last_date_str = rows[-1]["date"]
            try:
                last_dt = datetime.strptime(last_date_str, DATE_FMT).date()
            except (ValueError, TypeError):
                last_dt = None
            now = datetime.now(timezone.utc).date()
            if last_dt is not None and last_dt < now:
                fecha_desde = (last_dt + timedelta(days=1)).strftime(DATE_FMT)
                fecha_hasta = now.strftime(DATE_FMT)
                if fecha_desde <= fecha_hasta:
                    await _backfill_missing_from_iol(
                        conn, symbol, market, timeframe,
                        fecha_desde, fecha_hasta, settings,
                    )
                    rows = await conn.fetch(
                        f'''
                        SELECT date, open, high, low, close, volume
                        FROM "{OHLCV_TABLE}"
                        WHERE symbol = $1 AND market = $2 AND timeframe = $3
                        ORDER BY date
                        ''',
                        symbol,
                        market,
                        timeframe,
                    )
        return _rows_to_dataframe(rows)
    finally:
        await conn.close()


def load_ohlcv_stock(symbol: str, market: str, timeframe: str) -> pd.DataFrame | None:
    """
    Load OHLCV data for one symbol from the database.

    Returns a DataFrame with DatetimeIndex and columns: open, high, low, close, volume.
    Returns None if no data or on error.
    """
    try:
        return asyncio.run(_load_ohlcv_async(symbol, market, timeframe))
    except Exception:
        return None


def _default_timeframe() -> str:
    """Read default timeframe from config/config.yaml."""
    config_path = CONFIG_YAML_PATH
    if not config_path.exists():
        return "1d"
    with open(config_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return (cfg or {}).get("timeframe", "1d")


async def _load_tickers_async() -> list[Ticker]:
    """Fetch symbol, market, currency from tickers-arg and return Ticker list with config timeframe."""
    settings = _get_settings()
    timeframe = _default_timeframe()
    default_market = "bCBA"

    conn = await connect(settings)
    try:
        rows = await conn.fetch(
            f'''
            SELECT symbol,
                   COALESCE(mercado, $1) AS market,
                   COALESCE(currency, $2) AS currency
            FROM "{TICKERS_TABLE}"
            ''',
            default_market,
            "ARS",
        )
    finally:
        await conn.close()

    return [
        Ticker(
            symbol=r["symbol"],
            market=r["market"] or default_market,
            timeframe=timeframe,
            currency=r.get("currency") or "ARS",
        )
        for r in rows
    ]


def get_ticker_objects() -> list[Ticker]:
    """
    Load all tickers from the database (tickers-arg table).

    Uses default market bCBA and timeframe from config file. Returns list of Ticker.
    """
    try:
        return asyncio.run(_load_tickers_async())
    except Exception:
        return []
