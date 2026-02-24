import { useQuery } from '@tanstack/react-query'
import { queryKeys } from '../lib/queryKeys'
import { fetchRiskDefaults } from '../lib/apiFetchers'
import type { OrderRiskDefaultsResponse } from '../types/stocks'

const EMPTY_RISK_DEFAULTS: OrderRiskDefaultsResponse = {
  risk_per_trade: 0,
  sl_atr_mult: 0,
  tp_rr: 0,
}

export function useOrderRiskDefaults() {
  const query = useQuery({
    queryKey: queryKeys.riskDefaults(),
    queryFn: ({ signal }) => fetchRiskDefaults(signal),
    placeholderData: EMPTY_RISK_DEFAULTS,
  })
  return {
    riskDefaults: query.data ?? EMPTY_RISK_DEFAULTS,
    fetchRiskDefaults: query.refetch,
  }
}
