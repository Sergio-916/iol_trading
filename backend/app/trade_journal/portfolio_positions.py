"""Portfolio positions storage (current holdings snapshot)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
import json

import asyncpg

from app.schemas import PortafolioResponse

PORTFOLIO_POSITIONS_TABLE = "portfolio_positions"
_EEUU_MARKET_CODES = ("nyse", "nasdaq", "amex", "2", "3", "4")

_PORTFOLIO_POSITIONS_DDL = [
    f'''
    CREATE TABLE IF NOT EXISTS "{PORTFOLIO_POSITIONS_TABLE}" (
        symbol TEXT NOT NULL,
        market TEXT NOT NULL,
        plazo TEXT NOT NULL,
        currency TEXT NOT NULL,
        country TEXT,
        description TEXT,
        asset_type TEXT,
        quantity DOUBLE PRECISION NOT NULL DEFAULT 0,
        committed DOUBLE PRECISION NOT NULL DEFAULT 0,
        last_price DOUBLE PRECISION NOT NULL DEFAULT 0,
        ppc DOUBLE PRECISION NOT NULL DEFAULT 0,
        daily_change DOUBLE PRECISION NOT NULL DEFAULT 0,
        points_variation DOUBLE PRECISION NOT NULL DEFAULT 0,
        gain_percent DOUBLE PRECISION NOT NULL DEFAULT 0,
        gain_money DOUBLE PRECISION NOT NULL DEFAULT 0,
        valuation DOUBLE PRECISION NOT NULL DEFAULT 0,
        available_immediate DOUBLE PRECISION,
        raw JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (symbol, market, plazo, currency)
    );
    ''',
    f'''
    CREATE INDEX IF NOT EXISTS portfolio_positions_updated_idx
        ON "{PORTFOLIO_POSITIONS_TABLE}" (updated_at);
    ''',
]


@dataclass(frozen=True)
class PortfolioPosition:
    symbol: str
    market: str
    plazo: str
    currency: str
    country: str | None
    description: str | None
    asset_type: str | None
    quantity: float
    committed: float
    last_price: float
    ppc: float
    daily_change: float
    points_variation: float
    gain_percent: float
    gain_money: float
    valuation: float
    available_immediate: float | None
    updated_at: datetime


async def ensure_portfolio_positions_schema(conn: asyncpg.Connection) -> None:
    """Create portfolio_positions table and indexes if they do not exist."""
    for stmt in _PORTFOLIO_POSITIONS_DDL:
        await conn.execute(stmt)


async def upsert_portfolio_positions(
    conn: asyncpg.Connection,
    portfolio: PortafolioResponse,
    *,
    clear_missing: bool = True,
) -> tuple[int, int]:
    """
    Upsert portfolio positions from IOL API response.
    Returns (upserted_count, removed_count).
    """
    keys: list[tuple[str, str, str, str]] = []
    upserted = 0

    for activo in portfolio.activos:
        titulo = activo.titulo
        symbol = (titulo.simbolo or "").strip()
        if not symbol:
            continue
        market = (titulo.mercado or "").strip()
        plazo = (titulo.plazo or "").strip()
        currency = (titulo.moneda or "").strip()
        if not market:
            market = ""
        if not plazo:
            plazo = ""
        if not currency:
            currency = ""

        keys.append((symbol, market, plazo, currency))

        payload = json.dumps(activo.model_dump(), ensure_ascii=False)

        await conn.execute(
            f'''
            INSERT INTO "{PORTFOLIO_POSITIONS_TABLE}" (
                symbol, market, plazo, currency,
                country, description, asset_type,
                quantity, committed, last_price, ppc,
                daily_change, points_variation,
                gain_percent, gain_money, valuation,
                available_immediate, raw, updated_at
            )
            VALUES (
                $1, $2, $3, $4,
                $5, $6, $7,
                $8, $9, $10, $11,
                $12, $13,
                $14, $15, $16,
                $17, $18::jsonb, now()
            )
            ON CONFLICT (symbol, market, plazo, currency) DO UPDATE SET
                country = EXCLUDED.country,
                description = EXCLUDED.description,
                asset_type = EXCLUDED.asset_type,
                quantity = EXCLUDED.quantity,
                committed = EXCLUDED.committed,
                last_price = EXCLUDED.last_price,
                ppc = EXCLUDED.ppc,
                daily_change = EXCLUDED.daily_change,
                points_variation = EXCLUDED.points_variation,
                gain_percent = EXCLUDED.gain_percent,
                gain_money = EXCLUDED.gain_money,
                valuation = EXCLUDED.valuation,
                available_immediate = EXCLUDED.available_immediate,
                raw = EXCLUDED.raw,
                updated_at = now()
            ''',
            symbol,
            market,
            plazo,
            currency,
            titulo.pais,
            titulo.descripcion,
            titulo.tipo,
            float(activo.cantidad or 0),
            float(activo.comprometido or 0),
            float(activo.ultimoPrecio or 0),
            float(activo.ppc or 0),
            float(activo.variacionDiaria or 0),
            float(activo.puntosVariacion or 0),
            float(activo.gananciaPorcentaje or 0),
            float(activo.gananciaDinero or 0),
            float(activo.valorizado or 0),
            float(activo.parking.disponibleInmediato)
            if activo.parking is not None and activo.parking.disponibleInmediato is not None
            else None,
            payload,
        )
        upserted += 1

    removed = 0
    if clear_missing:
        if not keys:
            removed = await conn.execute(
                f'DELETE FROM "{PORTFOLIO_POSITIONS_TABLE}"'
            )
            try:
                removed = int(str(removed).split()[-1])
            except Exception:
                removed = 0
        else:
            symbols = [k[0] for k in keys]
            markets = [k[1] for k in keys]
            plazos = [k[2] for k in keys]
            currencies = [k[3] for k in keys]
            res = await conn.execute(
                f'''
                DELETE FROM "{PORTFOLIO_POSITIONS_TABLE}"
                WHERE (symbol, market, plazo, currency) NOT IN (
                    SELECT * FROM UNNEST($1::text[], $2::text[], $3::text[], $4::text[])
                )
                ''',
                symbols,
                markets,
                plazos,
                currencies,
            )
            try:
                removed = int(str(res).split()[-1])
            except Exception:
                removed = 0

    return upserted, removed


def _normalize_market_scope(value: str | None) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().lower().replace("-", "_")
    if raw in {"argentina", "arg", "ar"}:
        return "argentina"
    if raw in {"eeuu", "usa", "us", "united_states", "unitedstates"}:
        return "eeuu"
    return None


async def load_portfolio_positions(
    conn: asyncpg.Connection,
    market_scope: str | None = None,
) -> list[PortfolioPosition]:
    """Load current portfolio positions from the database filtered by market scope."""
    normalized_scope = _normalize_market_scope(market_scope)
    if market_scope is not None and normalized_scope is None:
        raise ValueError(f"Unsupported market_scope: {market_scope!r}")

    where_clause = ""
    params: list[object] = []
    if normalized_scope == "eeuu":
        where_clause = (
            "WHERE LOWER(REPLACE(REPLACE(TRIM(COALESCE(market, '')), '-', ''), '_', '')) = ANY($1::text[])"
        )
        params.append(list(_EEUU_MARKET_CODES))
    elif normalized_scope == "argentina":
        where_clause = (
            "WHERE LOWER(REPLACE(REPLACE(TRIM(COALESCE(market, '')), '-', ''), '_', '')) <> ALL($1::text[])"
        )
        params.append(list(_EEUU_MARKET_CODES))

    rows = await conn.fetch(
        f'''
        SELECT
            symbol, market, plazo, currency,
            country, description, asset_type,
            quantity, committed, last_price, ppc,
            daily_change, points_variation,
            gain_percent, gain_money, valuation,
            available_immediate, updated_at
        FROM "{PORTFOLIO_POSITIONS_TABLE}"
        {where_clause}
        ORDER BY symbol, market, plazo, currency
        ''',
        *params,
    )
    return [
        PortfolioPosition(
            symbol=row["symbol"],
            market=row["market"],
            plazo=row["plazo"],
            currency=row["currency"],
            country=row["country"],
            description=row["description"],
            asset_type=row["asset_type"],
            quantity=row["quantity"],
            committed=row["committed"],
            last_price=row["last_price"],
            ppc=row["ppc"],
            daily_change=row["daily_change"],
            points_variation=row["points_variation"],
            gain_percent=row["gain_percent"],
            gain_money=row["gain_money"],
            valuation=row["valuation"],
            available_immediate=row["available_immediate"],
            updated_at=row["updated_at"],
        )
        for row in rows
    ]
