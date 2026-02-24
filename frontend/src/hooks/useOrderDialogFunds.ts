import { useMemo } from 'react'
import {
  calculateProjectedFreeAfter,
  findFundsItemBySymbolCurrency,
  type OrderSide,
} from '../lib/orderHelpers'
import type { AvailableFundsResponse } from '../types/stocks'

type OrderTargetCurrency = { currency: string }

export function useOrderDialogFunds(
  orderTarget: OrderTargetCurrency | null,
  orderPrice: number | null,
  snapshotPrice: number | null,
  parsedOrderQuantity: number | null,
  orderSide: OrderSide,
  availableFunds: AvailableFundsResponse | null,
) {
  const effectiveOrderPrice = useMemo(() => {
    if (orderPrice !== null && Number.isFinite(orderPrice) && orderPrice > 0) {
      return orderPrice
    }
    if (snapshotPrice !== null && Number.isFinite(snapshotPrice) && snapshotPrice > 0) {
      return snapshotPrice
    }
    return null
  }, [orderPrice, snapshotPrice])

  const targetFunds = useMemo(() => {
    if (!orderTarget) {
      return null
    }
    return findFundsItemBySymbolCurrency(availableFunds, orderTarget.currency)
  }, [availableFunds, orderTarget])

  const projectedFunds = useMemo(() => {
    if (!targetFunds || !orderTarget || effectiveOrderPrice === null || parsedOrderQuantity === null) {
      return null
    }
    const freeAfter = calculateProjectedFreeAfter(
      orderSide,
      targetFunds.available_to_operate,
      effectiveOrderPrice,
      parsedOrderQuantity,
    )
    return { dealAmount: effectiveOrderPrice * parsedOrderQuantity, freeAfter }
  }, [targetFunds, orderTarget, effectiveOrderPrice, parsedOrderQuantity, orderSide])

  return { effectiveOrderPrice, targetFunds, projectedFunds }
}
