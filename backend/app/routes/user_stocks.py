"""User stocks endpoints."""

from fastapi import APIRouter, Depends

from app.db import get_connection
from app.deps import get_iol_client
from app.iol_client import IOLClient
from app.schemas import UserStocksPayloadResponse

router = APIRouter(tags=["user_stocks"])

WATCHLIST_SYMBOLS = frozenset(
    {"YPFD", "PAMP", "TGSU2", "CEPU", "TRAN", "TGNO4", "METR", "CGPA2", "DGCE", "DGCU2", "EDN", "CAPX", "ALUA", "TXAR", "LOMA", "TECO2", "BYMA", "BBAR", "BMA", "GGAL"}
)


@router.get("/user/stocks", response_model=UserStocksPayloadResponse)
async def get_user_stocks(
    iol_client: IOLClient = Depends(get_iol_client),
    conn=Depends(get_connection),
) -> UserStocksPayloadResponse:
    """Get user stocks quotes from IOL API (Argentina Acciones), filtered by watchlist.
    Descriptions loaded from tickers-arg and portfolio_positions."""
    titulos = await iol_client.get_user_stocks_titulos(symbols=WATCHLIST_SYMBOLS)
    symbols = [str(t.get("simbolo") or "").strip().upper() for t in titulos if t.get("simbolo")]
    if symbols:
        try:
            rows = await conn.fetch(
                '''
                SELECT DISTINCT ON (symbol_key) symbol_key, description
                FROM (
                    SELECT UPPER(symbol) AS symbol_key, NULLIF(BTRIM(description), '') AS description, 1 AS prio
                    FROM "tickers-arg" WHERE UPPER(symbol) = ANY($1::text[])
                    UNION ALL
                    SELECT UPPER(symbol) AS symbol_key, NULLIF(BTRIM(description), '') AS description, 2 AS prio
                    FROM "portfolio_positions" WHERE UPPER(symbol) = ANY($1::text[])
                ) s
                WHERE description IS NOT NULL
                ORDER BY symbol_key, prio
                ''',
                list(set(symbols)),
            )
            descriptions = {str(r["symbol_key"]).strip().upper(): str(r["description"]).strip() for r in rows if r.get("description")}
            for item in titulos:
                if isinstance(item, dict):
                    sym = str(item.get("simbolo") or "").strip().upper()
                    if sym and sym in descriptions:
                        item["descripcionTitulo"] = descriptions[sym]
        except Exception:
            pass
    return UserStocksPayloadResponse(titulos=titulos)