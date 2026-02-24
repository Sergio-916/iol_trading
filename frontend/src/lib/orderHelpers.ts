import type { AvailableFundsItem, AvailableFundsResponse, OrderRiskDefaultsResponse } from '../types/stocks'

export const ORDER_PLAZO_DEFAULT = 't0'

export type OrderSide = 'buy' | 'sell'

export function brokerCurrencyBySymbol(currency: string): string[] {
  const normalized = currency.trim().toUpperCase()
  if (normalized === 'ARS') {
    return ['peso_Argentino']
  }
  if (normalized === 'USD') {
    return ['dolar_Estadounidense']
  }
  return [normalized]
}

export function findFundsItemBySymbolCurrency(
  availableFunds: AvailableFundsResponse | null,
  symbolCurrency: string,
): AvailableFundsItem | null {
  if (!availableFunds) {
    return null
  }
  const currencies = brokerCurrencyBySymbol(symbolCurrency)
  return (
    availableFunds.items.find((item) =>
      currencies.some((expected) => item.currency.toLowerCase() === expected.toLowerCase()),
    ) ?? null
  )
}

export function parsePositiveDecimalInput(value: string): number | null {
  const normalized = value.trim().replace(',', '.')
  if (!normalized) {
    return null
  }
  const parsed = Number(normalized)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return null
  }
  return parsed
}

function riskRatio(value: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    return 0
  }
  return value > 1 ? value / 100 : value
}

function formatPriceInput(value: number | null): string {
  if (value === null || !Number.isFinite(value) || value <= 0) {
    return ''
  }
  return value.toFixed(2)
}

export function buildRiskPriceDefaults(
  side: OrderSide,
  price: number | null,
  defaults: OrderRiskDefaultsResponse | null,
): { stopLossPriceInput: string; takeProfitPriceInput: string } {
  if (price === null || !Number.isFinite(price) || price <= 0 || defaults === null) {
    return { stopLossPriceInput: '', takeProfitPriceInput: '' }
  }
  const rr = Number.isFinite(defaults.tp_rr) && defaults.tp_rr > 0 ? defaults.tp_rr : 0
  const distance = price * riskRatio(defaults.risk_per_trade)
  if (distance <= 0) {
    return { stopLossPriceInput: '', takeProfitPriceInput: '' }
  }
  if (side === 'buy') {
    return {
      stopLossPriceInput: formatPriceInput(Math.max(price - distance, 0)),
      takeProfitPriceInput: formatPriceInput(price + distance * rr),
    }
  }
  return {
    stopLossPriceInput: formatPriceInput(price + distance),
    takeProfitPriceInput: formatPriceInput(Math.max(price - distance * rr, 0)),
  }
}

export function calculateProjectedFreeAfter(
  side: OrderSide,
  availableToOperate: number,
  price: number,
  quantity: number,
): number {
  const dealAmount = price * quantity
  return side === 'buy' ? availableToOperate - dealAmount : availableToOperate + dealAmount
}

