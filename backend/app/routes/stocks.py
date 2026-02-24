"""Stocks endpoints: historical quotes, qualified signals, and order placement."""

import logging
from typing import Any, Literal

import asyncpg
import httpx
from fastapi import APIRouter, Depends, HTTPException, status

from app.db import get_connection
from app.deps import get_iol_client
from app.iol_client import IOLClient, IOLClientError
from app.services.stocks_signals_service import (
    sync_qualified_signals_snapshot,
)
from app.services.stocks_helpers import (
    build_signal_stream_id,
    parse_date,
    risk_value,
    validate_order_limits,
)
from app.services.stocks_order_sync import (
    schedule_linked_orders_monitor_event,
    sync_available_funds_after_order,
    sync_portfolio_snapshot_after_order,
)
from app.services.trading_schedule import argentina_now, is_trading_session_open, next_trading_open_utc
from app.schemas import (
    OrderRiskDefaultsResponse,
    QualifiedStockSignalResponse,
    QualifiedStockSignalsListResponse,
    QualifiedStockSignalsSyncResponse,
    SerieHistoricaItem,
    StockBuyRequest,
    StockBuyResponse,
    StockLastPriceResponse,
    StockSellRequest,
    StockSellResponse,
)
from app.trade_journal import (
    append_trade_event,
    ensure_qualified_stock_signals_schema,
    load_qualified_stock_signals,
)
from app.utils import config

router = APIRouter(prefix="/stocks", tags=["stocks"])
logger = logging.getLogger(__name__)

LINKED_ORDER_DELAY_SECONDS = 5
LINKED_ORDER_MONITOR_POLL_SECONDS = 7
LINKED_ORDER_MONITOR_TIMEOUT_SECONDS = 600


def _ensure_trading_session_open() -> None:
    """Disallow order submission outside trading hours."""
    if is_trading_session_open():
        return
    now_local = argentina_now()
    next_open_local = next_trading_open_utc().astimezone(now_local.tzinfo)
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "Trading is available only on business days from 10:30 to 17:00 "
            "(America/Argentina/Buenos_Aires). "
            f"now={now_local.strftime('%Y-%m-%d %H:%M:%S %z')}, "
            f"next_open={next_open_local.strftime('%Y-%m-%d %H:%M:%S %z')}"
        ),
    )


def _order_result_ok(order_result: Any) -> bool:
    """Interpret broker order result payload."""
    if not isinstance(order_result, dict):
        return True

    operation_id = _extract_operation_id(order_result)
    if operation_id is not None:
        return True

    raw = order_result.get("ok")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in {"true", "1", "ok", "success"}:
            return True
        if normalized in {"false", "0", "error", "failed", "fail"}:
            return False

    messages = order_result.get("messages")
    if isinstance(messages, list) and messages:
        return False

    for key in ("message", "detail", "error", "descripcion"):
        value = order_result.get(key)
        if isinstance(value, str) and value.strip():
            return False

    return False


def _to_int(value: Any) -> int | None:
    try:
        if value is None:
            return None
        parsed = int(value)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


def _extract_operation_id(order_result: Any) -> int | None:
    """Extract broker operation id from variable payload shapes."""
    if not isinstance(order_result, dict):
        return None

    direct_keys = (
        "numeroOperacion",
        "idOperacion",
        "operationId",
        "id",
        "numero",
        "nroOperacion",
    )
    for key in direct_keys:
        operation_id = _to_int(order_result.get(key))
        if operation_id is not None:
            return operation_id

    nested_candidates = (
        order_result.get("orden"),
        order_result.get("operacion"),
        order_result.get("data"),
    )
    for nested in nested_candidates:
        if isinstance(nested, dict):
            operation_id = _extract_operation_id(nested)
            if operation_id is not None:
                return operation_id
    return None


