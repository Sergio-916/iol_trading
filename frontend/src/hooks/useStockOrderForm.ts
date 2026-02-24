import { useCallback, useMemo, useState } from 'react'
import {
  buildRiskPriceDefaults,
  parsePositiveDecimalInput,
  type OrderSide,
} from '../lib/orderHelpers'
import type { OrderRiskDefaultsResponse } from '../types/stocks'

type SubmitValidationResult = {
  quantity: number
  stopLossPrice: number | null
  takeProfitPrice: number | null
}

export function useStockOrderForm(riskDefaults: OrderRiskDefaultsResponse | null) {
  const [orderSide, setOrderSide] = useState<OrderSide>('buy')
  const [orderQuantityInput, setOrderQuantityInput] = useState('1')
  const [stopLossEnabled, setStopLossEnabled] = useState(false)
  const [takeProfitEnabled, setTakeProfitEnabled] = useState(false)
  const [stopLossPriceInput, setStopLossPriceInput] = useState('')
  const [takeProfitPriceInput, setTakeProfitPriceInput] = useState('')

  const parsedOrderQuantity = useMemo(() => {
    const trimmed = orderQuantityInput.trim()
    if (!trimmed) {
      return null
    }
    const value = Number(trimmed)
    if (!Number.isInteger(value) || value < 1) {
      return null
    }
    return value
  }, [orderQuantityInput])

  const applyRiskDefaults = useCallback(
    (side: OrderSide, price: number | null): void => {
      const defaults = buildRiskPriceDefaults(side, price, riskDefaults)
      setStopLossPriceInput(defaults.stopLossPriceInput)
      setTakeProfitPriceInput(defaults.takeProfitPriceInput)
    },
    [riskDefaults],
  )

  const initOrderForm = useCallback(
    (side: OrderSide, price: number | null): void => {
      setOrderSide(side)
      setOrderQuantityInput('1')
      setStopLossEnabled(false)
      setTakeProfitEnabled(false)
      applyRiskDefaults(side, price)
    },
    [applyRiskDefaults],
  )

  const validateSubmit = useCallback((): SubmitValidationResult | { error: string } => {
    if (parsedOrderQuantity === null) {
      return { error: 'Количество должно быть больше 0.' }
    }
    const stopLossPrice = parsePositiveDecimalInput(stopLossPriceInput)
    const takeProfitPrice = parsePositiveDecimalInput(takeProfitPriceInput)
    if (stopLossEnabled && stopLossPrice === null) {
      return { error: 'Укажи корректную цену Stop-loss.' }
    }
    if (takeProfitEnabled && takeProfitPrice === null) {
      return { error: 'Укажи корректную цену Take-profit.' }
    }
    return { quantity: parsedOrderQuantity, stopLossPrice, takeProfitPrice }
  }, [
    parsedOrderQuantity,
    stopLossPriceInput,
    takeProfitPriceInput,
    stopLossEnabled,
    takeProfitEnabled,
  ])

  return {
    orderSide,
    setOrderSide,
    orderQuantityInput,
    setOrderQuantityInput,
    stopLossEnabled,
    setStopLossEnabled,
    takeProfitEnabled,
    setTakeProfitEnabled,
    stopLossPriceInput,
    setStopLossPriceInput,
    takeProfitPriceInput,
    setTakeProfitPriceInput,
    parsedOrderQuantity,
    initOrderForm,
    applyRiskDefaults,
    validateSubmit,
  }
}
