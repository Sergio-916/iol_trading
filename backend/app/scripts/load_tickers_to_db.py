"""
Load tickers from data/tickers.json into PostgreSQL table "tickers-arg".

Creates the table if it does not exist; upserts by symbol (insert or update).

Usage:
    python -m app.scripts.load_tickers_to_db
    uv run python -m app.scripts.load_tickers_to_db
    uv run app/scripts/load_tickers_to_db.py
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

# Add project root to path so "app" is importable when script is run by path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import asyncpg

from app.config import Settings, load_settings
from app.db import connect

# Project root and default paths
PROJECT_ROOT = _PROJECT_ROOT
DEFAULT_JSON_PATH = PROJECT_ROOT / "data" / "tickers.json"
TABLE_NAME = "tickers-arg"  # quoted in SQL: "tickers-arg"
DEFAULT_MERCADO = "bCBA"


def _sql_quote(s: str) -> str:
    """Escape single quotes for use in SQL literal."""
    return "'" + s.replace("'", "''") + "'"


async def run(conn: asyncpg.Connection, json_path: Path) -> int:
    """Create table if needed and upsert tickers. Returns number of rows affected."""
    mercado_default = _sql_quote(DEFAULT_MERCADO)
    # Create table (quote identifier for hyphen); no $params in DDL
    await conn.execute(
        f'''
        CREATE TABLE IF NOT EXISTS "{TABLE_NAME}" (
            symbol TEXT PRIMARY KEY,
            description TEXT,
            titulo_id TEXT,
            mercado TEXT DEFAULT {mercado_default}
        )
        '''
    )
    # Add column if table already existed without it; no $params in DO block
    await conn.execute(
        f"""
        DO $$ BEGIN
            ALTER TABLE "{TABLE_NAME}" ADD COLUMN mercado TEXT DEFAULT {mercado_default};
        EXCEPTION WHEN duplicate_column THEN NULL;
        END $$;
        """
    )

    data = json.loads(json_path.read_text(encoding="utf-8"))
    if not data:
        return 0

    # Upsert: insert or update on conflict (symbol)
    count = 0
    for row in data:
        symbol = row.get("symbol") or ""
        description = row.get("description") or ""
        titulo_id = row.get("titulo_id")
        if not symbol:
            continue
        await conn.execute(
            f'''
            INSERT INTO "{TABLE_NAME}" (symbol, description, titulo_id, mercado)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (symbol) DO UPDATE SET
                description = EXCLUDED.description,
                titulo_id = EXCLUDED.titulo_id,
                mercado = EXCLUDED.mercado
            ''',
            symbol,
            description,
            str(titulo_id) if titulo_id is not None else None,
            DEFAULT_MERCADO,
        )
        count += 1
    return count


async def main_async(json_path: Path, settings: Settings) -> int:
    """Connect using settings, run load, close. Returns exit code."""
    conn = await connect(settings)
    try:
        n = await run(conn, json_path)
        print(f"Loaded {n} tickers into table \"{TABLE_NAME}\"", file=sys.stderr)
        return 0
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=f'Load tickers from JSON into table "{TABLE_NAME}".'
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_JSON_PATH,
        metavar="FILE",
        help=f"Path to tickers JSON (default: {DEFAULT_JSON_PATH})",
    )
    args = parser.parse_args()

    if not args.file.exists():
        print(f"File not found: {args.file}", file=sys.stderr)
        return 1

    settings = load_settings(project_root=_PROJECT_ROOT)
    if not settings.db_user or not settings.db_password:
        print(
            "DB_USER and DB_PASSWORD must be set. Check .env in project root:",
            _PROJECT_ROOT / ".env",
            file=sys.stderr,
        )
        return 1
    return asyncio.run(main_async(args.file, settings))


if __name__ == "__main__":
    sys.exit(main())
