"""Stocks endpoints: historical quotes, qualified signals, and order placement."""

from datetime import datetime
import logging

import httpx
from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, HTTPException, status

from app.db import get_connection
from app.deps import get_iol_client
from app.iol_client import IOLClient, IOLClientError
from app.main_stocks import collect_qualified_stock_signals
from app.schemas import (
    OrderRiskDefaultsResponse,
    QualifiedStockSignalResponse,
    QualifiedStockSignalsListResponse,
    QualifiedStockSignalsSyncResponse,
    SerieHistoricaItem,
    StockBuyRequest,
    StockBuyResponse,
    StockSellRequest,
    StockSellResponse,
)
from app.trade_journal.available_funds import refresh_available_funds_snapshot
from app.trade_journal import (
    append_trade_event,
    ensure_portfolio_positions_schema,
    ensure_qualified_stock_signals_schema,
    load_qualified_stock_signals,
    schedule_linked_order_monitor,
    upsert_portfolio_positions,
    upsert_qualified_stock_signals,
)
from app.utils import config

router = APIRouter(prefix="/stocks", tags=["stocks"])
logger = logging.getLogger(__name__)

DATE_FMT = "%Y-%m-%d"
LINKED_ORDER_DELAY_SECONDS = 5
LINKED_ORDER_MONITOR_POLL_SECONDS = 7
LINKED_ORDER_MONITOR_TIMEOUT_SECONDS = 600


def _parse_date(value: str, param_name: str) -> datetime:
    """Parse YYYY-MM-DD or raise 422."""
    try:
        return datetime.strptime(value, DATE_FMT)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{param_name} must be YYYY-MM-DD, got {value!r}",
        )


def _signal_stream_id(symbol: str, market: str, plazo: str, currency: str) -> str:
    return f"portfolio:{symbol}:{market}:{plazo}:{currency}"


def _risk_value(name: str, default: float) -> float:
    risk_cfg = getattr(config, "risk", None)
    raw = getattr(risk_cfg, name, default) if risk_cfg is not None else default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return float(default)


def _validate_order_limits(body: StockBuyRequest | StockSellRequest) -> None:
    if body.stop_loss_enabled and (body.stop_loss_price is None or body.stop_loss_price <= 0):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="stop_loss_price must be > 0 when stop_loss_enabled=true",
        )
    if body.take_profit_enabled and (body.take_profit_price is None or body.take_profit_price <= 0):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="take_profit_price must be > 0 when take_profit_enabled=true",
        )


def _signals_to_upsert_rows(items) -> list[dict]:
    return [
        {
            "symbol": item.symbol,
            "market": item.market,
            "timeframe": item.timeframe,
            "currency": item.currency,
            "signal": item.signal,
            "has_buy_signal": item.has_buy_signal,
            "has_sell_signal": item.has_sell_signal,
            "signal_date": item.signal_date,
            "last_close": item.last_close,
            "stats": item.stats,
        }
        for item in items
    ]


def _opposite_order_side(side: str) -> str:
    return "sell" if side == "buy" else "buy"


def _linked_orders_preview(body: StockBuyRequest | StockSellRequest, *, primary_side: str) -> list[dict]:
    linked_side = _opposite_order_side(primary_side)
    linked: list[dict] = []
    if body.stop_loss_enabled and body.stop_loss_price is not None:
        linked.append(
            {
                "kind": "stop_loss",
                "side": linked_side,
                "price": float(body.stop_loss_price),
                "quantity": int(body.cantidad),
            }
        )
    if body.take_profit_enabled and body.take_profit_price is not None:
        linked.append(
            {
                "kind": "take_profit",
                "side": linked_side,
                "price": float(body.take_profit_price),
                "quantity": int(body.cantidad),
            }
        )
    return linked


async def _schedule_linked_orders_monitor(
    *,
    conn,
    stream_id: str,
    source: str,
    primary_side: str,
    body: StockBuyRequest | StockSellRequest,
) -> None:
    if not body.stop_loss_enabled and not body.take_profit_enabled:
        return

    monitor = await schedule_linked_order_monitor(
        conn,
        stream_id=stream_id,
        symbol=body.simbolo,
        market=body.mercado,
        plazo=body.plazo,
        currency=body.currency,
        source=source,
        primary_side="buy" if primary_side == "buy" else "sell",
        quantity=body.cantidad,
        id_fuente=body.idFuente,
        stop_loss_enabled=body.stop_loss_enabled,
        take_profit_enabled=body.take_profit_enabled,
        stop_loss_price=body.stop_loss_price if body.stop_loss_enabled else None,
        take_profit_price=body.take_profit_price if body.take_profit_enabled else None,
        delay_seconds=LINKED_ORDER_DELAY_SECONDS,
        poll_seconds=LINKED_ORDER_MONITOR_POLL_SECONDS,
        timeout_seconds=LINKED_ORDER_MONITOR_TIMEOUT_SECONDS,
    )

    await append_trade_event(
        conn=conn,
        stream_id=stream_id,
        event_type="LinkedOrdersScheduled",
        payload={
            "monitor_id": monitor.id,
            "symbol": body.simbolo,
            "market": body.mercado,
            "plazo": body.plazo,
            "currency": body.currency,
            "delay_seconds": LINKED_ORDER_DELAY_SECONDS,
            "poll_seconds": LINKED_ORDER_MONITOR_POLL_SECONDS,
            "timeout_seconds": LINKED_ORDER_MONITOR_TIMEOUT_SECONDS,
            "orders": _linked_orders_preview(body, primary_side=primary_side),
        },
        metadata={"source": source},
        expected_version=None,
    )


