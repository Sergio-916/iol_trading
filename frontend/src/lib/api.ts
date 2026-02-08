const API_BASE_URL = import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, '') ?? ''

export const PORTFOLIO_POSITIONS_PATH = '/api/stocks/portfolio/positions'
export const PORTFOLIO_SYNC_PATH = '/api/stocks/portfolio/positions/sync'
export const QUALIFIED_SIGNALS_PATH = '/api/stocks/qualified/signals'
export const QUALIFIED_SIGNALS_SYNC_PATH = '/api/stocks/qualified/signals/sync'
export const STOCKS_ORDER_RISK_DEFAULTS_PATH = '/api/stocks/orders/risk-defaults'
export const STOCKS_BUY_ORDER_PATH = '/api/stocks/orders/buy'
export const STOCKS_SELL_ORDER_PATH = '/api/stocks/orders/sell'
export const AVAILABLE_FUNDS_PATH = '/api/account/available-funds'

export function makeApiUrl(path: string): string {
  return `${API_BASE_URL}${path}`
}
