"""Cached account available funds snapshot stored in trade journal events."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
import json

import asyncpg

from app.schemas import AvailableFundsItemResponse, AvailableFundsResponse
from app.trade_journal.repository import (
    TRADE_EVENTS_TABLE,
    append_trade_event,
    ensure_trade_journal_schema,
)

if TYPE_CHECKING:
    from app.iol_client import IOLClient

AVAILABLE_FUNDS_STREAM_ID = "account:available-funds"
AVAILABLE_FUNDS_EVENT_TYPE = "AccountAvailableFundsSnapshotUpdated"


def _to_float(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def build_available_funds_response(estado: dict[str, Any]) -> AvailableFundsResponse:
    """Convert raw /api/estadocuenta payload to API response model."""
    cuentas = estado.get("cuentas") if isinstance(estado, dict) else None
    items: list[AvailableFundsItemResponse] = []

    if isinstance(cuentas, list):
        for cuenta in cuentas:
            if not isinstance(cuenta, dict):
                continue
            saldos = cuenta.get("saldos")
            available_to_operate = _to_float(cuenta.get("disponible"))
            if isinstance(saldos, list):
                for saldo in saldos:
                    if not isinstance(saldo, dict):
                        continue
                    liquidacion = str(saldo.get("liquidacion", "")).lower()
                    if liquidacion == "inmediato":
                        available_to_operate = _to_float(
                            saldo.get("disponibleOperar", saldo.get("disponible"))
                        )
                        break

            items.append(
                AvailableFundsItemResponse(
                    account_number=str(cuenta.get("numero", "")),
                    account_type=str(cuenta.get("tipo", "")),
                    currency=str(cuenta.get("moneda", "")),
                    state=cuenta.get("estado"),
                    available=_to_float(cuenta.get("disponible")),
                    available_to_operate=available_to_operate,
                    total=_to_float(cuenta.get("total")),
                )
            )

    return AvailableFundsResponse(
        total_in_pesos=_to_float(estado.get("totalEnPesos") if isinstance(estado, dict) else 0),
        items=items,
    )


async def store_available_funds_snapshot(
    conn: asyncpg.Connection,
    snapshot: AvailableFundsResponse,
    *,
    source: str,
) -> int:
    """Append available funds snapshot as a new trade journal event."""
    await ensure_trade_journal_schema(conn)
    return await append_trade_event(
        conn=conn,
        stream_id=AVAILABLE_FUNDS_STREAM_ID,
        event_type=AVAILABLE_FUNDS_EVENT_TYPE,
        payload=snapshot.model_dump(mode="json"),
        metadata={"source": source},
        expected_version=None,
    )


async def load_latest_available_funds_snapshot(
    conn: asyncpg.Connection,
) -> AvailableFundsResponse | None:
    """Read latest cached available funds snapshot from trade journal."""
    await ensure_trade_journal_schema(conn)
    row = await conn.fetchrow(
        f'''
        SELECT payload
        FROM "{TRADE_EVENTS_TABLE}"
        WHERE stream_id = $1 AND event_type = $2
        ORDER BY stream_version DESC
        LIMIT 1
        ''',
        AVAILABLE_FUNDS_STREAM_ID,
        AVAILABLE_FUNDS_EVENT_TYPE,
    )
    if row is None:
        return None

    payload = row["payload"]
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return None
    if not isinstance(payload, dict):
        return None
    try:
        return AvailableFundsResponse.model_validate(payload)
    except Exception:
        return None


async def refresh_available_funds_snapshot(
    conn: asyncpg.Connection,
    iol_client: IOLClient,
    *,
    source: str,
) -> AvailableFundsResponse:
    """Fetch /api/estadocuenta from broker, persist snapshot, and return it."""
    estado = await iol_client.get_estado_cuenta()
    snapshot = build_available_funds_response(estado)
    await store_available_funds_snapshot(conn, snapshot, source=source)
    return snapshot
