import { useMutation, useQueryClient } from '@tanstack/react-query'
import { submitStockOrder } from '../lib/stockOrders'
import { queryKeys } from '../lib/queryKeys'
import type { OrderSide } from '../lib/orderHelpers'
import type { StockBuyRequest } from '../types/stocks'
import type { StockBuyResponse } from '../types/stocks'

export type SubmitOrderVariables = { orderSide: OrderSide; basePayload: StockBuyRequest }

export function useSubmitOrderMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ orderSide, basePayload }: SubmitOrderVariables) =>
      submitStockOrder(orderSide, basePayload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.portfolio.all })
      queryClient.invalidateQueries({ queryKey: queryKeys.qualifiedSignals.all })
      queryClient.invalidateQueries({ queryKey: queryKeys.availableFunds() })
    },
  })
}

export function formatSubmitOrderSuccessMessage(
  result: StockBuyResponse,
  orderSide: OrderSide,
  successMessageSuffix: string,
): string {
  const actionText = orderSide === 'buy' ? 'Покупка' : 'Продажа'
  return (
    `${actionText} отправлена: ${result.symbol} x${result.quantity}. Журнал v${result.stream_version}, ` +
    `портфель ${result.portfolio_upserted}/${result.portfolio_removed}. ` +
    `Сигналы не пересчитывались (${successMessageSuffix}).`
  )
}
