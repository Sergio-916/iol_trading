import { useQuery } from '@tanstack/react-query'
import { queryKeys } from '../lib/queryKeys'
import { fetchUserStocks } from '../lib/apiFetchers'

export function useUserStocks() {
  return useQuery({
    queryKey: queryKeys.userStocks.list(),
    queryFn: ({ signal }) => fetchUserStocks(signal),
  })
}
