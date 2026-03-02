"""API route modules."""

from app.routes.health import router as health_router
from app.routes.my_account import router as my_account_router
from app.routes.portfolio_positions import router as portfolio_positions_router
from app.routes.stocks import router as stocks_router
from app.trade_journal.routes import router as trade_journal_router
from app.routes.user_stocks import router as user_stocks_router

__all__ = [
    "health_router",
    "my_account_router",
    "portfolio_positions_router",
    "stocks_router",
    "trade_journal_router",
    "user_stocks_router",
]
