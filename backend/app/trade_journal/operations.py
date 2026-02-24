"""Trade journal operations projection grouped as buy->sell deals."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import math
from typing import Any, Literal

import asyncpg

from app.trade_journal.repository import TRADE_EVENTS_TABLE

TradeSide = Literal["buy", "sell"]
Profitability = Literal["profit", "loss", "breakeven", "open"]
ExecutionKind = Literal["manual", "stop_loss", "take_profit", "linked"]
DealStatus = Literal["open", "closed"]

_EEUU_MARKET_CODES = {"nyse", "nasdaq", "amex", "2", "3", "4"}


@dataclass
class _OpenLot:
    stream_id: str
    open_event_id: int
    open_stream_version: int
    opened_at: Any
    symbol: str
    market: str
    plazo: str
    currency: str
    remaining_quantity: float
    entry_price: float
    unit_cost: float
    execution_kind: ExecutionKind
    bootstrap: bool
    bootstrap_reason: str | None
    broker_operation_id: int | None
    broker_status: str | None
    broker_terminal: bool | None
    broker_filled: bool | None


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    try:
        if value is None:
            return None
        parsed = int(value)
        return parsed if parsed > 0 else None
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


def _extract_operation_id(payload: dict[str, Any]) -> int | None:
    if not isinstance(payload, dict):
        return None
    direct = _to_int(payload.get("broker_operation_id"))
    if direct is not None:
        return direct

    order_result = payload.get("order_result")
    if not isinstance(order_result, dict):
        return None

    for key in (
        "numeroOperacion",
        "idOperacion",
        "operationId",
        "id",
        "numero",
        "nroOperacion",
    ):
        operation_id = _to_int(order_result.get(key))
        if operation_id is not None:
            return operation_id
    return None


def _normalize_market(value: str) -> str:
    return (value or "").strip().lower().replace("-", "").replace("_", "")


def _normalize_currency(value: str) -> str:
    raw = (value or "").strip().lower().replace("-", "").replace("_", "")
    if raw in {"ars", "pesoargentino", "pesosargentinos", "peso"}:
        return "ARS"
    if raw in {"usd", "dolarestadounidense", "dolaresestadounidenses", "usdolars"}:
        return "USD"
    return (value or "").strip().upper()


def _scope_matches(market: str, market_scope: str | None) -> bool:
    if market_scope is None:
        return True
    market_norm = _normalize_market(market)
    if market_scope == "eeuu":
        return market_norm in _EEUU_MARKET_CODES
    if market_scope == "argentina":
        return market_norm not in _EEUU_MARKET_CODES
    return True


def _profitability_from_realized(realized: float | None) -> Profitability:
    if realized is None:
        return "open"
    if realized > 1e-9:
        return "profit"
    if realized < -1e-9:
        return "loss"
    return "breakeven"


def _extract_reconciled_status(payload: dict[str, Any]) -> tuple[str | None, bool | None, bool | None]:
    if not isinstance(payload, dict):
        return None, None, None
    status = payload.get("status")
    broker_status = status.strip() if isinstance(status, str) and status.strip() else None
    terminal = payload.get("terminal")
    filled = payload.get("filled")
    return (
        broker_status,
        bool(terminal) if isinstance(terminal, bool) else None,
        bool(filled) if isinstance(filled, bool) else None,
    )


def _extract_execution_kind(payload: dict[str, Any]) -> ExecutionKind:
    if not isinstance(payload, dict):
        return "manual"

    raw = str(
        payload.get("execution_kind")
        or payload.get("linked_order_kind")
        or payload.get("kind")
        or ""
    ).strip().lower()
    if raw in {"stop_loss", "stoploss", "sl"}:
        return "stop_loss"
    if raw in {"take_profit", "takeprofit", "tp"}:
        return "take_profit"
    if raw in {"linked", "linked_order"}:
        return "linked"
    return "manual"


def _commission_for_quantity(total_commission: float, total_quantity: float, quantity: float) -> float:
    if total_quantity <= 0 or quantity <= 0:
        return 0.0
    return max(0.0, total_commission) * (quantity / total_quantity)


def _make_deal_id(*parts: Any) -> str:
    return ":".join(str(part) for part in parts)


def _pick_lot_index(lots: list[_OpenLot], *, prefer_bootstrap: bool) -> int:
    if not lots:
        return 0
    for idx, lot in enumerate(lots):
        if lot.bootstrap is prefer_bootstrap:
            return idx
    return 0


async def load_trade_journal_operations(
    conn: asyncpg.Connection,
    *,
    market_scope: Literal["argentina", "eeuu"] | None = None,
    limit: int = 300,
    lookback_days: int = 365,
    commission_rate: float = 0.006,
) -> dict[str, Any]:
    executed_rows = await conn.fetch(
        f'''
        SELECT id, stream_id, stream_version, event_time, event_type, payload
        FROM "{TRADE_EVENTS_TABLE}"
        WHERE event_type IN ('StockBuyExecuted', 'StockSellExecuted')
          AND event_time >= now() - ($1::int * interval '1 day')
        ORDER BY event_time ASC, id ASC
        ''',
        max(1, lookback_days),
    )

    reconciled_rows = await conn.fetch(
        f'''
        SELECT event_time, payload
        FROM "{TRADE_EVENTS_TABLE}"
        WHERE event_type = 'StockOrderReconciled'
          AND event_time >= now() - ($1::int * interval '1 day')
        ORDER BY event_time ASC, id ASC
        ''',
        max(1, lookback_days),
    )

    reconciled_by_operation_id: dict[int, tuple[str | None, bool | None, bool | None]] = {}
    for row in reconciled_rows:
        payload = _to_payload_dict(row["payload"])
        operation_id = _extract_operation_id(payload)
        if operation_id is None:
            continue
        reconciled_by_operation_id[operation_id] = _extract_reconciled_status(payload)

    lots_by_key: dict[tuple[str, str, str, str], list[_OpenLot]] = defaultdict(list)
    all_items: list[dict[str, Any]] = []

    for row in executed_rows:
        payload = _to_payload_dict(row["payload"])
        symbol = str(payload.get("symbol", "")).strip().upper()
        market = str(payload.get("market", "")).strip()
        plazo = str(payload.get("plazo", "")).strip().lower()
        currency = _normalize_currency(str(payload.get("currency", "")).strip())

        if not symbol or not market or not plazo or not currency:
            continue
        if not _scope_matches(market, market_scope):
            continue

        quantity = _to_float(payload.get("quantity"))
        price = _to_float(payload.get("price"))
        if quantity is None or quantity <= 0 or price is None or price <= 0:
            continue

        event_type = str(row["event_type"])
        side: TradeSide = "buy" if event_type == "StockBuyExecuted" else "sell"
        execution_kind = _extract_execution_kind(payload)
        gross_amount = quantity * price
        commission_amount = gross_amount * commission_rate
        operation_id = _extract_operation_id(payload)
        is_bootstrap_event = bool(payload.get("bootstrap"))
        if operation_id is None and not is_bootstrap_event:
            # Skip legacy/broken events that have no broker operation id.
            continue
        broker_status, broker_terminal, broker_filled = (
            reconciled_by_operation_id.get(operation_id, (None, None, None))
            if operation_id is not None
            else (None, None, None)
        )

        # Order reached terminal non-filled status (cancelled/rejected/etc):
        # exclude it from executed deals projection.
        if broker_terminal is True and broker_filled is False:
            continue

        key = (symbol, _normalize_market(market), plazo, currency)

        if side == "buy":
            unit_cost = (gross_amount + commission_amount) / quantity
            bootstrap = bool(payload.get("bootstrap"))
            bootstrap_reason = str(payload.get("bootstrap_reason") or "").strip() or None
            lots_by_key[key].append(
                _OpenLot(
                    stream_id=str(row["stream_id"]),
                    open_event_id=int(row["id"]),
                    open_stream_version=int(row["stream_version"]),
                    opened_at=row["event_time"],
                    symbol=symbol,
                    market=market,
                    plazo=plazo,
                    currency=currency,
                    remaining_quantity=quantity,
                    entry_price=price,
                    unit_cost=unit_cost,
                    execution_kind=execution_kind,
                    bootstrap=bootstrap,
                    bootstrap_reason=bootstrap_reason,
                    broker_operation_id=operation_id,
                    broker_status=broker_status,
                    broker_terminal=broker_terminal,
                    broker_filled=broker_filled,
                )
            )
        else:
            sell_unit_proceeds = (gross_amount - commission_amount) / quantity
            sell_bootstrap = bool(payload.get("bootstrap"))
            sell_bootstrap_reason = str(payload.get("bootstrap_reason") or "").strip().lower()
            prefer_bootstrap_open = bool(
                sell_bootstrap and sell_bootstrap_reason == "reconcile_excess_adjustment"
            )
            remaining = quantity
            lots = lots_by_key[key]
            leg_index = 0
            while remaining > 1e-9 and lots:
                lot_idx = _pick_lot_index(
                    lots,
                    prefer_bootstrap=prefer_bootstrap_open,
                )
                lot = lots[lot_idx]
                use_qty = min(lot.remaining_quantity, remaining)
                lot.remaining_quantity -= use_qty
                remaining -= use_qty
                leg_index += 1

                entry_gross = use_qty * lot.entry_price
                exit_gross = use_qty * price
                entry_commission = _commission_for_quantity(
                    total_commission=(lot.unit_cost - lot.entry_price) * (lot.remaining_quantity + use_qty),
                    total_quantity=lot.remaining_quantity + use_qty,
                    quantity=use_qty,
                )
                sell_commission = _commission_for_quantity(
                    total_commission=commission_amount,
                    total_quantity=quantity,
                    quantity=use_qty,
                )
                total_commission = entry_commission + sell_commission
                matched_cost = use_qty * lot.unit_cost
                matched_proceeds = use_qty * sell_unit_proceeds
                realized_pnl_amount = matched_proceeds - matched_cost
                realized_pnl_percent = (
                    realized_pnl_amount / matched_cost * 100.0
                    if matched_cost > 1e-9
                    else None
                )
                profitability = _profitability_from_realized(realized_pnl_amount)
                cash_flow_amount = matched_proceeds - matched_cost

                skip_service_reconcile_deal = bool(
                    lot.bootstrap
                    and sell_bootstrap
                    and sell_bootstrap_reason == "reconcile_excess_adjustment"
                )
                if not skip_service_reconcile_deal:
                    all_items.append(
                        {
                            "deal_id": _make_deal_id(
                                "closed",
                                lot.open_event_id,
                                int(row["id"]),
                                leg_index,
                            ),
                            "stream_id": str(row["stream_id"]),
                            "opened_at": lot.opened_at,
                            "closed_at": row["event_time"],
                            "symbol": symbol,
                            "market": market,
                            "plazo": plazo,
                            "currency": currency,
                            "quantity": use_qty,
                            "entry_price": lot.entry_price,
                            "exit_price": price,
                            "entry_gross_amount": entry_gross,
                            "exit_gross_amount": exit_gross,
                            "commission_rate": commission_rate,
                            "commission_amount": total_commission,
                            "cash_flow_amount": cash_flow_amount,
                            "realized_pnl_amount": realized_pnl_amount,
                            "realized_pnl_percent": realized_pnl_percent,
                            "profitability": profitability,
                            "status": "closed",
                            "open_execution_kind": lot.execution_kind,
                            "close_execution_kind": execution_kind,
                            "buy_broker_operation_id": lot.broker_operation_id,
                            "sell_broker_operation_id": operation_id,
                            "broker_status": broker_status,
                            "broker_terminal": broker_terminal,
                            "broker_filled": broker_filled,
                            "_sort_time": row["event_time"],
                        }
                    )

                if lot.remaining_quantity <= 1e-9:
                    lots.pop(lot_idx)
    for lots in lots_by_key.values():
        for lot in lots:
            if lot.remaining_quantity <= 1e-9:
                continue
            entry_gross = lot.remaining_quantity * lot.entry_price
            entry_commission = max(0.0, lot.remaining_quantity * (lot.unit_cost - lot.entry_price))
            all_items.append(
                {
                    "deal_id": _make_deal_id("open", lot.open_event_id),
                    "stream_id": lot.stream_id,
                    "opened_at": lot.opened_at,
                    "closed_at": None,
                    "symbol": lot.symbol,
                    "market": lot.market,
                    "plazo": lot.plazo,
                    "currency": lot.currency,
                    "quantity": lot.remaining_quantity,
                    "entry_price": lot.entry_price,
                    "exit_price": None,
                    "entry_gross_amount": entry_gross,
                    "exit_gross_amount": None,
                    "commission_rate": commission_rate,
                    "commission_amount": entry_commission,
                    "cash_flow_amount": -(entry_gross + entry_commission),
                    "realized_pnl_amount": None,
                    "realized_pnl_percent": None,
                    "profitability": "open",
                    "status": "open",
                    "open_execution_kind": lot.execution_kind,
                    "close_execution_kind": None,
                    "buy_broker_operation_id": lot.broker_operation_id,
                    "sell_broker_operation_id": None,
                    "broker_status": lot.broker_status,
                    "broker_terminal": lot.broker_terminal,
                    "broker_filled": lot.broker_filled,
                    "_sort_time": lot.opened_at,
                }
            )

    all_items.sort(key=lambda item: (item["_sort_time"], item["deal_id"]))
    total = len(all_items)
    sliced_items = all_items[-max(1, limit) :]
    sliced_items.reverse()

    realized_pnl_by_currency: dict[str, float] = defaultdict(float)
    commission_by_currency: dict[str, float] = defaultdict(float)
    profitable_count = 0
    loss_count = 0
    breakeven_count = 0
    open_count = 0

    for item in sliced_items:
        currency = item["currency"]
        commission_by_currency[currency] += float(item["commission_amount"])
        realized = item["realized_pnl_amount"]
        if realized is not None:
            realized_pnl_by_currency[currency] += float(realized)
        profitability = item["profitability"]
        if profitability == "profit":
            profitable_count += 1
        elif profitability == "loss":
            loss_count += 1
        elif profitability == "breakeven":
            breakeven_count += 1
        else:
            open_count += 1

    for item in sliced_items:
        item.pop("_sort_time", None)

    return {
        "count": len(sliced_items),
        "total": total,
        "commission_rate": commission_rate,
        "profitable_count": profitable_count,
        "loss_count": loss_count,
        "breakeven_count": breakeven_count,
        "open_count": open_count,
        "realized_pnl_by_currency": dict(realized_pnl_by_currency),
        "commission_by_currency": dict(commission_by_currency),
        "items": sliced_items,
    }
