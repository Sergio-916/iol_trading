"""
Reconcile trade journal with current portfolio snapshot.

Adds synthetic StockBuyExecuted events when portfolio quantity is larger than
net quantity reconstructed from trade_events for the same stream.

Usage:
    uv run app/scripts/reconcile_trade_journal_from_portfolio.py
    python -m app.scripts.reconcile_trade_journal_from_portfolio --market-scope argentina
    python -m app.scripts.reconcile_trade_journal_from_portfolio --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Add project root to path so "app" is importable when run as script.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import Settings, load_settings
from app.db import connect
from app.services.stocks_helpers import build_signal_stream_id
from app.trade_journal import append_trade_event, ensure_portfolio_positions_schema, ensure_trade_journal_schema
from app.trade_journal.portfolio_positions import PortfolioPosition, load_portfolio_positions
from app.trade_journal.repository import TRADE_EVENTS_TABLE

EPSILON = 1e-6


@dataclass(frozen=True)
class ReconcileResult:
    total_positions: int
    created_buy_events: int
    created_sell_adjustments: int
    unchanged_positions: int
    skipped_invalid_price: int
    skipped_excess_journal_qty: int
    dry_run: bool


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reconcile missing trade journal buys from portfolio snapshot.",
    )
    parser.add_argument(
        "--market-scope",
        choices=["argentina", "eeuu"],
        default=None,
        help="Limit reconciliation by market scope.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only print planned changes without writing events.",
    )
    parser.add_argument(
        "--fix-excess",
        action="store_true",
        help="When journal quantity > portfolio quantity, add synthetic bootstrap sell adjustment.",
    )
    return parser.parse_args(argv)


def _bootstrap_price(position: PortfolioPosition) -> float:
    if position.ppc > 0:
        return float(position.ppc)
    if position.last_price > 0:
        return float(position.last_price)
    return 0.0


def _normalize_symbol(value: str) -> str:
    return (value or "").strip().upper()


def _normalize_market(value: str) -> str:
    return (value or "").strip().lower().replace("-", "").replace("_", "")


def _normalize_plazo(value: str) -> str:
    return (value or "").strip().lower()


def _normalize_currency(value: str) -> str:
    raw = (value or "").strip().lower().replace("-", "").replace("_", "")
    if raw in {"ars", "pesoargentino", "pesosargentinos", "peso"}:
        return "ARS"
    if raw in {"usd", "dolarestadounidense", "dolaresestadounidenses", "usdolars"}:
        return "USD"
    return (value or "").strip().upper()


def _position_key(position: PortfolioPosition) -> tuple[str, str, str, str]:
    return (
        _normalize_symbol(position.symbol),
        _normalize_market(position.market),
        _normalize_plazo(position.plazo),
        _normalize_currency(position.currency),
    )


def _payload_key(payload: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        _normalize_symbol(str(payload.get("symbol") or "")),
        _normalize_market(str(payload.get("market") or "")),
        _normalize_plazo(str(payload.get("plazo") or "")),
        _normalize_currency(str(payload.get("currency") or "")),
    )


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


async def _load_journal_net_quantities(
    conn,
    *,
    symbols: list[str],
) -> tuple[dict[tuple[str, str, str, str], float], dict[tuple[str, str, str, str], str]]:
    if not symbols:
        return {}, {}
    rows = await conn.fetch(
        f'''
        SELECT
            stream_id,
            event_type,
            payload
        FROM "{TRADE_EVENTS_TABLE}"
        WHERE event_type IN ('StockBuyExecuted', 'StockSellExecuted')
          AND UPPER(COALESCE(payload->>'symbol', '')) = ANY($1::text[])
        ''',
        symbols,
    )

    net_by_key: dict[tuple[str, str, str, str], float] = {}
    stream_score: dict[tuple[str, str, str, str], dict[str, int]] = {}

    for row in rows:
        payload = _to_payload_dict(row["payload"])
        operation_id = _extract_operation_id(payload)
        is_bootstrap_event = bool(payload.get("bootstrap"))
        if operation_id is None and not is_bootstrap_event:
            continue
        qty = _to_float(payload.get("quantity"))
        if qty is None or qty <= 0:
            continue
        key = _payload_key(payload)
        if not all(key):
            continue

        sign = 1.0 if str(row["event_type"]) == "StockBuyExecuted" else -1.0
        net_by_key[key] = float(net_by_key.get(key, 0.0) + sign * qty)

        stream_id = str(row["stream_id"])
        by_stream = stream_score.setdefault(key, {})
        by_stream[stream_id] = int(by_stream.get(stream_id, 0) + 1)

    preferred_stream_by_key: dict[tuple[str, str, str, str], str] = {}
    for key, scores in stream_score.items():
        preferred_stream_by_key[key] = max(
            scores.items(),
            key=lambda item: (item[1], item[0]),
        )[0]

    return net_by_key, preferred_stream_by_key


async def reconcile_trade_journal_from_portfolio(
    settings: Settings,
    *,
    market_scope: str | None,
    dry_run: bool,
    fix_excess: bool,
) -> ReconcileResult:
    conn = await connect(settings)
    try:
        await ensure_trade_journal_schema(conn)
        await ensure_portfolio_positions_schema(conn)
        positions = await load_portfolio_positions(conn, market_scope=market_scope)

        symbols = sorted({_normalize_symbol(pos.symbol) for pos in positions if pos.symbol})
        net_by_key, preferred_stream_by_key = await _load_journal_net_quantities(conn, symbols=symbols)

        created_buy_events = 0
        created_sell_adjustments = 0
        unchanged_positions = 0
        skipped_invalid_price = 0
        skipped_excess_journal_qty = 0

        for pos in positions:
            if pos.quantity <= EPSILON:
                unchanged_positions += 1
                continue

            key = _position_key(pos)
            stream_id = preferred_stream_by_key.get(
                key,
                build_signal_stream_id(pos.symbol, pos.market, pos.plazo, pos.currency),
            )
            journal_qty = float(net_by_key.get(key, 0.0))
            missing_qty = float(pos.quantity) - journal_qty

            if missing_qty > EPSILON:
                price = _bootstrap_price(pos)
                if price <= 0:
                    skipped_invalid_price += 1
                    print(
                        f"SKIP invalid price: stream={stream_id} missing_qty={missing_qty:.6f}",
                        file=sys.stderr,
                    )
                    continue

                print(
                    f"ADD missing buy: stream={stream_id} missing_qty={missing_qty:.6f} "
                    f"price={price:.6f} journal_qty={journal_qty:.6f} portfolio_qty={pos.quantity:.6f}",
                    file=sys.stderr,
                )
                if not dry_run:
                    await append_trade_event(
                        conn=conn,
                        stream_id=stream_id,
                        event_type="StockBuyExecuted",
                        payload={
                            "symbol": pos.symbol,
                            "market": pos.market,
                            "plazo": pos.plazo,
                            "currency": pos.currency,
                            "execution_kind": "manual",
                            "quantity": missing_qty,
                            "price": price,
                            "bootstrap": True,
                            "bootstrap_reason": "reconcile_from_portfolio_positions",
                            "snapshot_quantity": pos.quantity,
                            "snapshot_ppc": pos.ppc,
                            "snapshot_last_price": pos.last_price,
                            "snapshot_updated_at": pos.updated_at.isoformat(),
                        },
                        metadata={"source": "portfolio_positions_reconcile_bootstrap"},
                        expected_version=None,
                    )
                created_buy_events += 1
                continue

            if missing_qty < -EPSILON:
                excess_qty = abs(missing_qty)
                if not fix_excess:
                    skipped_excess_journal_qty += 1
                    print(
                        f"SKIP journal>portfolio: stream={stream_id} delta={missing_qty:.6f} "
                        f"journal_qty={journal_qty:.6f} portfolio_qty={pos.quantity:.6f}",
                        file=sys.stderr,
                    )
                    continue
                price = _bootstrap_price(pos)
                if price <= 0:
                    skipped_invalid_price += 1
                    print(
                        f"SKIP invalid price for excess-fix: stream={stream_id} excess_qty={excess_qty:.6f}",
                        file=sys.stderr,
                    )
                    continue
                print(
                    f"ADD excess-fix sell: stream={stream_id} excess_qty={excess_qty:.6f} "
                    f"price={price:.6f} journal_qty={journal_qty:.6f} portfolio_qty={pos.quantity:.6f}",
                    file=sys.stderr,
                )
                if not dry_run:
                    await append_trade_event(
                        conn=conn,
                        stream_id=stream_id,
                        event_type="StockSellExecuted",
                        payload={
                            "symbol": pos.symbol,
                            "market": pos.market,
                            "plazo": pos.plazo,
                            "currency": pos.currency,
                            "execution_kind": "manual",
                            "quantity": excess_qty,
                            "price": price,
                            "bootstrap": True,
                            "bootstrap_reason": "reconcile_excess_adjustment",
                            "snapshot_quantity": pos.quantity,
                            "snapshot_ppc": pos.ppc,
                            "snapshot_last_price": pos.last_price,
                            "snapshot_updated_at": pos.updated_at.isoformat(),
                        },
                        metadata={"source": "portfolio_positions_reconcile_bootstrap_excess"},
                        expected_version=None,
                    )
                created_sell_adjustments += 1
                continue

            unchanged_positions += 1

        return ReconcileResult(
            total_positions=len(positions),
            created_buy_events=created_buy_events,
            created_sell_adjustments=created_sell_adjustments,
            unchanged_positions=unchanged_positions,
            skipped_invalid_price=skipped_invalid_price,
            skipped_excess_journal_qty=skipped_excess_journal_qty,
            dry_run=dry_run,
        )
    finally:
        await conn.close()


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    settings = load_settings(project_root=_PROJECT_ROOT)
    if not settings.db_user or not settings.db_password:
        print(
            "DB_USER and DB_PASSWORD must be set. Check .env in project root:",
            _PROJECT_ROOT / ".env",
            file=sys.stderr,
        )
        return 1

    result = asyncio.run(
        reconcile_trade_journal_from_portfolio(
            settings,
            market_scope=args.market_scope,
            dry_run=bool(args.dry_run),
            fix_excess=bool(args.fix_excess),
        )
    )
    print(
        "Reconcile completed: "
        f"positions={result.total_positions}, "
        f"created_buy_events={result.created_buy_events}, "
        f"created_sell_adjustments={result.created_sell_adjustments}, "
        f"unchanged={result.unchanged_positions}, "
        f"skipped_invalid_price={result.skipped_invalid_price}, "
        f"skipped_excess_journal_qty={result.skipped_excess_journal_qty}, "
        f"dry_run={result.dry_run}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