def _broker_order_message(order_result: Any, *, action_label: str) -> str:
    """Build user-facing broker error message from order_result payload."""
    fallback = f"Брокер отклонил заявку ({action_label})."
    if not isinstance(order_result, dict):
        return fallback

    messages = order_result.get("messages")
    if isinstance(messages, list):
        extracted: list[str] = []
        for item in messages:
            if isinstance(item, str) and item.strip():
                extracted.append(item.strip())
                continue
            if isinstance(item, dict):
                title = str(item.get("title", "")).strip()
                description = str(item.get("description", "")).strip()
                if description and title:
                    extracted.append(f"{title}: {description}")
                elif description:
                    extracted.append(description)
                elif title:
                    extracted.append(title)
        if extracted:
            return extracted[0]

    for key in ("message", "detail", "error", "descripcion"):
        value = order_result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


async def _load_ticker_descriptions(conn, symbols: list[str]) -> dict[str, str]:
    """Load ticker descriptions by normalized symbol from DB snapshots."""
    normalized = sorted({str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()})
    if not normalized:
        return {}

    rows = await conn.fetch(
        '''
        SELECT DISTINCT ON (symbol_key)
            symbol_key,
            description
        FROM (
            SELECT
                UPPER(symbol) AS symbol_key,
                NULLIF(BTRIM(description), '') AS description,
                1 AS source_priority
            FROM "tickers-arg"
            WHERE UPPER(symbol) = ANY($1::text[])

            UNION ALL

            SELECT
                UPPER(symbol) AS symbol_key,
                NULLIF(BTRIM(description), '') AS description,
                2 AS source_priority
            FROM "portfolio_positions"
            WHERE UPPER(symbol) = ANY($1::text[])
        ) s
        WHERE description IS NOT NULL
        ORDER BY symbol_key, source_priority
        ''',
        normalized,
    )

    result: dict[str, str] = {}
    for row in rows:
        symbol = str(row["symbol_key"]).strip().upper()
        description = str(row["description"]).strip()
        if symbol and description:
            result[symbol] = description
    return result


async def _load_sp500_flags(conn, symbols: list[str]) -> set[str]:
    """Load S&P500 membership from US tickers table by normalized symbol."""
    normalized = sorted({str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()})
    if not normalized:
        return set()

    try:
        rows = await conn.fetch(
            '''
            SELECT UPPER(symbol) AS symbol_key
            FROM "tickers-eeuu"
            WHERE UPPER(symbol) = ANY($1::text[]) AND sp500 = TRUE
            ''',
            normalized,
        )
    except asyncpg.UndefinedTableError:
        return set()

    return {
        str(row["symbol_key"]).strip().upper()
        for row in rows
        if str(row["symbol_key"]).strip()
    }


@router.get(
    "/{mercado}/titulos/{simbolo}/cotizacion/seriehistorica/{fecha_desde}/{fecha_hasta}/{ajustada}",
    response_model=list[SerieHistoricaItem],
)
async def get_serie_historica(
    mercado: str,
    simbolo: str,
    fecha_desde: str,
    fecha_hasta: str,
    ajustada: str,
    iol_client: IOLClient = Depends(get_iol_client),
) -> list[SerieHistoricaItem]:
    """
    GET historical quote series from IOL API.

    Path params: mercado (e.g. bcba), simbolo (ticker), fecha_desde, fecha_hasta (YYYY-MM-DD),
    ajustada (e.g. ajustada). fecha_desde must be <= fecha_hasta.
    """
    d_desde = parse_date(fecha_desde, "fecha_desde")
    d_hasta = parse_date(fecha_hasta, "fecha_hasta")
    if d_desde > d_hasta:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="fecha_desde must be before or equal to fecha_hasta",
        )
    try:
        return await iol_client.get_serie_historica(
            mercado=mercado,
            simbolo=simbolo,
            fecha_desde=fecha_desde,
            fecha_hasta=fecha_hasta,
            ajustada=ajustada,
        )
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL API error: {e.response.status_code}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )


