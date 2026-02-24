import { makeApiUrl, PORTFOLIO_POSITION_LIMITS_PATH } from './api'
import { extractApiErrorMessage, fetchWithTimeout } from './http'
import type {
  PortfolioPositionLimitsUpdateRequest,
  PortfolioPositionLimitsUpdateResponse,
} from '../types/stocks'

export async function updatePortfolioPositionLimits(
  payload: PortfolioPositionLimitsUpdateRequest,
): Promise<PortfolioPositionLimitsUpdateResponse> {
  const response = await fetchWithTimeout(
    makeApiUrl(PORTFOLIO_POSITION_LIMITS_PATH),
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    20000,
  )
  if (!response.ok) {
    throw new Error(
      await extractApiErrorMessage(response, `Не удалось обновить SL/TP лимиты (${response.status})`),
    )
  }
  return (await response.json()) as PortfolioPositionLimitsUpdateResponse
}
