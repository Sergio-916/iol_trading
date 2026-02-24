import { makeApiUrl, stocksLastPricePath } from './api'
import { fetchWithTimeout } from './http'

/** Type guard: ensures the value has a numeric last_price (no type assertion on API shape). */
function hasValidLastPrice(value: unknown): value is { last_price: number } {
  if (typeof value !== 'object' || value === null) return false
  const o = value as Record<string, unknown>
  const lp = o.last_price
  return typeof lp === 'number'
}

export async function fetchLiveStockLastPrice(
  market: string,
  symbol: string,
  timeoutMs = 15000,
): Promise<number | null> {
  const response = await fetchWithTimeout(
    makeApiUrl(stocksLastPricePath(market, symbol)),
    { method: 'GET' },
    timeoutMs,
  )
  if (!response.ok) {
    return null
  }
  const raw = await response.json()
  if (!hasValidLastPrice(raw)) {
    return null
  }
  const value = raw.last_price
  if (!Number.isFinite(value) || value <= 0) {
    return null
  }
  return value
}
