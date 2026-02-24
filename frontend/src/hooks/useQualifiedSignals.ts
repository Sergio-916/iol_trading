import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { queryKeys } from '../lib/queryKeys'
import { fetchQualifiedSignals, syncQualifiedSignals } from '../lib/apiFetchers'
import type { QualifiedSignalsMarketScope } from '../types/stocks'

export function useQualifiedSignals(scope: QualifiedSignalsMarketScope) {
  return useQuery({
    queryKey: queryKeys.qualifiedSignals.list(scope),
    queryFn: ({ signal }) => fetchQualifiedSignals(scope, signal),
  })
}

export function useSyncQualifiedSignalsMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ scope }: { scope: QualifiedSignalsMarketScope }) => syncQualifiedSignals(scope),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.qualifiedSignals.list(variables.scope),
      })
    },
  })
}

export function formatSyncSignalsMessage(
  data: { upserted: number; removed: number },
  marketLabel: string,
): string {
  return `Рынок ${marketLabel}: синхронизировано ${data.upserted}, удалено ${data.removed}`
}