@router.get(
    "/qualified/signals",
    response_model=QualifiedStockSignalsListResponse,
)
async def get_qualified_signals(
    market_scope: Literal["argentina", "eeuu"] | None = None,
    conn=Depends(get_connection),
) -> QualifiedStockSignalsListResponse:
    """Read qualified stock signals snapshot from DB."""
    await ensure_qualified_stock_signals_schema(conn)
    items = await load_qualified_stock_signals(conn, market_scope=market_scope)
    descriptions = await _load_ticker_descriptions(conn, [item.symbol for item in items])
    sp500_flags = await _load_sp500_flags(conn, [item.symbol for item in items])
    return QualifiedStockSignalsListResponse(
        count=len(items),
        processed=len(items),
        skipped_empty=0,
        items=[
            QualifiedStockSignalResponse(
                symbol=item.symbol,
                description=descriptions.get(str(item.symbol).strip().upper()),
                sp500=str(item.symbol).strip().upper() in sp500_flags,
                market_scope=item.market_scope,
                market=item.market,
                timeframe=item.timeframe,
                currency=item.currency,
                signal_state=item.signal_state,
                signal_event=item.signal_event,
                signal=item.signal,
                has_buy_signal=item.has_buy_signal,
                has_sell_signal=item.has_sell_signal,
                signal_date=item.signal_date.isoformat() if item.signal_date else None,
                last_close=item.last_close,
                stats=item.stats,
                updated_at=item.updated_at,
            )
            for item in items
        ],
    )


@router.post(
    "/qualified/signals/sync",
    response_model=QualifiedStockSignalsSyncResponse,
    status_code=status.HTTP_200_OK,
)
async def sync_qualified_signals(
    conn=Depends(get_connection),
) -> QualifiedStockSignalsSyncResponse:
    """
    Recalculate qualified stock signals and persist snapshot in DB table.
    """
    result = await sync_qualified_signals_snapshot(
        market_scope="argentina",
        conn=conn,
    )
    return QualifiedStockSignalsSyncResponse(
        count=len(result.items),
        processed=result.processed,
        skipped_empty=result.skipped_empty,
        upserted=result.upserted,
        removed=result.removed,
    )


@router.post(
    "/qualified/signals/sync-eeuu",
    response_model=QualifiedStockSignalsSyncResponse,
    status_code=status.HTTP_200_OK,
)
async def sync_qualified_signals_eeuu(
    limit: int | None = None,
    sp500_only: bool = False,
    conn=Depends(get_connection),
) -> QualifiedStockSignalsSyncResponse:
    """
    Recalculate US qualified stock signals and persist snapshot in DB table.
    Saved with market_scope='eeuu' so data is isolated from Argentina scope.
    """
    result = await sync_qualified_signals_snapshot(
        market_scope="eeuu",
        conn=conn,
        limit=limit if (limit is None or limit > 0) else None,
        sp500_only=sp500_only,
    )
    return QualifiedStockSignalsSyncResponse(
        count=len(result.items),
        processed=result.processed,
        skipped_empty=result.skipped_empty,
        upserted=result.upserted,
        removed=result.removed,
    )


@router.get(
    "/orders/risk-defaults",
    response_model=OrderRiskDefaultsResponse,
)
async def get_order_risk_defaults() -> OrderRiskDefaultsResponse:
    """Return order risk defaults sourced from backend YAML config."""
    return OrderRiskDefaultsResponse(
        risk_per_trade=risk_value(config, "risk_per_trade", 0.0),
        sl_atr_mult=risk_value(config, "sl_atr_mult", 0.0),
        tp_rr=risk_value(config, "tp_rr", 0.0),
    )


@router.get(
    "/quotes/{mercado}/{simbolo}/last-price",
    response_model=StockLastPriceResponse,
)
async def get_stock_last_price(
    mercado: str,
    simbolo: str,
    iol_client: IOLClient = Depends(get_iol_client),
) -> StockLastPriceResponse:
    """Get current market last price for one symbol from IOL API."""
    try:
        last_price = await iol_client.get_ticker_last_price(market=mercado, symbol=simbolo)
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL quote API error: {e.response.status_code}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )
    except IOLClientError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )

    if last_price is None or last_price <= 0:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Live price is unavailable for this ticker",
        )

    return StockLastPriceResponse(
        symbol=simbolo,
        market=mercado,
        last_price=last_price,
        source="live",
    )


