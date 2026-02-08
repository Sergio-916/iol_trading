"""
Initialize trade event journal table in PostgreSQL.

Usage:
    uv run app/trade_journal/scripts/init_db.py
    python -m app.trade_journal.scripts.init_db
"""

import asyncio
import sys
from pathlib import Path

# Add project root to path so "app" is importable when run as script
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import Settings, load_settings
from app.db import connect
from app.trade_journal import TRADE_EVENTS_TABLE, ensure_trade_journal_schema


async def main_async(settings: Settings) -> int:
    """Connect and initialize trade journal schema."""
    conn = await connect(settings)
    try:
        await ensure_trade_journal_schema(conn)
        print(f'Initialized table "{TRADE_EVENTS_TABLE}"', file=sys.stderr)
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
