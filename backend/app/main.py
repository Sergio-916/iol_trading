"""FastAPI application: health check and token refresh integration."""

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import APIRouter, FastAPI, Depends, HTTPException, status

from app.config import load_settings
from app.db import close_pool, ensure_core_schema, init_pool
from app.deps import get_token_service
from app.iol_client import IOLClient
from app.routes import (
    health_router,
    my_account_router,
    portfolio_positions_router,
    stocks_router,
    trade_journal_router,
    user_stocks_router,
)
from app.token_service import TokenService
from app.trade_journal.linked_orders_reconciler import run_linked_orders_reconciler
from app.trade_journal.order_status_reconciler import run_order_status_reconciler

_BACKEND_ROOT = Path(__file__).resolve().parent.parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: load settings, init DB pool. Shutdown: close pool."""
    settings = load_settings(project_root=_BACKEND_ROOT)
    pool = await init_pool(settings)
    async with pool.acquire() as conn:
        await ensure_core_schema(conn)
    token_service = TokenService(settings)
    iol_client = IOLClient(settings, token_service)
    app.state.settings = settings
    app.state.token_service = token_service
    app.state.iol_client = iol_client
    reconciler_stop_event = asyncio.Event()
    reconciler_task = asyncio.create_task(
        run_linked_orders_reconciler(
            stop_event=reconciler_stop_event,
            iol_client=iol_client,
        )
    )
    order_status_reconciler_task = asyncio.create_task(
        run_order_status_reconciler(
            stop_event=reconciler_stop_event,
            iol_client=iol_client,
        )
    )
    try:
        yield
    finally:
        reconciler_stop_event.set()
        task_errors: list[Exception] = []
        try:
            await asyncio.wait_for(reconciler_task, timeout=5.0)
        except asyncio.TimeoutError:
            reconciler_task.cancel()
            with suppress(asyncio.CancelledError):
                await reconciler_task
        except Exception as exc:
            task_errors.append(exc)
        try:
            await asyncio.wait_for(order_status_reconciler_task, timeout=5.0)
        except asyncio.TimeoutError:
            order_status_reconciler_task.cancel()
            with suppress(asyncio.CancelledError):
                await order_status_reconciler_task
        except Exception as exc:
            task_errors.append(exc)
        await close_pool()
        if task_errors:
            raise task_errors[0]


app = FastAPI(
    title="IOL Trading",
    description="Trading system based on InvertirOnline API with health check and token refresh.",
    version="0.1.0",
    lifespan=lifespan,
)

api_router = APIRouter(prefix="/api", tags=["api"])


@api_router.get("/token/refresh", status_code=status.HTTP_200_OK)
async def token_refresh(
    token_service: TokenService = Depends(get_token_service),
) -> dict:
    """
    Force token refresh and return minimal status (no token values in response).
    Useful for monitoring or manual refresh.
    """
    try:
        state = await token_service.get_token(force_refresh=True)
        return {
            "ok": True,
            "expires_in": state.expires_in,
            "expires_at": state.expires_at,
        }
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(e),
        )

app.include_router(api_router)
app.include_router(health_router, prefix="/api")
app.include_router(my_account_router, prefix="/api")
app.include_router(portfolio_positions_router, prefix="/api")
app.include_router(stocks_router, prefix="/api")
app.include_router(trade_journal_router, prefix="/api")
app.include_router(user_stocks_router, prefix="/api")
