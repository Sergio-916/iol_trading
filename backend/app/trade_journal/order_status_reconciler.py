"""End-of-day broker order status reconciler for primary buy/sell operations."""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone
import json
import logging
from typing import Any

from app.db import get_pool
from app.iol_client import IOLClient
from app.services.trading_schedule import ARGENTINA_TZ, argentina_now, is_trading_session_open
from app.trade_journal.available_funds import refresh_available_funds_snapshot
from app.trade_journal.portfolio_positions import ensure_portfolio_positions_schema, upsert_portfolio_positions
from app.trade_journal.repository import TRADE_EVENTS_TABLE, append_trade_event

logger = logging.getLogger(__name__)

DEFAULT_ORDER_STATUS_IDLE_SLEEP_SECONDS = 600.0
DEFAULT_ORDER_STATUS_INTRADAY_IDLE_SLEEP_SECONDS = 120.0
DEFAULT_ORDER_STATUS_BATCH_LIMIT = 100
DEFAULT_ORDER_STATUS_LOOKBACK_DAYS = 7
DEFAULT_ORDER_STATUS_EOD_GRACE_MINUTES = 15


def _error_message(exc: Exception) -> str:
    return str(exc)


def _extract_status(detail: dict[str, Any]) -> str:
    for key in ("estadoActual", "estado", "estadoDescripcion", "descripcionEstado"):
        value = detail.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return ""


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_payload_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _to_int(value: Any) -> int | None:
    try:
        if value is None:
            return None
        parsed = int(value)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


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


def _latest_reconciliation_cutoff_utc(
    now_utc: datetime,
    *,
    eod_grace_minutes: int,
) -> datetime:
    """
    Return latest cutoff instant for orders eligible to reconcile.
    We only reconcile after trading close + grace.
    """
    local_now = argentina_now(now_utc)
    close_dt_local = datetime.combine(local_now.date(), time(17, 0), tzinfo=ARGENTINA_TZ)
    cutoff_local = close_dt_local + timedelta(minutes=max(0, eod_grace_minutes))

    if local_now >= cutoff_local and local_now.weekday() < 5:
        return cutoff_local.astimezone(timezone.utc)

    probe = local_now.date() - timedelta(days=1)
    while probe.weekday() >= 5:
        probe -= timedelta(days=1)
    prev_close_local = datetime.combine(probe, time(17, 0), tzinfo=ARGENTINA_TZ)
    prev_cutoff_local = prev_close_local + timedelta(minutes=max(0, eod_grace_minutes))
    return prev_cutoff_local.astimezone(timezone.utc)


