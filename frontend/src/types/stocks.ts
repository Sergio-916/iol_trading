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
  stop_loss_limit?: number | null
  take_profit_limit?: number | null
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

export type PortfolioPositionLimitsUpdateRequest = {
  symbol: string
  market: string
  plazo: string
  currency: string
  stop_loss_enabled: boolean
  take_profit_enabled: boolean
  stop_loss_price: number | null
  take_profit_price: number | null
}

export type PortfolioPositionLimitsUpdateResponse = {
  ok: boolean
  monitor_id: number
  status: 'scheduled' | 'monitoring' | 'completed' | 'timeout' | 'error'
  symbol: string
  market: string
  plazo: string
  currency: string
  stop_loss_enabled: boolean
  take_profit_enabled: boolean
  stop_loss_price: number | null
  take_profit_price: number | null
  updated_at: string
}

export type QualifiedSignal = 'buy' | 'sell' | 'none'
export type QualifiedSignalsMarketScope = 'argentina' | 'eeuu'

export type QualifiedStockSignal = {
  symbol: string
  description?: string | null
  market_scope: QualifiedSignalsMarketScope
  market: string
  timeframe: string
  currency: string
  signal_state: QualifiedSignal
  signal_event: QualifiedSignal
  // Backward-compatible alias (equals signal_event).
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

export type StockLastPriceResponse = {
  symbol: string
  market: string
  last_price: number
  source: 'live'
}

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

export type TradeJournalProfitability = 'profit' | 'loss' | 'breakeven' | 'open'

export type TradeJournalOperation = {
  deal_id: string
  stream_id: string
  opened_at: string
  closed_at: string | null
  symbol: string
  market: string
  plazo: string
  currency: string
  quantity: number
  entry_price: number
  exit_price: number | null
  entry_gross_amount: number
  exit_gross_amount: number | null
  commission_rate: number
  commission_amount: number
  cash_flow_amount: number
  realized_pnl_amount: number | null
  realized_pnl_percent: number | null
  profitability: TradeJournalProfitability
  status: 'open' | 'closed' | 'all'
  open_execution_kind: 'manual' | 'stop_loss' | 'take_profit' | 'linked'
  close_execution_kind: 'manual' | 'stop_loss' | 'take_profit' | 'linked' | null
  buy_broker_operation_id: number | null
  sell_broker_operation_id: number | null
  broker_status: string | null
  broker_terminal: boolean | null
  broker_filled: boolean | null
}

export type TradeJournalOperationsResponse = {
  count: number
  total: number
  commission_rate: number
  profitable_count: number
  loss_count: number
  breakeven_count: number
  open_count: number
  realized_pnl_by_currency: Record<string, number>
  commission_by_currency: Record<string, number>
  items: TradeJournalOperation[]
}

export type TradingViewOption = 'open' | 'closed' | 'all'

export type UserStockTitulo = {
  simbolo: string
  descripcionTitulo: string
  ultimoPrecio: number
  apertura: number
  maximo: number
  minimo: number
  variacion?: number
  moneda?: string
  mercado?: string
  plazo?: string
}

export type UserStocksPayloadResponse = {
  titulos: UserStockTitulo[]
}