import type { QualifiedSignal } from '../types/stocks'

const numberFormatter = new Intl.NumberFormat('ru-RU', {
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
})

export function formatNumber(value: number): string {
  return numberFormatter.format(value)
}

export function formatSignedNumber(value: number): string {
  if (value === 0) {
    return '0'
  }
  return `${value > 0 ? '+' : ''}${formatNumber(value)}`
}

export function formatPercent(value: number): string {
  return `${value > 0 ? '+' : ''}${formatNumber(value)}%`
}

export function normalizeCurrencyCode(currency: string): string {
  const normalized = currency.trim().toUpperCase()
  if (normalized === '1' || normalized === 'PESO_ARGENTINO' || normalized === 'PESO-ARGENTINO') {
    return 'ARS'
  }
  if (normalized === 'DOLAR_ESTADOUNIDENSE' || normalized === 'DOLAR-ESTADOUNIDENSE') {
    return 'USD'
  }
  return normalized
}

export function formatCurrency(value: number, currency: string): string {
  const normalizedCurrency = normalizeCurrencyCode(currency)
  if (/^[A-Z]{3}$/.test(normalizedCurrency)) {
    return new Intl.NumberFormat('ru-RU', {
      style: 'currency',
      currency: normalizedCurrency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(value)
  }
  return `${formatNumber(value)} ${normalizedCurrency}`
}

export function formatDateTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return '-'
  }
  return date.toLocaleString('ru-RU')
}

export function formatDate(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return '-'
  }
  return date.toLocaleDateString('ru-RU')
}

export function statNumber(stats: Record<string, unknown>, key: string): number | null {
  const value = stats[key]
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return null
  }
  return value
}

export function trendStateArrow(state: QualifiedSignal): string {
  if (state === 'buy') return '↗'
  if (state === 'sell') return '↘'
  return '→'
}
