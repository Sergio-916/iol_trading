"""
Sync portfolio positions from IOL API into PostgreSQL snapshot table.

Usage:
    uv run app/scripts/sync_portfolio_positions.py
    python -m app.scripts.sync_portfolio_positions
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
from app.iol_client import IOLClient
from app.trade_journal.portfolio_positions import (
    ensure_portfolio_positions_schema,
    upsert_portfolio_positions,
)
from app.token_service import TokenService


async def main_async(settings: Settings) -> int:
    """Fetch portfolio from IOL and upsert into DB."""
    conn = await connect(settings)
    try:
        await ensure_portfolio_positions_schema(conn)
        token_service = TokenService(settings)
        iol_client = IOLClient(settings, token_service)
        portfolio = await iol_client.get_portafolio()
        upserted, removed = await upsert_portfolio_positions(conn, portfolio, clear_missing=True)
        print(f"Upserted {upserted}, removed {removed} positions", file=sys.stderr)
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
