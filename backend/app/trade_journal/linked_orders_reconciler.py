"""DB-backed reconciler for linked SL/TP logic (restart-safe)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Literal
from uuid import uuid4

import httpx

from app.db import get_pool
from app.iol_client import IOLClient
from app.services.trading_schedule import argentina_now, is_trading_session_open, next_trading_open_utc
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
TriggerKind = Literal["stop_loss", "take_profit"]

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
    """Extract operation id from variable broker payload shapes."""
    if not isinstance(result, dict):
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
        operation_id = _to_int(result.get(key))
        if operation_id is not None:
            return operation_id

    nested_candidates = (
        result.get("orden"),
        result.get("operacion"),
        result.get("data"),
    )
    for nested in nested_candidates:
        if isinstance(nested, dict):
            operation_id = _extract_operation_id(nested)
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


def _trigger_for_price(monitor: LinkedOrderMonitor, last_price: float) -> tuple[TriggerKind, float] | None:
    """Return triggered kind and threshold price (if any). Stop-loss has priority."""
    if last_price <= 0:
        return None

    sl = monitor.stop_loss_price
    tp = monitor.take_profit_price

    if monitor.primary_side == "buy":
        sl_hit = bool(monitor.stop_loss_enabled and sl is not None and last_price <= sl)
        tp_hit = bool(monitor.take_profit_enabled and tp is not None and last_price >= tp)
    else:
        sl_hit = bool(monitor.stop_loss_enabled and sl is not None and last_price >= sl)
        tp_hit = bool(monitor.take_profit_enabled and tp is not None and last_price <= tp)

    if sl_hit and sl is not None:
        return "stop_loss", float(sl)
    if tp_hit and tp is not None:
        return "take_profit", float(tp)
    return None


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


async def _process_existing_operations_monitor(monitor: LinkedOrderMonitor, *, iol_client: IOLClient) -> None:
    """
    Backward-compatible flow for old monitors where both orders were pre-submitted.
    """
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


async def _process_price_trigger_monitor(monitor: LinkedOrderMonitor, *, iol_client: IOLClient) -> None:
    """
    New flow:
    - do not pre-submit SL/TP;
    - poll live price;
    - when threshold is reached, submit exactly one linked order.
    """
    if _is_timeout(monitor):
        await _mark_timeout(monitor, reason="timeout_waiting_price_trigger")
        return

    now = datetime.now(timezone.utc)
    if not is_trading_session_open(now):
        next_open = next_trading_open_utc(now)
        local_now = argentina_now(now)
        local_next_open = argentina_now(next_open)
        await _append_event(
            stream_id=monitor.stream_id,
            source=f"{monitor.source}/linked/monitor",
            event_type="LinkedOrderDeferredMarketClosed",
            payload={
                "monitor_id": monitor.id,
                "symbol": monitor.symbol,
                "market": monitor.market,
                "plazo": monitor.plazo,
                "currency": monitor.currency,
                "now_argentina": local_now.isoformat(),
                "next_open_argentina": local_next_open.isoformat(),
            },
        )
        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="monitoring" if monitor.status == "monitoring" else "scheduled",
                next_check_at=next_open,
                attempts=monitor.attempts + 1,
                last_error="market_closed",
                lock_owner=None,
                lock_until=None,
            )
        return

    try:
        live_price = await iol_client.get_ticker_last_price(
            market=monitor.market,
            symbol=monitor.symbol,
        )
    except Exception as exc:
        live_price = None
        last_error = f"live_price_error: {_error_message(exc)}"
    else:
        last_error = None

    if live_price is None or live_price <= 0:
        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="monitoring" if monitor.status == "monitoring" else "scheduled",
                next_check_at=now + timedelta(seconds=monitor.poll_seconds),
                attempts=monitor.attempts + 1,
                last_error=last_error or "Live price unavailable",
                lock_owner=None,
                lock_until=None,
            )
        return

    if monitor.status == "scheduled":
        await _append_event(
            stream_id=monitor.stream_id,
            source=f"{monitor.source}/linked/monitor",
            event_type="LinkedOrdersMonitorStarted",
            payload={
                "monitor_id": monitor.id,
                "symbol": monitor.symbol,
                "market": monitor.market,
                "plazo": monitor.plazo,
                "currency": monitor.currency,
                "mode": "price_trigger",
                "poll_seconds": monitor.poll_seconds,
                "stop_loss_price": monitor.stop_loss_price,
                "take_profit_price": monitor.take_profit_price,
                "initial_price": live_price,
            },
        )

    trigger = _trigger_for_price(monitor, live_price)
    if trigger is None:
        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="monitoring",
                next_check_at=now + timedelta(seconds=monitor.poll_seconds),
                attempts=monitor.attempts + 1,
                last_error=None,
                lock_owner=None,
                lock_until=None,
            )
        return

    triggered_kind, threshold_price = trigger
    linked_side = _opposite_order_side(monitor.primary_side)
    submit_price = float(live_price)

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
            "triggered_kind": triggered_kind,
            "trigger_price": live_price,
            "threshold_price": threshold_price,
            "side": linked_side,
            "quantity": monitor.quantity,
        },
    )

    try:
        result = await _submit_order_by_side(
            iol_client,
            side=linked_side,
            market=monitor.market,
            symbol=monitor.symbol,
            quantity=monitor.quantity,
            price=submit_price,
            plazo=monitor.plazo,
            id_fuente=monitor.id_fuente,
        )
        operation_id = _extract_operation_id(result)
        if operation_id is None:
            raise RuntimeError(
                "Broker response has no operation id for "
                f"{triggered_kind} trigger order (result={result})"
            )
    except Exception as exc:
        error_text = _error_message(exc)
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
                "kind": triggered_kind,
                "side": linked_side,
                "quantity": monitor.quantity,
                "price": submit_price,
                "threshold_price": threshold_price,
                "trigger_price": live_price,
                "error": error_text,
            },
        )
        pool = get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await update_linked_order_monitor(
                conn,
                monitor.id,
                status="monitoring",
                next_check_at=now + timedelta(seconds=monitor.poll_seconds),
                attempts=monitor.attempts + 1,
                last_error=error_text,
                lock_owner=None,
                lock_until=None,
            )
        return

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
            "kind": triggered_kind,
            "side": linked_side,
            "quantity": monitor.quantity,
            "price": submit_price,
            "threshold_price": threshold_price,
            "trigger_price": live_price,
            "operation_id": operation_id,
            "result": result,
        },
    )

    pool = get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        update_kwargs: dict[str, Any] = {
            "status": "completed",
            "triggered_operation_id": operation_id,
            "next_check_at": now,
            "attempts": monitor.attempts + 1,
            "last_error": None,
            "lock_owner": None,
            "lock_until": None,
        }
        if triggered_kind == "stop_loss":
            update_kwargs["stop_loss_operation_id"] = operation_id
        else:
            update_kwargs["take_profit_operation_id"] = operation_id
        await update_linked_order_monitor(
            conn,
            monitor.id,
            **update_kwargs,
        )

    await _sync_post_linked_orders(monitor=monitor, iol_client=iol_client)


async def _process_monitor(
    monitor: LinkedOrderMonitor,
    *,
    iol_client: IOLClient,
) -> None:
    has_pre_submitted_orders = bool(monitor.stop_loss_operation_id or monitor.take_profit_operation_id)
    if has_pre_submitted_orders:
        await _process_existing_operations_monitor(monitor, iol_client=iol_client)
        return

    if monitor.status in ("scheduled", "monitoring"):
        await _process_price_trigger_monitor(monitor, iol_client=iol_client)
        return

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
