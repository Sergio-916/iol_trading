import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AVAILABLE_FUNDS_PATH,
  makeApiUrl,
  QUALIFIED_SIGNALS_PATH,
  QUALIFIED_SIGNALS_SYNC_PATH,
  STOCKS_ORDER_RISK_DEFAULTS_PATH,
  STOCKS_BUY_ORDER_PATH,
  STOCKS_SELL_ORDER_PATH,
} from '../lib/api'
import { extractApiErrorMessage, fetchWithTimeout } from '../lib/http'
import { formatCurrency, formatNumber, formatPercent, statNumber } from '../lib/format'
import { OrderActionButtons } from '../components/OrderActionButtons'
import { OrderDialog } from '../components/OrderDialog'
import type {
  QualifiedStockSignal,
  QualifiedStockSignalsResponse,
  QualifiedStockSignalsSyncResponse,
  StockBuyRequest,
  StockBuyResponse,
  AvailableFundsResponse,
  OrderRiskDefaultsResponse,
  StockSellRequest,
  StockSellResponse,
} from '../types/stocks'

const ORDER_PLAZO_DEFAULT = 't0'
type OrderSide = 'buy' | 'sell'

function brokerCurrencyBySymbol(currency: string): string[] {
  const normalized = currency.trim().toUpperCase()
  if (normalized === 'ARS') {
    return ['peso_Argentino']
  }
  if (normalized === 'USD') {
    return ['dolar_Estadounidense']
  }
  return [normalized]
}

