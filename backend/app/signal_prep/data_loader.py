"""
Load OHLCV stock data and ticker list from PostgreSQL for backtesting and live alerts.

When loading a symbol, if the latest date in DB is stale, fetches missing days
and upserts them into the ohlcv table, then returns the full series.
Backfill is performed via broker API (IOL) with fallback modes.
"""

import asyncio
import logging
import yaml
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock

import asyncpg
import pandas as pd

from app.config import Settings, load_settings
from app.db import connect
from app.iol_client import IOLClient, IOLClientError
from app.model import Ticker
from app.token_service import TokenService
from app.utils import CONFIG_YAML_PATH

logger = logging.getLogger(__name__)

OHLCV_TABLE = "ohlcv"
TICKERS_TABLE = "tickers-arg"
# TICKERS_TABLE = "tickers-eeuu"

DATE_FMT = "%Y-%m-%d"
AJUSTADA = "ajustada"
AJUSTADA_FALLBACK = "sinAjustar"
AJUSTADA_MODES = (AJUSTADA, AJUSTADA_FALLBACK)
US_MARKETS = ("nASDAQ", "nYSE", "aMEX")
US_MARKET_CANONICAL = {"nasdaq", "nyse", "amex"}

# Map config timeframe to DB value (fetch_ohlcv_to_db uses "daily")
TIMEFRAME_ALIASES = {"1d": "daily", "daily": "daily"}

# Project root for .env path when run as script
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SHARED_IOL_CLIENT: IOLClient | None = None
_SHARED_IOL_TOKEN_SERVICE: TokenService | None = None
_SHARED_IOL_CLIENT_LOCK = Lock()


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


def _get_shared_iol_client(settings: Settings) -> IOLClient:
    """Reuse one IOL client/token service in-process to avoid login storms."""
    global _SHARED_IOL_CLIENT, _SHARED_IOL_TOKEN_SERVICE
    with _SHARED_IOL_CLIENT_LOCK:
        if _SHARED_IOL_CLIENT is None or _SHARED_IOL_TOKEN_SERVICE is None:
            _SHARED_IOL_TOKEN_SERVICE = TokenService(settings)
            _SHARED_IOL_CLIENT = IOLClient(settings, _SHARED_IOL_TOKEN_SERVICE)
        return _SHARED_IOL_CLIENT


def _latest_expected_ohlcv_date(*, timeframe: str, now_date: date) -> date:
    """
    Latest date that should already be persisted in ohlcv.
    For daily timeframe we expect completed bars up to previous UTC day.
    """
    if timeframe == "daily":
        return now_date - timedelta(days=1)
    return now_date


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
    iol_client = _get_shared_iol_client(settings)
    market_candidates = _build_market_candidates(market)

    items = []
    for market_candidate in market_candidates:
        for ajustada_mode in AJUSTADA_MODES:
            try:
                fetched = await iol_client.get_serie_historica(
                    mercado=market_candidate,
                    simbolo=symbol,
                    fecha_desde=fecha_desde,
                    fecha_hasta=fecha_hasta,
                    ajustada=ajustada_mode,
                )
            except IOLClientError as exc:
                # Auth backoff/missing creds should short-circuit the backfill loop.
                message = str(exc).lower()
                if "auth temporarily backoff" in message or "auth unavailable" in message:
                    logger.debug("Skipping IOL backfill for %s due auth issue: %s", symbol, exc)
                    return 0
                fetched = []
            except Exception:
                fetched = []
            if fetched:
                items = fetched
                break
        if items:
            break

    count = 0
    if not items:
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


def _build_market_candidates(market: str) -> list[str]:
    """
    Build ordered market candidates for IOL request fallback.
    Primary market goes first; for US aliases append common US markets.
    """
    primary = (market or "").strip()
    if not primary:
        return ["bCBA"]

    candidates: list[str] = [primary]
    normalized = primary.lower().replace("_", "").replace("-", "")
    if normalized in US_MARKET_CANONICAL:
        for fallback in US_MARKETS:
            if fallback not in candidates:
                candidates.append(fallback)
    return candidates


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
    """Fetch OHLCV from DB; if stale, backfill missing days via IOL API and re-query."""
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
            target_dt = _latest_expected_ohlcv_date(timeframe=timeframe, now_date=now)
            if last_dt is not None and last_dt < target_dt:
                fecha_desde = (last_dt + timedelta(days=1)).strftime(DATE_FMT)
                fecha_hasta = target_dt.strftime(DATE_FMT)
                if fecha_desde <= fecha_hasta:
                    await _backfill_missing_from_iol(
                        conn,
                        symbol,
                        market,
                        timeframe,
                        fecha_desde,
                        fecha_hasta,
                        settings,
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
