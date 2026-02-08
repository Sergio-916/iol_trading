export type PortfolioPosition = {
  symbol: string
  market: string
  plazo: string
  currency: string
  country: string | null
  description: string | null
  asset_type: string | null
  quantity: number
  committed: number
  last_price: number
  ppc: number
  daily_change: number
  points_variation: number
  gain_percent: number
  gain_money: number
  valuation: number
  available_immediate: number | null
  updated_at: string
}

export type PortfolioPositionsResponse = {
  count: number
  positions: PortfolioPosition[]
}

export type PortfolioSyncResponse = {
  upserted: number
  removed: number
}

export type QualifiedSignal = 'buy' | 'sell' | 'none'

export type QualifiedStockSignal = {
  symbol: string
  market: string
  timeframe: string
  currency: string
  signal: QualifiedSignal
  has_buy_signal: boolean
  has_sell_signal: boolean
  signal_date: string | null
  last_close: number | null
  stats: Record<string, unknown>
  updated_at: string
}

export type QualifiedStockSignalsResponse = {
  count: number
  processed: number
  skipped_empty: number
  items: QualifiedStockSignal[]
}

export type QualifiedStockSignalsSyncResponse = {
  count: number
  processed: number
  skipped_empty: number
  upserted: number
  removed: number
}

export type OrderRiskDefaultsResponse = {
  risk_per_trade: number
  sl_atr_mult: number
  tp_rr: number
}

export type StockBuyRequest = {
  mercado: string
  simbolo: string
  cantidad: number
  precio: number
  plazo: string
  validez?: string | null
  tipoOrden?: string
  monto?: number
  idFuente?: number
  currency: string
  timeframe?: string | null
  stop_loss_enabled?: boolean
  take_profit_enabled?: boolean
  stop_loss_price?: number | null
  take_profit_price?: number | null
}

export type StockBuyResponse = {
  ok: boolean
  symbol: string
  market: string
  plazo: string
  currency: string
  quantity: number
  price: number
  stream_id: string
  stream_version: number
  portfolio_upserted: number
  portfolio_removed: number
  qualified_upserted: number
  qualified_removed: number
  order_result: Record<string, unknown>
}

export type StockSellRequest = StockBuyRequest
export type StockSellResponse = StockBuyResponse

export type AvailableFundsItem = {
  account_number: string
  account_type: string
  currency: string
  state: string | null
  available: number
  available_to_operate: number
  total: number
}

export type AvailableFundsResponse = {
  total_in_pesos: number
  items: AvailableFundsItem[]
}
