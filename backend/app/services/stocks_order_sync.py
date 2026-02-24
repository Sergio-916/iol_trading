"""Order-related DB sync and linked-order scheduling helpers."""

from __future__ import annotations

import logging
from typing import Any

from app.iol_client import IOLClient
from app.schemas import StockBuyRequest, StockSellRequest
from app.services.stocks_helpers import linked_orders_preview
from app.trade_journal import (
    append_trade_event,
    ensure_portfolio_positions_schema,
    schedule_linked_order_monitor,
    upsert_portfolio_positions,
)
from app.trade_journal.available_funds import refresh_available_funds_snapshot


async def sync_portfolio_snapshot_after_order(conn: Any, iol_client: IOLClient) -> tuple[int, int]:
    """Sync portfolio positions snapshot after order submit."""
    await ensure_portfolio_positions_schema(conn)
    portfolio = await iol_client.get_portafolio()
    portfolio_upserted, portfolio_removed = await upsert_portfolio_positions(
        conn,
        portfolio,
        clear_missing=True,
    )
    return portfolio_upserted, portfolio_removed


async def sync_available_funds_after_order(
    conn: Any,
    iol_client: IOLClient,
    *,
    source: str,
    logger: logging.Logger,
) -> None:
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


async def schedule_linked_orders_monitor_event(
    *,
    conn: Any,
    stream_id: str,
    source: str,
    primary_side: str,
    body: StockBuyRequest | StockSellRequest,
    delay_seconds: int,
    poll_seconds: int,
    timeout_seconds: int,
) -> None:
    """Create persistent linked-order monitor and append schedule event."""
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
        delay_seconds=delay_seconds,
        poll_seconds=poll_seconds,
        timeout_seconds=timeout_seconds,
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
            "delay_seconds": delay_seconds,
            "poll_seconds": poll_seconds,
            "timeout_seconds": timeout_seconds,
            "orders": linked_orders_preview(body, primary_side=primary_side),
        },
        metadata={"source": source},
        expected_version=None,
    )

