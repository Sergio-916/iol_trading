import type { QualifiedSignalsMarketScope } from '../types/stocks'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, '') ?? ''

export const PORTFOLIO_POSITIONS_PATH = '/api/stocks/portfolio/positions'
export const PORTFOLIO_SYNC_PATH = '/api/stocks/portfolio/positions/sync'
export const PORTFOLIO_POSITION_LIMITS_PATH = '/api/stocks/portfolio/positions/limits'
export const QUALIFIED_SIGNALS_PATH = '/api/stocks/qualified/signals'
export const QUALIFIED_SIGNALS_SYNC_PATH = '/api/stocks/qualified/signals/sync'
export const QUALIFIED_SIGNALS_SYNC_EEUU_PATH = '/api/stocks/qualified/signals/sync-eeuu'
export const STOCKS_ORDER_RISK_DEFAULTS_PATH = '/api/stocks/orders/risk-defaults'
export const STOCKS_BUY_ORDER_PATH = '/api/stocks/orders/buy'
export const STOCKS_SELL_ORDER_PATH = '/api/stocks/orders/sell'
export const AVAILABLE_FUNDS_PATH = '/api/account/available-funds'
export const USER_STOCKS_PATH = '/api/user/stocks'
export const TRADE_JOURNAL_OPERATIONS_PATH = '/api/stocks/trade-journal/operations'

export function portfolioPositionsPath(scope: QualifiedSignalsMarketScope): string {
  const params = new URLSearchParams({ market_scope: scope })
  return `${PORTFOLIO_POSITIONS_PATH}?${params.toString()}`
}

export function qualifiedSignalsPath(scope: QualifiedSignalsMarketScope): string {
  const params = new URLSearchParams({ market_scope: scope })
  return `${QUALIFIED_SIGNALS_PATH}?${params.toString()}`
}

export function stocksLastPricePath(market: string, symbol: string): string {
  const safeMarket = encodeURIComponent(market)
  const safeSymbol = encodeURIComponent(symbol)
  return `/api/stocks/quotes/${safeMarket}/${safeSymbol}/last-price`
}

export function tradeJournalOperationsPath(scope: QualifiedSignalsMarketScope): string {
  const params = new URLSearchParams({ market_scope: scope })
  return `${TRADE_JOURNAL_OPERATIONS_PATH}?${params.toString()}`
}

export function makeApiUrl(path: string): string {
  return `${API_BASE_URL}${path}`
}

export function buildIolChartUrl(symbol: string, market: string, description?: string | null): string {
  const safeSymbol = encodeURIComponent(symbol.trim().toUpperCase())
  const safeMarket = encodeURIComponent(market.trim().toUpperCase())
  const descriptionRaw = (description ?? '').trim()
  if (!descriptionRaw) {
    return `https://iol.invertironline.com/titulo/cotizacion/${safeMarket}/${safeSymbol}/graficador`
  }
  const slug = encodeURIComponent(descriptionRaw.replace(/\s+/g, '-'))
  return `https://iol.invertironline.com/titulo/cotizacion/${safeMarket}/${safeSymbol}/${slug}/graficador`
}
