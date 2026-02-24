import { useQuery } from '@tanstack/react-query'
import { fetchTradeJournalOperations } from '../lib/apiFetchers'
import { queryKeys } from '../lib/queryKeys'
import type { QualifiedSignalsMarketScope} from '../types/stocks'


export function useTradeJournalOperations(scope: QualifiedSignalsMarketScope) {
  return useQuery({
    queryKey: [...queryKeys.tradeJournal.operations(scope), 'deals_v2'],
    queryFn: ({ signal }) => fetchTradeJournalOperations(scope, signal),
  })
}