async def _load_due_order_candidates(
    *,
    conn,
    cutoff_utc: datetime,
    lookback_days: int,
    limit: int,
    event_types: tuple[str, ...] = ("StockBuyExecuted", "StockSellExecuted", "LinkedOrderSubmitted"),
) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        f'''
        WITH executed AS (
            SELECT
                id,
                stream_id,
                event_time,
                event_type,
                payload,
                CASE
                    WHEN COALESCE(
                        payload->>'operation_id',
                        payload->>'broker_operation_id',
                        payload #>> '{{result,numeroOperacion}}',
                        payload #>> '{{result,idOperacion}}',
                        payload #>> '{{result,operationId}}',
                        payload #>> '{{result,id}}',
                        payload #>> '{{result,numero}}',
                        payload #>> '{{result,nroOperacion}}',
                        payload #>> '{{order_result,numeroOperacion}}',
                        payload #>> '{{order_result,idOperacion}}',
                        payload #>> '{{order_result,operationId}}',
                        payload #>> '{{order_result,id}}',
                        payload #>> '{{order_result,numero}}',
                        payload #>> '{{order_result,nroOperacion}}'
                    ) ~ '^[0-9]+$'
                    THEN COALESCE(
                        payload->>'operation_id',
                        payload->>'broker_operation_id',
                        payload #>> '{{result,numeroOperacion}}',
                        payload #>> '{{result,idOperacion}}',
                        payload #>> '{{result,operationId}}',
                        payload #>> '{{result,id}}',
                        payload #>> '{{result,numero}}',
                        payload #>> '{{result,nroOperacion}}',
                        payload #>> '{{order_result,numeroOperacion}}',
                        payload #>> '{{order_result,idOperacion}}',
                        payload #>> '{{order_result,operationId}}',
                        payload #>> '{{order_result,id}}',
                        payload #>> '{{order_result,numero}}',
                        payload #>> '{{order_result,nroOperacion}}'
                    )::bigint
                    ELSE NULL
                END AS operation_id
            FROM "{TRADE_EVENTS_TABLE}"
            WHERE event_type = ANY($4::text[])
              AND event_time >= now() - ($1::int * interval '1 day')
              AND event_time <= $2
        ),
        reconciled AS (
            SELECT DISTINCT
                CASE
                    WHEN COALESCE(
                        payload->>'operation_id',
                        payload->>'broker_operation_id',
                        payload #>> '{{result,numeroOperacion}}',
                        payload #>> '{{result,idOperacion}}',
                        payload #>> '{{result,operationId}}',
                        payload #>> '{{result,id}}',
                        payload #>> '{{result,numero}}',
                        payload #>> '{{result,nroOperacion}}',
                        payload #>> '{{order_result,numeroOperacion}}',
                        payload #>> '{{order_result,idOperacion}}',
                        payload #>> '{{order_result,operationId}}',
                        payload #>> '{{order_result,id}}',
                        payload #>> '{{order_result,numero}}',
                        payload #>> '{{order_result,nroOperacion}}'
                    ) ~ '^[0-9]+$'
                    THEN COALESCE(
                        payload->>'operation_id',
                        payload->>'broker_operation_id',
                        payload #>> '{{result,numeroOperacion}}',
                        payload #>> '{{result,idOperacion}}',
                        payload #>> '{{result,operationId}}',
                        payload #>> '{{result,id}}',
                        payload #>> '{{result,numero}}',
                        payload #>> '{{result,nroOperacion}}',
                        payload #>> '{{order_result,numeroOperacion}}',
                        payload #>> '{{order_result,idOperacion}}',
                        payload #>> '{{order_result,operationId}}',
                        payload #>> '{{order_result,id}}',
                        payload #>> '{{order_result,numero}}',
                        payload #>> '{{order_result,nroOperacion}}'
                    )::bigint
                    ELSE NULL
                END AS operation_id
            FROM "{TRADE_EVENTS_TABLE}"
            WHERE event_type = 'StockOrderReconciled'
              AND event_time >= now() - ($1::int * interval '1 day')
        )
        SELECT
            e.id,
            e.stream_id,
            e.event_time,
            e.event_type,
            e.operation_id,
            e.payload
        FROM executed e
        LEFT JOIN reconciled r
          ON r.operation_id = e.operation_id
        WHERE e.operation_id IS NOT NULL
          AND r.operation_id IS NULL
        ORDER BY e.event_time, e.id
        LIMIT $3
        ''',
        max(1, lookback_days),
        cutoff_utc,
        max(1, limit),
        list(event_types),
    )
    return [
        {
            "event_id": int(row["id"]),
            "stream_id": str(row["stream_id"]),
            "event_type": str(row["event_type"]),
            "event_time": row["event_time"],
            "operation_id": int(row["operation_id"]),
            "payload": _to_payload_dict(row["payload"]),
        }
        for row in rows
    ]


async def _complete_linked_monitors_for_stream(
    *,
    conn,
    stream_id: str,
    reason: str,
) -> int:
    result = await conn.execute(
        '''
        UPDATE linked_order_monitors
        SET
            status = 'completed',
            next_check_at = now(),
            last_error = $2,
            lock_owner = NULL,
            lock_until = NULL,
            updated_at = now()
        WHERE stream_id = $1
          AND status IN ('scheduled', 'monitoring')
        ''',
        stream_id,
        reason,
    )
    try:
        return int(str(result).split()[-1])
    except Exception:
        return 0