@router.post(
    "/orders/buy",
    response_model=StockBuyResponse,
    status_code=status.HTTP_200_OK,
)
async def buy_stock(
    body: StockBuyRequest,
    iol_client: IOLClient = Depends(get_iol_client),
    conn=Depends(get_connection),
) -> StockBuyResponse:
    """
    Submit buy order, append event into trade journal, and sync portfolio snapshot.
    Qualified signals snapshot is NOT recalculated here (manual sync only).
    """
    _ensure_trading_session_open()
    validate_order_limits(body)

    try:
        order_result = await iol_client.buy_stock(
            market=body.mercado,
            symbol=body.simbolo,
            quantity=body.cantidad,
            price=body.precio,
            plazo=body.plazo,
            validez=body.validez,
            tipo_orden=body.tipoOrden,
            monto=body.monto,
            id_fuente=body.idFuente,
        )
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL buy API error: {e.response.status_code} {e.response.text[:300]}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )
    except IOLClientError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )
    if not _order_result_ok(order_result):
        detail = _broker_order_message(order_result, action_label="покупка")
        logger.warning(
            "Buy order rejected by broker: symbol=%s market=%s qty=%s detail=%s",
            body.simbolo,
            body.mercado,
            body.cantidad,
            detail,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=detail,
        )
    operation_id = _extract_operation_id(order_result)
    if operation_id is None:
        logger.warning(
            "Buy order accepted but broker operation id is missing: symbol=%s market=%s qty=%s",
            body.simbolo,
            body.mercado,
            body.cantidad,
        )

    stream_id = build_signal_stream_id(body.simbolo, body.mercado, body.plazo, body.currency)
    stream_version = await append_trade_event(
        conn=conn,
        stream_id=stream_id,
        event_type="StockBuyExecuted",
        payload={
            "symbol": body.simbolo,
            "market": body.mercado,
            "plazo": body.plazo,
            "currency": body.currency,
            "execution_kind": "manual",
            "quantity": body.cantidad,
            "price": body.precio,
            "timeframe": body.timeframe,
            "validez": body.validez,
            "tipoOrden": body.tipoOrden,
            "monto": body.monto,
            "idFuente": body.idFuente,
            "stop_loss_enabled": body.stop_loss_enabled,
            "take_profit_enabled": body.take_profit_enabled,
            "stop_loss_price": body.stop_loss_price if body.stop_loss_enabled else None,
            "take_profit_price": body.take_profit_price if body.take_profit_enabled else None,
            "broker_operation_id": operation_id,
            "order_result": order_result,
        },
        metadata={"source": "stocks/orders/buy"},
        expected_version=None,
    )

    try:
        (
            portfolio_upserted,
            portfolio_removed,
        ) = await sync_portfolio_snapshot_after_order(
            conn=conn,
            iol_client=iol_client,
        )
    except Exception:
        logger.exception("Post-order portfolio sync failed (buy)")
        portfolio_upserted, portfolio_removed = 0, 0
    await sync_available_funds_after_order(
        conn=conn,
        iol_client=iol_client,
        source="stocks/orders/buy",
        logger=logger,
    )

    await schedule_linked_orders_monitor_event(
        conn=conn,
        stream_id=stream_id,
        source="stocks/orders/buy",
        primary_side="buy",
        body=body,
        delay_seconds=LINKED_ORDER_DELAY_SECONDS,
        poll_seconds=LINKED_ORDER_MONITOR_POLL_SECONDS,
        timeout_seconds=LINKED_ORDER_MONITOR_TIMEOUT_SECONDS,
    )

    return StockBuyResponse(
        symbol=body.simbolo,
        market=body.mercado,
        plazo=body.plazo,
        currency=body.currency,
        quantity=body.cantidad,
        price=body.precio,
        stream_id=stream_id,
        stream_version=stream_version,
        portfolio_upserted=portfolio_upserted,
        portfolio_removed=portfolio_removed,
        qualified_upserted=0,
        qualified_removed=0,
        order_result=order_result if isinstance(order_result, dict) else {"data": order_result},
    )


