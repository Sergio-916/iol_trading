"""
Initialize trade event journal table in PostgreSQL.

Usage:
    uv run app/scripts/init_trade_journal.py
    python -m app.scripts.init_trade_journal
"""

import sys
from pathlib import Path

# Keep old entrypoint working when executed by file path.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.trade_journal.scripts.init_db import main


if __name__ == "__main__":
    sys.exit(main())
