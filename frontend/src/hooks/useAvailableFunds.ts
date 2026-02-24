import { useQuery } from '@tanstack/react-query'
import { queryKeys } from '../lib/queryKeys'
import { fetchAvailableFunds } from '../lib/apiFetchers'

export function useAvailableFunds() {
  const query = useQuery({
    queryKey: queryKeys.availableFunds(),
    queryFn: ({ signal }) => fetchAvailableFunds(signal),
  })
  return {
    availableFunds: query.data ?? null,
    isFundsLoading: query.isPending,
    fundsError: query.error instanceof Error ? query.error.message : null,
    fetchAvailableFunds: query.refetch,
  }
}
