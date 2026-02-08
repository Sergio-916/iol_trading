"""DB-backed reconciler for linked SL/TP orders (restart-safe)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Literal
from uuid import uuid4

import httpx

from app.db import get_pool
from app.iol_client import IOLClient
from app.trade_journal.available_funds import refresh_available_funds_snapshot
from app.trade_journal.linked_order_monitors import (
    LinkedOrderMonitor,
    claim_due_linked_order_monitors,
    update_linked_order_monitor,
)
from app.trade_journal.portfolio_positions import ensure_portfolio_positions_schema, upsert_portfolio_positions
from app.trade_journal.repository import append_trade_event

logger = logging.getLogger(__name__)

OrderSide = Literal["buy", "sell"]
DEFAULT_RECONCILER_IDLE_SLEEP_SECONDS = 2.0
DEFAULT_RECONCILER_CLAIM_LIMIT = 20


def _to_int(value: Any) -> int | None:
    try:
        if value is None:
            return None
        parsed = int(value)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _error_message(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{exc.response.status_code} {exc.response.text[:300]}"
    return str(exc)


def _extract_operation_id(result: dict[str, Any] | None) -> int | None:
    if not isinstance(result, dict):
        return None
    for key in ("numeroOperacion", "idOperacion", "operationId", "id"):
        operation_id = _to_int(result.get(key))
        if operation_id is not None:
            return operation_id
    nested = result.get("orden")
    if isinstance(nested, dict):
        for key in ("numeroOperacion", "idOperacion", "operationId", "id"):
            operation_id = _to_int(nested.get(key))
            if operation_id is not None:
                return operation_id
    return None


def _extract_status(detail: dict[str, Any]) -> str:
    for key in ("estadoActual", "estado", "estadoDescripcion", "descripcionEstado"):
        value = detail.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return ""


def _is_terminal_status(status_text: str) -> bool:
    return any(token in status_text for token in ("terminad", "cancel", "rechaz", "anulad", "vencid", "expir"))


def _is_filled_status(status_text: str) -> bool:
    if any(token in status_text for token in ("cancel", "rechaz", "anulad", "vencid", "expir")):
        return False
    return any(token in status_text for token in ("ejecut", "concret", "cumpl", "operad", "terminad"))


def _is_operation_filled(detail: dict[str, Any], status_text: str) -> bool:
    if _is_filled_status(status_text):
        return True
    executed = None
    for key in ("cantidadOperada", "cantidadEjecutada", "cantidadCumplida", "cantidadConcertada"):
        executed = _to_float(detail.get(key))
        if executed is not None:
            break
    return bool(executed is not None and executed > 0)


def _opposite_order_side(side: str) -> OrderSide:
    return "sell" if side == "buy" else "buy"


async def _submit_order_by_side(
    iol_client: IOLClient,
    *,
    side: OrderSide,
    market: str,
    symbol: str,
    quantity: int,
    price: float,
    plazo: str,
    id_fuente: int,
) -> dict[str, Any]:
    if side == "buy":
        return await iol_client.buy_stock(
            market=market,
            symbol=symbol,
            quantity=quantity,
            price=price,
            plazo=plazo,
            tipo_orden="precioLimite",
            monto=0,
            id_fuente=id_fuente,
        )
    return await iol_client.sell_stock(
        market=market,
        symbol=symbol,
        quantity=quantity,
        price=price,
        plazo=plazo,
        tipo_orden="precioLimite",
        monto=0,
        id_fuente=id_fuente,
    )


async def _append_event(
    *,
    stream_id: str,
    source: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    pool = get_pool()
    if pool is None:
        logger.error("DB pool not initialized, event %s skipped", event_type)
        return
    async with pool.acquire() as conn:
        await append_trade_event(
            conn=conn,
            stream_id=stream_id,
            event_type=event_type,
            payload=payload,
            metadata={"source": source},
            expected_version=None,
        )


async def _sync_post_linked_orders(
    *,
    monitor: LinkedOrderMonitor,
    iol_client: IOLClient,
) -> None:
    pool = get_pool()
    if pool is None:
        return
    try:
        async with pool.acquire() as conn:
            await ensure_portfolio_positions_schema(conn)
            portfolio = await iol_client.get_portafolio()
            portfolio_upserted, portfolio_removed = await upsert_portfolio_positions(
                conn,
                portfolio,
                clear_missing=True,
            )
            await refresh_available_funds_snapshot(
                conn,
                iol_client,
                source=f"{monitor.source}/linked",
            )
            await append_trade_event(
                conn=conn,
                stream_id=monitor.stream_id,
                event_type="LinkedOrdersPostSyncDone",
                payload={
                    "symbol": monitor.symbol,
                    "market": monitor.market,
                    "plazo": monitor.plazo,
                    "currency": monitor.currency,
                    "portfolio_upserted": portfolio_upserted,
                    "portfolio_removed": portfolio_removed,
                },
                metadata={"source": f"{monitor.source}/linked"},
                expected_version=None,
            )
    except Exception as exc:
        await _append_event(
            stream_id=monitor.stream_id,
            source=f"{monitor.source}/linked",
            event_type="LinkedOrdersPostSyncFailed",
            payload={
                "symbol": monitor.symbol,
                "market": monitor.market,
                "plazo": monitor.plazo,
                "currency": monitor.currency,
                "error": _error_message(exc),
            },
        )


def _is_timeout(monitor: LinkedOrderMonitor) -> bool:
    return monitor.timeout_at is not None and datetime.now(timezone.utc) >= monitor.timeout_at


async def _mark_timeout(monitor: LinkedOrderMonitor, *, reason: str) -> None:
    pool = get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await update_linked_order_monitor(
            conn,
            monitor.id,
            status="timeout",
            next_check_at=datetime.now(timezone.utc),
            last_error=reason,
            attempts=monitor.attempts + 1,
            lock_owner=None,
            lock_until=None,
        )
    await _append_event(
        stream_id=monitor.stream_id,
        source=f"{monitor.source}/linked/monitor",
        event_type="LinkedOrdersMonitorTimeout",
        payload={
            "symbol": monitor.symbol,
            "market": monitor.market,
            "plazo": monitor.plazo,
            "currency": monitor.currency,
            "timeout_at": monitor.timeout_at.isoformat() if monitor.timeout_at else None,
            "reason": reason,
        },
    )


async def _process_scheduled_monitor(monitor: LinkedOrderMonitor, *, iol_client: IOLClient, owner: str) -> None:
    if _is_timeout(monitor):
        await _mark_timeout(monitor, reason="timeout_before_submission")
        return

    linked_side = _opposite_order_side(monitor.primary_side)
    sl_op_id = monitor.stop_loss_operation_id
    tp_op_id = monitor.take_profit_operation_id
    had_success = False
    last_error: str | None = None

    if monitor.stop_loss_enabled and sl_op_id is None and monitor.stop_loss_price is not None:
        try:
            result = await _submit_order_by_side(
                iol_client,
                side=linked_side,
                market=monitor.market,
                symbol=monitor.symbol,
                quantity=monitor.quantity,
                price=monitor.stop_loss_price,
                plazo=monitor.plazo,
                id_fuente=monitor.id_fuente,
            )
            operation_id = _extract_operation_id(result)
            if operation_id is None:
                raise RuntimeError("Broker response has no operation id for stop_loss order")
            sl_op_id = operation_id
            had_success = True
            await _append_event(
                stream_id=monitor.stream_id,
                source=monitor.source,
                event_type="LinkedOrderSubmitted",
                payload={
                    "monitor_id": monitor.id,
                    "symbol": monitor.symbol,
                    "market": monitor.market,
                    "plazo": monitor.plazo,
                    "currency": monitor.currency,
                    "kind": "stop_loss",
                    "side": linked_side,
                    "quantity": monitor.quantity,
                    "price": monitor.stop_loss_price,
                    "operation_id": operation_id,
                    "result": result,
                },
            )
        except Exception as exc:
            last_error = _error_message(exc)
            await _append_event(
                stream_id=monitor.stream_id,
                source=monitor.source,
                event_type="LinkedOrderFailed",
                payload={
                    "monitor_id": monitor.id,
                    "symbol": monitor.symbol,
                    "market": monitor.market,
                    "plazo": monitor.plazo,
                    "currency": monitor.currency,
                    "kind": "stop_loss",
                    "side": linked_side,
                    "quantity": monitor.quantity,
                    "price": monitor.stop_loss_price,
                    "error": last_error,
                },
            )

    if monitor.take_profit_enabled and tp_op_id is None and monitor.take_profit_price is not None:
        try:
            result = await _submit_order_by_side(
                iol_client,
                side=linked_side,
                market=monitor.market,
                symbol=monitor.symbol,
                quantity=monitor.quantity,
                price=monitor.take_profit_price,
                plazo=monitor.plazo,
                id_fuente=monitor.id_fuente,
            )
            operation_id = _extract_operation_id(result)
            if operation_id is None:
                raise RuntimeError("Broker response has no operation id for take_profit order")
            tp_op_id = operation_id
            had_success = True
            await _append_event(
                stream_id=monitor.stream_id,
                source=monitor.source,
                event_type="LinkedOrderSubmitted",
                payload={
                    "monitor_id": monitor.id,
                    "symbol": monitor.symbol,
                    "market": monitor.market,
                    "plazo": monitor.plazo,
                    "currency": monitor.currency,
                    "kind": "take_profit",
                    "side": linked_side,
                    "quantity": monitor.quantity,
                    "price": monitor.take_profit_price,
                    "operation_id": operation_id,
                    "result": result,
                },
            )
        except Exception as exc:
            last_error = _error_message(exc)
            await _append_event(
                stream_id=monitor.stream_id,
                source=monitor.source,
                event_type="LinkedOrderFailed",
                payload={
                    "monitor_id": monitor.id,
                    "symbol": monitor.symbol,
                    "market": monitor.market,
                    "plazo": monitor.plazo,
                    "currency": monitor.currency,
                    "kind": "take_profit",
                    "side": linked_side,
                    "quantity": monitor.quantity,
                    "price": monitor.take_profit_price,
                    "error": last_error,
                },
            )

    sl_ready = (not monitor.stop_loss_enabled) or (sl_op_id is not None)
    tp_ready = (not monitor.take_profit_enabled) or (tp_op_id is not None)
    now = datetime.now(timezone.utc)

    pool = get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        if sl_ready and tp_ready:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="monitoring",
                stop_loss_operation_id=sl_op_id,
                take_profit_operation_id=tp_op_id,
                next_check_at=now + timedelta(seconds=monitor.poll_seconds),
                attempts=monitor.attempts + 1,
                last_error=None,
                lock_owner=None,
                lock_until=None,
            )
            await append_trade_event(
                conn=conn,
                stream_id=monitor.stream_id,
                event_type="LinkedOrdersMonitorStarted",
                payload={
                    "monitor_id": monitor.id,
                    "symbol": monitor.symbol,
                    "market": monitor.market,
                    "plazo": monitor.plazo,
                    "currency": monitor.currency,
                    "poll_seconds": monitor.poll_seconds,
                    "stop_loss_operation_id": sl_op_id,
                    "take_profit_operation_id": tp_op_id,
                },
                metadata={"source": f"{monitor.source}/linked/monitor"},
                expected_version=None,
            )
        else:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="scheduled",
                stop_loss_operation_id=sl_op_id,
                take_profit_operation_id=tp_op_id,
                next_check_at=now + timedelta(seconds=monitor.poll_seconds),
                attempts=monitor.attempts + 1,
                last_error=last_error,
                lock_owner=None,
                lock_until=None,
            )

    if had_success:
        await _sync_post_linked_orders(monitor=monitor, iol_client=iol_client)


async def _process_monitoring_monitor(monitor: LinkedOrderMonitor, *, iol_client: IOLClient) -> None:
    if _is_timeout(monitor):
        await _mark_timeout(monitor, reason="monitor_timeout")
        return

    operation_states: list[dict[str, Any]] = []
    for kind, operation_id in (
        ("stop_loss", monitor.stop_loss_operation_id),
        ("take_profit", monitor.take_profit_operation_id),
    ):
        if operation_id is None:
            continue
        try:
            detail = await iol_client.get_operacion(operation_id)
            status_text = _extract_status(detail)
            operation_states.append(
                {
                    "operation_id": operation_id,
                    "kind": kind,
                    "status": status_text,
                    "filled": _is_operation_filled(detail, status_text),
                    "terminal": _is_terminal_status(status_text),
                }
            )
        except Exception as exc:
            logger.warning(
                "Linked monitor %s: operation status fetch failed for %s (%s)",
                monitor.id,
                operation_id,
                _error_message(exc),
            )

    if not operation_states:
        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="monitoring",
                next_check_at=datetime.now(timezone.utc) + timedelta(seconds=monitor.poll_seconds),
                attempts=monitor.attempts + 1,
                last_error="No operation states fetched",
                lock_owner=None,
                lock_until=None,
            )
        return

    triggered = next((state for state in operation_states if state["filled"]), None)
    if triggered is not None:
        await _append_event(
            stream_id=monitor.stream_id,
            source=f"{monitor.source}/linked/monitor",
            event_type="LinkedOrderTriggered",
            payload={
                "monitor_id": monitor.id,
                "symbol": monitor.symbol,
                "market": monitor.market,
                "plazo": monitor.plazo,
                "currency": monitor.currency,
                "triggered_operation_id": triggered["operation_id"],
                "triggered_kind": triggered["kind"],
                "triggered_status": triggered["status"],
            },
        )

        for candidate in operation_states:
            if candidate["operation_id"] == triggered["operation_id"] or candidate["terminal"]:
                continue
            try:
                cancel_result = await iol_client.cancel_operacion(candidate["operation_id"])
                await _append_event(
                    stream_id=monitor.stream_id,
                    source=f"{monitor.source}/linked/monitor",
                    event_type="LinkedOrderCounterpartCancelSubmitted",
                    payload={
                        "monitor_id": monitor.id,
                        "symbol": monitor.symbol,
                        "market": monitor.market,
                        "plazo": monitor.plazo,
                        "currency": monitor.currency,
                        "operation_id": candidate["operation_id"],
                        "kind": candidate["kind"],
                        "status_before_cancel": candidate["status"],
                        "cancel_result": cancel_result,
                    },
                )
            except Exception as exc:
                await _append_event(
                    stream_id=monitor.stream_id,
                    source=f"{monitor.source}/linked/monitor",
                    event_type="LinkedOrderCounterpartCancelFailed",
                    payload={
                        "monitor_id": monitor.id,
                        "symbol": monitor.symbol,
                        "market": monitor.market,
                        "plazo": monitor.plazo,
                        "currency": monitor.currency,
                        "operation_id": candidate["operation_id"],
                        "kind": candidate["kind"],
                        "status_before_cancel": candidate["status"],
                        "error": _error_message(exc),
                    },
                )

        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="completed",
                triggered_operation_id=triggered["operation_id"],
                next_check_at=datetime.now(timezone.utc),
                attempts=monitor.attempts + 1,
                last_error=None,
                lock_owner=None,
                lock_until=None,
            )
        return

    if all(item["terminal"] for item in operation_states):
        await _append_event(
            stream_id=monitor.stream_id,
            source=f"{monitor.source}/linked/monitor",
            event_type="LinkedOrdersMonitorStopped",
            payload={
                "monitor_id": monitor.id,
                "symbol": monitor.symbol,
                "market": monitor.market,
                "plazo": monitor.plazo,
                "currency": monitor.currency,
                "reason": "all_terminal",
                "operations": operation_states,
            },
        )
        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="completed",
                next_check_at=datetime.now(timezone.utc),
                attempts=monitor.attempts + 1,
                last_error=None,
                lock_owner=None,
                lock_until=None,
            )
        return

    pool = get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await update_linked_order_monitor(
            conn,
            monitor.id,
            status="monitoring",
            next_check_at=datetime.now(timezone.utc) + timedelta(seconds=monitor.poll_seconds),
            attempts=monitor.attempts + 1,
            last_error=None,
            lock_owner=None,
            lock_until=None,
        )


async def _process_monitor(
    monitor: LinkedOrderMonitor,
    *,
    iol_client: IOLClient,
    owner: str,
) -> None:
    if monitor.status == "scheduled":
        await _process_scheduled_monitor(monitor, iol_client=iol_client, owner=owner)
    elif monitor.status == "monitoring":
        await _process_monitoring_monitor(monitor, iol_client=iol_client)
    else:
        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                lock_owner=None,
                lock_until=None,
            )


async def _sleep_or_stop(stop_event: asyncio.Event, timeout_seconds: float) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=max(0.1, timeout_seconds))
    except asyncio.TimeoutError:
        return


async def run_linked_orders_reconciler(
    *,
    stop_event: asyncio.Event,
    iol_client: IOLClient,
    claim_limit: int = DEFAULT_RECONCILER_CLAIM_LIMIT,
    idle_sleep_seconds: float = DEFAULT_RECONCILER_IDLE_SLEEP_SECONDS,
) -> None:
    """
    Main reconciler loop.
    Picks due monitor rows from DB, processes them, and updates state atomically.
    """
    owner = f"linked-orders-reconciler-{uuid4().hex[:10]}"
    logger.info("Linked orders reconciler started: owner=%s", owner)
    while not stop_event.is_set():
        pool = get_pool()
        if pool is None:
            await _sleep_or_stop(stop_event, idle_sleep_seconds)
            continue

        try:
            async with pool.acquire() as conn:
                due_monitors = await claim_due_linked_order_monitors(
                    conn,
                    owner=owner,
                    limit=claim_limit,
                )
        except Exception:
            logger.exception("Failed to claim linked order monitors")
            await _sleep_or_stop(stop_event, idle_sleep_seconds)
            continue

        if not due_monitors:
            await _sleep_or_stop(stop_event, idle_sleep_seconds)
            continue

        for monitor in due_monitors:
            if stop_event.is_set():
                break
            try:
                await _process_monitor(
                    monitor,
                    iol_client=iol_client,
                    owner=owner,
                )
            except Exception as exc:
                logger.exception("Linked monitor processing failed: monitor_id=%s", monitor.id)
                try:
                    async with pool.acquire() as conn:
                        await update_linked_order_monitor(
                            conn,
                            monitor.id,
                            status=monitor.status if monitor.status in ("scheduled", "monitoring") else "error",
                            next_check_at=datetime.now(timezone.utc) + timedelta(seconds=monitor.poll_seconds),
                            attempts=monitor.attempts + 1,
                            last_error=_error_message(exc),
                            lock_owner=None,
                            lock_until=None,
                        )
                except Exception:
                    logger.exception("Failed to persist monitor failure state: monitor_id=%s", monitor.id)

    logger.info("Linked orders reconciler stopped: owner=%s", owner)