@router.post(
    "/orders/sell",
    response_model=StockSellResponse,
    status_code=status.HTTP_200_OK,
)
async def sell_stock(
    body: StockSellRequest,
    iol_client: IOLClient = Depends(get_iol_client),
    conn=Depends(get_connection),
) -> StockSellResponse:
    """
    Submit sell order, append event into trade journal, and sync portfolio snapshot.
    Qualified signals snapshot is NOT recalculated here (manual sync only).
    """
    _ensure_trading_session_open()
    validate_order_limits(body)

    try:
        order_result = await iol_client.sell_stock(
            market=body.mercado,
            symbol=body.simbolo,
            quantity=body.cantidad,
            price=body.precio,
            plazo=body.plazo,
            validez=body.validez,
            tipo_orden=body.tipoOrden,
            monto=body.monto,
            id_fuente=body.idFuente,
        )
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL sell API error: {e.response.status_code} {e.response.text[:300]}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )
    except IOLClientError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )
    if not _order_result_ok(order_result):
        detail = _broker_order_message(order_result, action_label="продажа")
        logger.warning(
            "Sell order rejected by broker: symbol=%s market=%s qty=%s detail=%s",
            body.simbolo,
            body.mercado,
            body.cantidad,
            detail,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=detail,
        )
    operation_id = _extract_operation_id(order_result)
    if operation_id is None:
        logger.warning(
            "Sell order accepted but broker operation id is missing: symbol=%s market=%s qty=%s",
            body.simbolo,
            body.mercado,
            body.cantidad,
        )

    stream_id = build_signal_stream_id(body.simbolo, body.mercado, body.plazo, body.currency)
    stream_version = await append_trade_event(
        conn=conn,
        stream_id=stream_id,
        event_type="StockSellExecuted",
        payload={
            "symbol": body.simbolo,
            "market": body.mercado,
            "plazo": body.plazo,
            "currency": body.currency,
            "execution_kind": "manual",
            "quantity": body.cantidad,
            "price": body.precio,
            "timeframe": body.timeframe,
            "validez": body.validez,
            "tipoOrden": body.tipoOrden,
            "monto": body.monto,
            "idFuente": body.idFuente,
            "stop_loss_enabled": body.stop_loss_enabled,
            "take_profit_enabled": body.take_profit_enabled,
            "stop_loss_price": body.stop_loss_price if body.stop_loss_enabled else None,
            "take_profit_price": body.take_profit_price if body.take_profit_enabled else None,
            "broker_operation_id": operation_id,
            "order_result": order_result,
        },
        metadata={"source": "stocks/orders/sell"},
        expected_version=None,
    )

    try:
        (
            portfolio_upserted,
            portfolio_removed,
        ) = await sync_portfolio_snapshot_after_order(
            conn=conn,
            iol_client=iol_client,
        )
    except Exception:
        logger.exception("Post-order portfolio sync failed (sell)")
        portfolio_upserted, portfolio_removed = 0, 0
    await sync_available_funds_after_order(
        conn=conn,
        iol_client=iol_client,
        source="stocks/orders/sell",
        logger=logger,
    )

    await schedule_linked_orders_monitor_event(
        conn=conn,
        stream_id=stream_id,
        source="stocks/orders/sell",
        primary_side="sell",
        body=body,
        delay_seconds=LINKED_ORDER_DELAY_SECONDS,
        poll_seconds=LINKED_ORDER_MONITOR_POLL_SECONDS,
        timeout_seconds=LINKED_ORDER_MONITOR_TIMEOUT_SECONDS,
    )

    return StockSellResponse(
        symbol=body.simbolo,
        market=body.mercado,
        plazo=body.plazo,
        currency=body.currency,
        quantity=body.cantidad,
        price=body.precio,
        stream_id=stream_id,
        stream_version=stream_version,
        portfolio_upserted=portfolio_upserted,
        portfolio_removed=portfolio_removed,
        qualified_upserted=0,
        qualified_removed=0,
        order_result=order_result if isinstance(order_result, dict) else {"data": order_result},
    )
