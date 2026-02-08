"""PostgreSQL connection pool (asyncpg)."""

from collections.abc import AsyncGenerator
from urllib.parse import quote_plus

import asyncpg

from app.config import Settings

# Pool created at startup, closed at shutdown
_pool: asyncpg.Pool | None = None


def build_dsn(settings: Settings) -> str:
    """Build asyncpg DSN with URL-encoded credentials."""
    user = quote_plus(settings.db_user)
    password = quote_plus(settings.db_password)
    return f"postgresql://{user}:{password}@{settings.db_host}:{settings.db_port}/{settings.db_name}"


async def connect(settings: Settings) -> asyncpg.Connection:
    """Open a direct asyncpg connection using app settings."""
    return await asyncpg.connect(build_dsn(settings))


async def ensure_core_schema(conn: asyncpg.Connection) -> None:
    """Initialize core DB schema used by API startup."""
    from app.trade_journal import (
        ensure_linked_order_monitors_schema,
        ensure_portfolio_positions_schema,
        ensure_qualified_stock_signals_schema,
        ensure_trade_journal_schema,
    )

    await ensure_trade_journal_schema(conn)
    await ensure_portfolio_positions_schema(conn)
    await ensure_qualified_stock_signals_schema(conn)
    await ensure_linked_order_monitors_schema(conn)


async def init_pool(settings: Settings) -> asyncpg.Pool:
    """Create connection pool. Call once at app startup."""
    global _pool
    _pool = await asyncpg.create_pool(
        dsn=build_dsn(settings),
        min_size=1,
        max_size=10,
        command_timeout=60,
    )
    return _pool


async def close_pool() -> None:
    """Close connection pool. Call once at app shutdown."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def get_pool() -> asyncpg.Pool | None:
    """Return the global pool (None if not initialized)."""
    return _pool


async def get_connection() -> AsyncGenerator[asyncpg.Connection, None]:
    """FastAPI dependency: yield a connection from the pool."""
    pool = get_pool()
    if pool is None:
        raise RuntimeError("Database pool not initialized")
    async with pool.acquire() as conn:
        yield conn
