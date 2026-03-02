import { CancelledError } from '@tanstack/react-query'
import {
  makeApiUrl,
  portfolioPositionsPath,
  PORTFOLIO_SYNC_PATH,
  QUALIFIED_SIGNALS_SYNC_PATH,
  QUALIFIED_SIGNALS_SYNC_EEUU_PATH,
  qualifiedSignalsPath,
  tradeJournalOperationsPath,
  AVAILABLE_FUNDS_PATH,
  STOCKS_ORDER_RISK_DEFAULTS_PATH,
  USER_STOCKS_PATH,
} from './api'
import { extractApiErrorMessage, isAbortError } from './http'
import type { QualifiedSignalsMarketScope } from '../types/stocks'
import type {
  PortfolioPositionsResponse,
  PortfolioSyncResponse,
  QualifiedStockSignalsResponse,
  QualifiedStockSignalsSyncResponse,
  AvailableFundsResponse,
  OrderRiskDefaultsResponse,
  TradeJournalOperationsResponse,
  UserStocksPayloadResponse,
} from '../types/stocks'

const DEFAULT_GET_TIMEOUT_MS = 200000

async function fetchJson<T>(
  url: string,
  options: { signal?: AbortSignal; timeoutMs?: number; method?: string; body?: string },
): Promise<T> {
  const { signal, timeoutMs = DEFAULT_GET_TIMEOUT_MS, method = 'GET', body } = options
  const controller = new AbortController()
  let timedOut = false
  const timeout = window.setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  let removeAbortListener: (() => void) | null = null
  if (signal) {
    const onAbort = () => controller.abort()
    if (signal.aborted) {
      onAbort()
    } else {
      signal.addEventListener('abort', onAbort, { once: true })
      removeAbortListener = () => signal.removeEventListener('abort', onAbort)
    }
  }
  try {
    try {
      const response = await fetch(url, {
        method,
        signal: controller.signal,
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body,
      })
      if (!response.ok) {
        const message = await extractApiErrorMessage(response, `Request failed (${response.status})`)
        throw new Error(message)
      }
      return (await response.json()) as T
    } catch (error) {
      if (isAbortError(error)) {
        if (timedOut) {
          throw new Error(`Превышено время ожидания ответа сервера (${timeoutMs} мс).`)
        }
        throw new CancelledError({ silent: true })
      }
      throw error
    }
  } finally {
    window.clearTimeout(timeout)
    removeAbortListener?.()
  }
}

export async function fetchPortfolioPositions(
  scope: QualifiedSignalsMarketScope,
  signal?: AbortSignal,
): Promise<PortfolioPositionsResponse> {
  return fetchJson(makeApiUrl(portfolioPositionsPath(scope)), { signal })
}

export async function fetchQualifiedSignals(
  scope: QualifiedSignalsMarketScope,
  signal?: AbortSignal,
): Promise<QualifiedStockSignalsResponse> {
  return fetchJson(makeApiUrl(qualifiedSignalsPath(scope)), { signal })
}

export async function syncPortfolio(): Promise<PortfolioSyncResponse> {
  return fetchJson(makeApiUrl(PORTFOLIO_SYNC_PATH), { method: 'POST' })
}

export async function syncQualifiedSignals(
  scope: QualifiedSignalsMarketScope,
): Promise<QualifiedStockSignalsSyncResponse> {
  const path =
    scope === 'eeuu' ? QUALIFIED_SIGNALS_SYNC_EEUU_PATH : QUALIFIED_SIGNALS_SYNC_PATH
  return fetchJson(makeApiUrl(path), { method: 'POST' })
}

export async function fetchAvailableFunds(signal?: AbortSignal): Promise<AvailableFundsResponse> {
  return fetchJson(makeApiUrl(AVAILABLE_FUNDS_PATH), { signal })
}

export async function fetchRiskDefaults(
  signal?: AbortSignal,
): Promise<OrderRiskDefaultsResponse> {
  return fetchJson(makeApiUrl(STOCKS_ORDER_RISK_DEFAULTS_PATH), { signal })
}

export async function fetchTradeJournalOperations(
  scope: QualifiedSignalsMarketScope,
  signal?: AbortSignal,
): Promise<TradeJournalOperationsResponse> {
  return fetchJson(makeApiUrl(tradeJournalOperationsPath(scope)), { signal })
}

export async function fetchUserStocks(signal?: AbortSignal): Promise<UserStocksPayloadResponse> {
  return fetchJson(makeApiUrl(USER_STOCKS_PATH), { signal })
}
