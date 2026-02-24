"""Non-route helpers for stocks endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import HTTPException, status

from app.schemas import StockBuyRequest, StockSellRequest


def parse_date(value: str, param_name: str, *, date_fmt: str = "%Y-%m-%d") -> datetime:
    """Parse date in known format or raise HTTP 422."""
    try:
        return datetime.strptime(value, date_fmt)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{param_name} must be YYYY-MM-DD, got {value!r}",
        )


def build_signal_stream_id(symbol: str, market: str, plazo: str, currency: str) -> str:
    """Build stable stream id for order events."""
    return f"portfolio:{symbol}:{market}:{plazo}:{currency}"


def risk_value(config_obj: Any, name: str, default: float) -> float:
    """Safely read numeric risk config."""
    risk_cfg = getattr(config_obj, "risk", None)
    raw = getattr(risk_cfg, name, default) if risk_cfg is not None else default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return float(default)


def validate_order_limits(body: StockBuyRequest | StockSellRequest) -> None:
    """Validate linked order stop-loss / take-profit inputs."""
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


def signals_to_upsert_rows(items: list[Any]) -> list[dict[str, Any]]:
    """Map qualified signal objects to DB upsert payload rows."""
    return [
        {
            "symbol": item.symbol,
            "market": item.market,
            "timeframe": item.timeframe,
            "currency": item.currency,
            "signal_state": item.signal_state,
            "signal_event": item.signal_event,
            "signal": item.signal,
            "has_buy_signal": item.has_buy_signal,
            "has_sell_signal": item.has_sell_signal,
            "signal_date": item.signal_date,
            "last_close": item.last_close,
            "stats": item.stats,
        }
        for item in items
    ]


def opposite_order_side(side: str) -> str:
    """Return opposite order side."""
    return "sell" if side == "buy" else "buy"


def linked_orders_preview(
    body: StockBuyRequest | StockSellRequest,
    *,
    primary_side: str,
) -> list[dict[str, Any]]:
    """Prepare linked order preview details for event payload."""
    linked_side = opposite_order_side(primary_side)
    linked: list[dict[str, Any]] = []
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
