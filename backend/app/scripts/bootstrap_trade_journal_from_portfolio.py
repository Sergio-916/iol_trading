"""
Bootstrap trade journal events from existing portfolio positions snapshot.

Creates one initial event per position stream if stream is empty.

Usage:
    uv run app/scripts/bootstrap_trade_journal_from_portfolio.py
    python -m app.scripts.bootstrap_trade_journal_from_portfolio
"""

import asyncio
import sys
from pathlib import Path

# Add project root to path so "app" is importable when run as script
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import Settings, load_settings
from app.db import connect
from app.trade_journal import (
    ConcurrencyError,
    append_trade_event,
    ensure_portfolio_positions_schema,
    ensure_trade_journal_schema,
    load_portfolio_positions,
)

EVENT_TYPE = "PortfolioPositionBootstrapped"


def _stream_id(symbol: str, market: str, plazo: str, currency: str) -> str:
    """Build deterministic stream id for a single portfolio position."""
    return f"portfolio:{symbol}:{market}:{plazo}:{currency}"


async def main_async(settings: Settings) -> int:
    """Load portfolio positions and append bootstrap events to trade journal."""
    conn = await connect(settings)
    try:
        await ensure_trade_journal_schema(conn)
        await ensure_portfolio_positions_schema(conn)
        positions = await load_portfolio_positions(conn)

        created = 0
        skipped_existing = 0

        for position in positions:
            stream_id = _stream_id(
                position.symbol,
                position.market,
                position.plazo,
                position.currency,
            )
            payload = {
                "symbol": position.symbol,
                "market": position.market,
                "plazo": position.plazo,
                "currency": position.currency,
                "country": position.country,
                "description": position.description,
                "asset_type": position.asset_type,
                "quantity": position.quantity,
                "committed": position.committed,
                "last_price": position.last_price,
                "ppc": position.ppc,
                "daily_change": position.daily_change,
                "points_variation": position.points_variation,
                "gain_percent": position.gain_percent,
                "gain_money": position.gain_money,
                "valuation": position.valuation,
                "available_immediate": position.available_immediate,
                "snapshot_updated_at": position.updated_at.isoformat(),
            }

            try:
                await append_trade_event(
                    conn=conn,
                    stream_id=stream_id,
                    event_type=EVENT_TYPE,
                    payload=payload,
                    metadata={"source": "portfolio_positions_snapshot_bootstrap"},
                    expected_version=0,  # create only for empty streams
                )
                created += 1
            except ConcurrencyError:
                skipped_existing += 1

        print(
            f"Bootstrap completed: positions={len(positions)}, created={created}, skipped_existing={skipped_existing}",
            file=sys.stderr,
        )
        return 0
    finally:
        await conn.close()


def main() -> int:
    settings = load_settings(project_root=_PROJECT_ROOT)
    if not settings.db_user or not settings.db_password:
        print(
            "DB_USER and DB_PASSWORD must be set. Check .env in project root:",
            _PROJECT_ROOT / ".env",
            file=sys.stderr,
        )
        return 1
    return asyncio.run(main_async(settings))


if __name__ == "__main__":
    sys.exit(main())