async def _sleep_or_stop(stop_event: asyncio.Event, timeout_seconds: float) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=max(0.1, timeout_seconds))
    except asyncio.TimeoutError:
        return


async def run_order_status_reconciler(
    *,
    stop_event: asyncio.Event,
    iol_client: IOLClient,
    idle_sleep_seconds: float = DEFAULT_ORDER_STATUS_IDLE_SLEEP_SECONDS,
    intraday_idle_sleep_seconds: float = DEFAULT_ORDER_STATUS_INTRADAY_IDLE_SLEEP_SECONDS,
    batch_limit: int = DEFAULT_ORDER_STATUS_BATCH_LIMIT,
    lookback_days: int = DEFAULT_ORDER_STATUS_LOOKBACK_DAYS,
    eod_grace_minutes: int = DEFAULT_ORDER_STATUS_EOD_GRACE_MINUTES,
) -> None:
    """
    Reconcile broker status for primary buy/sell orders after EOD.
    Adds StockOrderReconciled events and closes linked monitors when primary order is terminal not-filled.
    """
    logger.info("Order status reconciler started")
    while not stop_event.is_set():
        now_utc = datetime.now(timezone.utc)
        trading_open = is_trading_session_open(now_utc)
        sleep_seconds = intraday_idle_sleep_seconds if trading_open else idle_sleep_seconds

        pool = get_pool()
        if pool is None:
            await _sleep_or_stop(stop_event, sleep_seconds)
            continue

        if trading_open:
            # Intraday pass: reconcile only linked orders so TP/SL fills are visible quickly.
            cutoff = now_utc
            event_types = ("LinkedOrderSubmitted",)
        else:
            # EOD pass: reconcile all primary and linked orders up to close+grace cutoff.
            cutoff = _latest_reconciliation_cutoff_utc(
                now_utc,
                eod_grace_minutes=eod_grace_minutes,
            )
            event_types = ("StockBuyExecuted", "StockSellExecuted", "LinkedOrderSubmitted")

        any_position_sync_needed = False
        try:
            async with pool.acquire() as conn:
                candidates = await _load_due_order_candidates(
                    conn=conn,
                    cutoff_utc=cutoff,
                    lookback_days=lookback_days,
                    limit=batch_limit,
                    event_types=event_types,
                )
        except Exception:
            logger.exception("Order status reconciler failed while loading candidates")
            await _sleep_or_stop(stop_event, sleep_seconds)
            continue

        if not candidates:
            await _sleep_or_stop(stop_event, sleep_seconds)
            continue

        for candidate in candidates:
            operation_id = candidate["operation_id"]
            try:
                detail = await iol_client.get_operacion(operation_id)
            except Exception as exc:
                logger.warning(
                    "Order status reconciler: get_operacion failed operation_id=%s error=%s",
                    operation_id,
                    _error_message(exc),
                )
                continue

            status_text = _extract_status(detail)
            terminal = _is_terminal_status(status_text)
            filled = _is_operation_filled(detail, status_text)
            stream_id = candidate["stream_id"]
            if not terminal:
                logger.info(
                    "Order status reconciler: operation still non-terminal, keep waiting "
                    "(operation_id=%s status=%s)",
                    operation_id,
                    status_text or "unknown",
                )
                continue

            try:
                async with pool.acquire() as conn:
                    await append_trade_event(
                        conn=conn,
                        stream_id=stream_id,
                        event_type="StockOrderReconciled",
                        payload={
                            "broker_operation_id": operation_id,
                            "status": status_text,
                            "terminal": terminal,
                            "filled": filled,
                            "source_event_type": candidate["event_type"],
                            "source_event_id": candidate["event_id"],
                            "symbol": candidate["payload"].get("symbol"),
                            "market": candidate["payload"].get("market"),
                            "plazo": candidate["payload"].get("plazo"),
                            "currency": candidate["payload"].get("currency"),
                            "detail": detail,
                        },
                        metadata={"source": "order_status_reconciler"},
                        expected_version=None,
                    )

                    if terminal and filled and candidate["event_type"] == "LinkedOrderSubmitted":
                        payload = candidate["payload"]
                        side_raw = str(payload.get("side", "")).strip().lower()
                        side = "buy" if side_raw == "buy" else "sell"
                        synthetic_event_type = "StockBuyExecuted" if side == "buy" else "StockSellExecuted"
                        linked_kind_raw = str(payload.get("kind", "")).strip().lower()
                        linked_kind = (
                            "stop_loss"
                            if linked_kind_raw in {"stop_loss", "stoploss", "sl"}
                            else "take_profit"
                            if linked_kind_raw in {"take_profit", "takeprofit", "tp"}
                            else "linked"
                        )

                        quantity = _to_float(payload.get("quantity"))
                        if quantity is None or quantity <= 0:
                            quantity = _to_float(detail.get("cantidad"))
                        price = _to_float(payload.get("price"))
                        if price is None or price <= 0:
                            price = _to_float(detail.get("precio"))

                        if quantity is not None and quantity > 0 and price is not None and price > 0:
                            await append_trade_event(
                                conn=conn,
                                stream_id=stream_id,
                                event_type=synthetic_event_type,
                                payload={
                                    "symbol": payload.get("symbol") or detail.get("simbolo"),
                                    "market": payload.get("market") or detail.get("mercado"),
                                    "plazo": payload.get("plazo") or detail.get("plazo"),
                                    "currency": payload.get("currency") or detail.get("moneda"),
                                    "execution_kind": linked_kind,
                                    "linked_order_kind": linked_kind,
                                    "execution_source": "linked_order",
                                    "quantity": quantity,
                                    "price": price,
                                    "broker_operation_id": operation_id,
                                    "order_result": {
                                        "numeroOperacion": operation_id,
                                        "source": "linked_order",
                                        "reconciled_status": status_text,
                                    },
                                },
                                metadata={"source": "order_status_reconciler/linked"},
                                expected_version=None,
                            )

                    if terminal and filled:
                        any_position_sync_needed = True
                    if terminal and not filled:
                        updated = await _complete_linked_monitors_for_stream(
                            conn=conn,
                            stream_id=stream_id,
                            reason=f"primary_order_terminal_not_filled:{status_text or 'unknown'}",
                        )
                        if updated > 0:
                            await append_trade_event(
                                conn=conn,
                                stream_id=stream_id,
                                event_type="LinkedOrdersMonitorStopped",
                                payload={
                                    "reason": "primary_order_terminal_not_filled",
                                    "status": status_text,
                                    "broker_operation_id": operation_id,
                                    "updated_monitors": updated,
                                },
                                metadata={"source": "order_status_reconciler"},
                                expected_version=None,
                            )
                        any_position_sync_needed = True
            except Exception:
                logger.exception(
                    "Order status reconciler failed to persist reconciliation for operation_id=%s",
                    operation_id,
                )

        if any_position_sync_needed:
            try:
                async with pool.acquire() as conn:
                    await ensure_portfolio_positions_schema(conn)
                    portfolio = await iol_client.get_portafolio()
                    await upsert_portfolio_positions(conn, portfolio, clear_missing=True)
                    await refresh_available_funds_snapshot(
                        conn,
                        iol_client,
                        source="order_status_reconciler",
                    )
            except Exception:
                logger.exception("Order status reconciler failed to refresh snapshots")

        await _sleep_or_stop(stop_event, sleep_seconds)

    logger.info("Order status reconciler stopped")