async def _sync_portfolio_snapshot_after_order(conn, iol_client: IOLClient) -> tuple[int, int]:
    """Sync only portfolio positions snapshot after order submit."""
    await ensure_portfolio_positions_schema(conn)
    portfolio = await iol_client.get_portafolio()
    portfolio_upserted, portfolio_removed = await upsert_portfolio_positions(
        conn,
        portfolio,
        clear_missing=True,
    )
    return portfolio_upserted, portfolio_removed


async def _sync_available_funds_after_order(conn, iol_client: IOLClient, *, source: str) -> None:
    """
    Best-effort refresh of cached available funds snapshot after order submit.
    Should not fail buy/sell endpoint when broker funds endpoint is temporarily unavailable.
    """
    try:
        await refresh_available_funds_snapshot(
            conn,
            iol_client,
            source=source,
        )
    except Exception:
        logger.exception("Failed to refresh available funds snapshot after order")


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
    d_desde = _parse_date(fecha_desde, "fecha_desde")
    d_hasta = _parse_date(fecha_hasta, "fecha_hasta")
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
    conn=Depends(get_connection),
) -> QualifiedStockSignalsListResponse:
    """Read qualified stock signals snapshot from DB."""
    await ensure_qualified_stock_signals_schema(conn)
    items = await load_qualified_stock_signals(conn)
    return QualifiedStockSignalsListResponse(
        count=len(items),
        processed=len(items),
        skipped_empty=0,
        items=[
            QualifiedStockSignalResponse(
                symbol=item.symbol,
                market=item.market,
                timeframe=item.timeframe,
                currency=item.currency,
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
    items, processed, skipped_empty = await run_in_threadpool(collect_qualified_stock_signals)
    await ensure_qualified_stock_signals_schema(conn)
    upserted, removed = await upsert_qualified_stock_signals(conn, _signals_to_upsert_rows(items), clear_missing=True)
    return QualifiedStockSignalsSyncResponse(
        count=len(items),
        processed=processed,
        skipped_empty=skipped_empty,
        upserted=upserted,
        removed=removed,
    )


@router.get(
    "/orders/risk-defaults",
    response_model=OrderRiskDefaultsResponse,
)
async def get_order_risk_defaults() -> OrderRiskDefaultsResponse:
    """Return order risk defaults sourced from backend YAML config."""
    return OrderRiskDefaultsResponse(
        risk_per_trade=_risk_value("risk_per_trade", 0.0),
        sl_atr_mult=_risk_value("sl_atr_mult", 0.0),
        tp_rr=_risk_value("tp_rr", 0.0),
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
    _validate_order_limits(body)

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

    stream_id = _signal_stream_id(body.simbolo, body.mercado, body.plazo, body.currency)
    stream_version = await append_trade_event(
        conn=conn,
        stream_id=stream_id,
        event_type="StockBuyExecuted",
        payload={
            "symbol": body.simbolo,
            "market": body.mercado,
            "plazo": body.plazo,
            "currency": body.currency,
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
            "order_result": order_result,
        },
        metadata={"source": "stocks/orders/buy"},
        expected_version=None,
    )

    try:
        (
            portfolio_upserted,
            portfolio_removed,
        ) = await _sync_portfolio_snapshot_after_order(
            conn=conn,
            iol_client=iol_client,
        )
    except Exception:
        logger.exception("Post-order portfolio sync failed (buy)")
        portfolio_upserted, portfolio_removed = 0, 0
    await _sync_available_funds_after_order(
        conn=conn,
        iol_client=iol_client,
        source="stocks/orders/buy",
    )

    await _schedule_linked_orders_monitor(
        conn=conn,
        stream_id=stream_id,
        source="stocks/orders/buy",
        primary_side="buy",
        body=body,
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
    _validate_order_limits(body)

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

    stream_id = _signal_stream_id(body.simbolo, body.mercado, body.plazo, body.currency)
    stream_version = await append_trade_event(
        conn=conn,
        stream_id=stream_id,
        event_type="StockSellExecuted",
        payload={
            "symbol": body.simbolo,
            "market": body.mercado,
            "plazo": body.plazo,
            "currency": body.currency,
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
            "order_result": order_result,
        },
        metadata={"source": "stocks/orders/sell"},
        expected_version=None,
    )

    try:
        (
            portfolio_upserted,
            portfolio_removed,
        ) = await _sync_portfolio_snapshot_after_order(
            conn=conn,
            iol_client=iol_client,
        )
    except Exception:
        logger.exception("Post-order portfolio sync failed (sell)")
        portfolio_upserted, portfolio_removed = 0, 0
    await _sync_available_funds_after_order(
        conn=conn,
        iol_client=iol_client,
        source="stocks/orders/sell",
    )

    await _schedule_linked_orders_monitor(
        conn=conn,
        stream_id=stream_id,
        source="stocks/orders/sell",
        primary_side="sell",
        body=body,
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
