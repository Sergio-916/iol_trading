import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { formatCurrency } from '../lib/format'
import { queryKeys } from '../lib/queryKeys'
import { fetchPortfolioPositions, syncPortfolio } from '../lib/apiFetchers'
import { updatePortfolioPositionLimits } from '../lib/portfolioPositionLimits'
import type { QualifiedSignalsMarketScope } from '../types/stocks'
import type {
  PortfolioPositionLimitsUpdateRequest,
  PortfolioPositionLimitsUpdateResponse,
} from '../types/stocks'

export function usePortfolioPositions(scope: QualifiedSignalsMarketScope) {
  return useQuery({
    queryKey: queryKeys.portfolio.positions(scope),
    queryFn: ({ signal }) => fetchPortfolioPositions(scope, signal),
  })
}

export function useSyncPortfolioMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: syncPortfolio,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.portfolio.all })
      queryClient.invalidateQueries({ queryKey: queryKeys.availableFunds() })
    },
  })
}

export function formatSyncPortfolioMessage(
  data: { upserted: number; removed: number },
  marketLabel: string,
): string {
  return `Рынок ${marketLabel}: синхронизировано ${data.upserted}, удалено ${data.removed}`
}

export function formatLimitsSuccessMessage(
  result: PortfolioPositionLimitsUpdateResponse,
): string {
  if (!result.stop_loss_enabled && !result.take_profit_enabled) {
    return `Лимиты для ${result.symbol} удалены.`
  }
  const slText =
    result.stop_loss_price === null ? '-' : formatCurrency(result.stop_loss_price, result.currency)
  const tpText =
    result.take_profit_price === null ? '-' : formatCurrency(result.take_profit_price, result.currency)
  return `Лимиты ${result.symbol} обновлены: SL ${slText}, TP ${tpText}.`
}

export function useUpdatePositionLimitsMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: PortfolioPositionLimitsUpdateRequest) =>
      updatePortfolioPositionLimits(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.portfolio.all })
    },
  })
}