function parsePositiveDecimalInput(value: string): number | null {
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

function buildRiskPriceDefaults(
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

export function QualifiedSignalsPage() {
  const [data, setData] = useState<QualifiedStockSignalsResponse | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isSyncing, setIsSyncing] = useState(false)
  const [isOrdering, setIsOrdering] = useState(false)
  const [isFundsLoading, setIsFundsLoading] = useState(false)
  const [orderTarget, setOrderTarget] = useState<QualifiedStockSignal | null>(null)
  const [orderSide, setOrderSide] = useState<OrderSide>('buy')
  const [orderQuantityInput, setOrderQuantityInput] = useState('1')
  const [stopLossEnabled, setStopLossEnabled] = useState(false)
  const [takeProfitEnabled, setTakeProfitEnabled] = useState(false)
  const [stopLossPriceInput, setStopLossPriceInput] = useState('')
  const [takeProfitPriceInput, setTakeProfitPriceInput] = useState('')
  const [riskDefaults, setRiskDefaults] = useState<OrderRiskDefaultsResponse | null>(null)
  const [availableFunds, setAvailableFunds] = useState<AvailableFundsResponse | null>(null)
  const [fundsError, setFundsError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [syncMessage, setSyncMessage] = useState<string | null>(null)
  const items = data?.items ?? []

  const summary = useMemo(() => {
    const list = data?.items ?? []
    let buy = 0
    let sell = 0
    let none = 0
    for (const item of list) {
      if (item.signal === 'buy') buy += 1
      else if (item.signal === 'sell') sell += 1
      else none += 1
    }
    return { buy, sell, none }
  }, [data])

  const targetFunds = useMemo(() => {
    if (!orderTarget || !availableFunds) {
      return null
    }
    const currencies = brokerCurrencyBySymbol(orderTarget.currency)
    return (
      availableFunds.items.find((item) =>
        currencies.some((expected) => item.currency.toLowerCase() === expected.toLowerCase()),
      ) ?? null
    )
  }, [availableFunds, orderTarget])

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

  const projectedFunds = useMemo(() => {
    if (!targetFunds || !orderTarget || orderTarget.last_close === null || parsedOrderQuantity === null) {
      return null
    }
    const dealAmount = orderTarget.last_close * parsedOrderQuantity
    const freeAfter =
      orderSide === 'buy' ? targetFunds.available_to_operate - dealAmount : targetFunds.available_to_operate + dealAmount
    return { dealAmount, freeAfter }
  }, [targetFunds, orderTarget, parsedOrderQuantity, orderSide])

  async function fetchSignals(signal?: AbortSignal): Promise<void> {
    setError(null)
    setIsLoading(true)
    try {
      const response = await fetch(makeApiUrl(QUALIFIED_SIGNALS_PATH), { signal })
      if (!response.ok) {
        throw new Error(`Не удалось загрузить сигналы (${response.status})`)
      }
      const payload = (await response.json()) as QualifiedStockSignalsResponse
      setData(payload)
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return
      }
      setError(err instanceof Error ? err.message : 'Ошибка загрузки сигналов')
    } finally {
      setIsLoading(false)
    }
  }

  async function syncSignals(): Promise<void> {
    setError(null)
    setSyncMessage(null)
    setIsSyncing(true)
    try {
      const response = await fetch(makeApiUrl(QUALIFIED_SIGNALS_SYNC_PATH), { method: 'POST' })
      if (!response.ok) {
        throw new Error(`Не удалось синхронизировать сигналы (${response.status})`)
      }
      const payload = (await response.json()) as QualifiedStockSignalsSyncResponse
      setSyncMessage(`Синхронизировано: ${payload.upserted}, удалено: ${payload.removed}`)
      await fetchSignals()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Ошибка синхронизации сигналов')
    } finally {
      setIsSyncing(false)
    }
  }

  async function fetchRiskDefaults(signal?: AbortSignal): Promise<void> {
    try {
      const response = await fetch(makeApiUrl(STOCKS_ORDER_RISK_DEFAULTS_PATH), { signal })
      if (!response.ok) {
        throw new Error(`Не удалось загрузить настройки риска (${response.status})`)
      }
      const payload = (await response.json()) as OrderRiskDefaultsResponse
      setRiskDefaults(payload)
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return
      }
      setRiskDefaults({
        risk_per_trade: 0,
        sl_atr_mult: 0,
        tp_rr: 0,
      })
    }
  }

  const fetchAvailableFunds = useCallback(
    async (force = false): Promise<void> => {
      if (!force && availableFunds !== null) {
        return
      }
      if (isFundsLoading) {
        return
      }
      setFundsError(null)
      setIsFundsLoading(true)
      try {
        const response = await fetch(makeApiUrl(AVAILABLE_FUNDS_PATH))
        if (!response.ok) {
          throw new Error(`Не удалось загрузить доступный лимит (${response.status})`)
        }
        const payload = (await response.json()) as AvailableFundsResponse
        setAvailableFunds(payload)
      } catch (err) {
        setFundsError(err instanceof Error ? err.message : 'Ошибка загрузки доступного лимита')
      } finally {
        setIsFundsLoading(false)
      }
    },
    [availableFunds, isFundsLoading],
  )

  function openOrderDialog(item: QualifiedStockSignal, side: OrderSide): void {
    setError(null)
    setSyncMessage(null)
    setOrderTarget(item)
    setOrderSide(side)
    setOrderQuantityInput('1')
    setStopLossEnabled(false)
    setTakeProfitEnabled(false)
    const defaults = buildRiskPriceDefaults(side, item.last_close, riskDefaults)
    setStopLossPriceInput(defaults.stopLossPriceInput)
    setTakeProfitPriceInput(defaults.takeProfitPriceInput)
    void fetchAvailableFunds()
  }

  function closeOrderDialog(): void {
    if (isOrdering) {
      return
    }
    setOrderTarget(null)
  }

  async function submitOrder(): Promise<void> {
    if (!orderTarget) {
      return
    }
    if (orderTarget.last_close === null) {
      setError('Невозможно отправить ордер: отсутствует цена в snapshot таблице.')
      return
    }
    if (parsedOrderQuantity === null) {
      setError('Количество должно быть больше 0.')
      return
    }
    const stopLossPrice = parsePositiveDecimalInput(stopLossPriceInput)
    const takeProfitPrice = parsePositiveDecimalInput(takeProfitPriceInput)
    if (stopLossEnabled && stopLossPrice === null) {
      setError('Укажи корректную цену Stop-loss.')
      return
    }
    if (takeProfitEnabled && takeProfitPrice === null) {
      setError('Укажи корректную цену Take-profit.')
      return
    }

    const basePayload = {
      simbolo: orderTarget.symbol,
      mercado: orderTarget.market,
      plazo: ORDER_PLAZO_DEFAULT,
      currency: orderTarget.currency,
      cantidad: parsedOrderQuantity,
      precio: orderTarget.last_close,
      tipoOrden: 'precioLimite',
      monto: 0,
      idFuente: 0,
      timeframe: orderTarget.timeframe,
      stop_loss_enabled: stopLossEnabled,
      take_profit_enabled: takeProfitEnabled,
      stop_loss_price: stopLossEnabled ? stopLossPrice : null,
      take_profit_price: takeProfitEnabled ? takeProfitPrice : null,
    }
    const endpoint = orderSide === 'buy' ? STOCKS_BUY_ORDER_PATH : STOCKS_SELL_ORDER_PATH

    setError(null)
    setSyncMessage(null)
    setIsOrdering(true)
    try {
      const response = await fetchWithTimeout(
        makeApiUrl(endpoint),
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(basePayload as StockBuyRequest | StockSellRequest),
        },
        35000,
      )
      if (!response.ok) {
        throw new Error(
          await extractApiErrorMessage(
            response,
            `Не удалось отправить ${orderSide === 'buy' ? 'покупку' : 'продажу'} (${response.status})`,
          ),
        )
      }

      const result = (await response.json()) as StockBuyResponse | StockSellResponse
      const actionText = orderSide === 'buy' ? 'Покупка' : 'Продажа'
      setSyncMessage(
        `${actionText} отправлена: ${result.symbol} x${result.quantity}. Журнал v${result.stream_version}, ` +
          `портфель ${result.portfolio_upserted}/${result.portfolio_removed}. ` +
          `Сигналы не пересчитывались (обновляются только кнопкой "Пересчитать и синхронизировать").`,
      )
      setOrderTarget(null)
      await fetchSignals()
      await fetchAvailableFunds(true)
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        setError('Превышено время ожидания ответа по ордеру. Проверь статус в журнале/портфеле и попробуй позже.')
      } else {
        setError(err instanceof Error ? err.message : 'Ошибка отправки ордера')
      }
    } finally {
      setIsOrdering(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void fetchSignals(controller.signal)
    void fetchAvailableFunds()
    void fetchRiskDefaults(controller.signal)
    return () => controller.abort()
  }, [fetchAvailableFunds])

  return (
    <section className="page-section">
      <section className="dashboard-header">
        <div>
          <p className="eyebrow">IOL Trading</p>
          <h1>Квалифицированные акции</h1>
          <p className="subtitle">Сигналы из snapshot-таблицы backend.</p>
        </div>
        <div className="header-actions">
          <button type="button" className="btn secondary" onClick={() => void fetchSignals()}>
            Обновить
          </button>
          <button type="button" className="btn primary" onClick={() => void syncSignals()} disabled={isSyncing}>
            {isSyncing ? 'Синхронизация...' : 'Пересчитать и синхронизировать'}
          </button>
        </div>
      </section>

      {error ? <div className="status error">{error}</div> : null}
      {syncMessage ? <div className="status success">{syncMessage}</div> : null}

      <section className="metrics">
        <article className="metric-card">
          <p className="metric-label">Квалифицировано</p>
          <p className="metric-value">{data?.count ?? 0}</p>
        </article>
        <article className="metric-card">
          <p className="metric-label">Buy / Sell / None</p>
          <p className="metric-value">
            <span className="positive">{summary.buy}</span> / <span className="negative">{summary.sell}</span> /{' '}
            {summary.none}
          </p>
        </article>
        <article className="metric-card">
          <p className="metric-label">Обработано</p>
          <p className="metric-value">{data?.processed ?? 0}</p>
        </article>
        <article className="metric-card">
          <p className="metric-label">Пропущено (нет данных)</p>
          <p className="metric-value">{data?.skipped_empty ?? 0}</p>
        </article>
      </section>

      <section className="table-wrap">
        {isLoading ? (
          <div className="status neutral">Загрузка сигналов...</div>
        ) : items.length === 0 ? (
          <div className="status neutral">Нет квалифицированных акций.</div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Тикер</th>
                <th>Сигнал</th>
                <th>Цена</th>
                <th>Дата сигнала</th>
                <th>Return %</th>
                <th>Sharpe</th>
                <th>Max DD %</th>
                <th>Win Rate %</th>
                <th>SQN</th>
                <th>Действие</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const ret = statNumber(item.stats, 'Return [%]')
                const sharpe = statNumber(item.stats, 'Sharpe Ratio')
                const maxDd = statNumber(item.stats, 'Max. Drawdown [%]')
                const winRate = statNumber(item.stats, 'Win Rate [%]')
                const sqn = statNumber(item.stats, 'SQN')
                return (
                  <tr key={`${item.symbol}-${item.market}-${item.timeframe}-${item.currency}`}>
                    <td>
                      <span className="symbol">{item.symbol}</span>
                      <span className="meta">
                        {item.market} · {item.timeframe} · {item.currency}
                      </span>
                    </td>
                    <td>
                      <span className={`signal-badge ${item.signal}`}>{item.signal.toUpperCase()}</span>
                    </td>
                    <td>{item.last_close === null ? '-' : formatCurrency(item.last_close, item.currency)}</td>
                    <td>{item.signal_date ?? '-'}</td>
                    <td className={(ret ?? 0) >= 0 ? 'positive' : 'negative'}>
                      {ret === null ? '-' : formatPercent(ret)}
                    </td>
                    <td>{sharpe === null ? '-' : formatNumber(sharpe)}</td>
                    <td>{maxDd === null ? '-' : formatNumber(maxDd)}</td>
                    <td>{winRate === null ? '-' : formatNumber(winRate)}</td>
                    <td>{sqn === null ? '-' : formatNumber(sqn)}</td>
                    <td>
                      <OrderActionButtons
                        onBuy={() => openOrderDialog(item, 'buy')}
                        onSell={() => openOrderDialog(item, 'sell')}
                        buyDisabled={item.last_close === null || isOrdering}
                        sellDisabled={item.last_close === null || isOrdering}
                      />
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </section>

      {orderTarget ? (
        <OrderDialog
          side={orderSide}
          symbol={orderTarget.symbol}
          market={orderTarget.market}
          currency={orderTarget.currency}
          price={orderTarget.last_close}
          isFundsLoading={isFundsLoading}
          fundsError={fundsError}
          fundsCurrency={targetFunds?.currency ?? null}
          availableToOperate={targetFunds?.available_to_operate ?? null}
          totalInPesos={availableFunds?.total_in_pesos ?? 0}
          quantityInputId="order-quantity"
          quantityInput={orderQuantityInput}
          onQuantityChange={setOrderQuantityInput}
          riskDefaults={riskDefaults}
          stopLossEnabled={stopLossEnabled}
          takeProfitEnabled={takeProfitEnabled}
          stopLossPriceInput={stopLossPriceInput}
          takeProfitPriceInput={takeProfitPriceInput}
          onStopLossEnabledChange={setStopLossEnabled}
          onTakeProfitEnabledChange={setTakeProfitEnabled}
          onStopLossPriceInputChange={setStopLossPriceInput}
          onTakeProfitPriceInputChange={setTakeProfitPriceInput}
          orderAmount={
            orderTarget.last_close !== null && parsedOrderQuantity !== null
              ? orderTarget.last_close * parsedOrderQuantity
              : null
          }
          projectedFreeAfter={projectedFunds?.freeAfter ?? null}
          isSubmitting={isOrdering}
          onCancel={closeOrderDialog}
          onSubmit={() => void submitOrder()}
        />
      ) : null}
    </section>
  )
}
