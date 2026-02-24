import { makeApiUrl, STOCKS_BUY_ORDER_PATH, STOCKS_SELL_ORDER_PATH } from './api'
import { extractApiErrorMessage, fetchWithTimeout } from './http'
import type { OrderSide } from './orderHelpers'
import type { StockBuyRequest, StockBuyResponse, StockSellRequest, StockSellResponse } from '../types/stocks'

type StockOrderPayload = StockBuyRequest | StockSellRequest
type StockOrderResult = StockBuyResponse | StockSellResponse

export async function submitStockOrder(side: OrderSide, payload: StockOrderPayload): Promise<StockOrderResult> {
  const endpoint = side === 'buy' ? STOCKS_BUY_ORDER_PATH : STOCKS_SELL_ORDER_PATH
  const response = await fetchWithTimeout(
    makeApiUrl(endpoint),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    35000,
  )
  if (!response.ok) {
    throw new Error(
      await extractApiErrorMessage(
        response,
        `Не удалось отправить ${side === 'buy' ? 'покупку' : 'продажу'} (${response.status})`,
      ),
    )
  }
  return (await response.json()) as StockOrderResult
}
