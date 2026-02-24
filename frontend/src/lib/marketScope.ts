import type { QualifiedSignalsMarketScope } from '../types/stocks'

export const MARKET_SCOPE_QUERY_PARAM = 'market_scope'

export function normalizeMarketScope(
  value: string | null | undefined,
): QualifiedSignalsMarketScope {
  const raw = (value ?? '').trim().toLowerCase()
  if (raw === 'eeuu' || raw === 'usa' || raw === 'us' || raw === 'united_states') {
    return 'eeuu'
  }
  return 'argentina'
}

export function readMarketScopeFromSearch(search: string): QualifiedSignalsMarketScope {
  const params = new URLSearchParams(search)
  return normalizeMarketScope(params.get(MARKET_SCOPE_QUERY_PARAM))
}

export function withMarketScopeSearch(
  search: string,
  scope: QualifiedSignalsMarketScope,
): string {
  const params = new URLSearchParams(search)
  params.set(MARKET_SCOPE_QUERY_PARAM, scope)
  const qs = params.toString()
  return qs ? `?${qs}` : ''
}
