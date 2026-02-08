import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AVAILABLE_FUNDS_PATH,
  makeApiUrl,
  PORTFOLIO_POSITIONS_PATH,
  PORTFOLIO_SYNC_PATH,
  STOCKS_ORDER_RISK_DEFAULTS_PATH,
  STOCKS_BUY_ORDER_PATH,
  STOCKS_SELL_ORDER_PATH,
} from '../lib/api'
import { extractApiErrorMessage, fetchWithTimeout } from '../lib/http'
import {
  formatCurrency,
  formatDate,
  formatDateTime,
  formatNumber,
  formatPercent,
  formatSignedNumber,
  normalizeCurrencyCode,
} from '../lib/format'
import { OrderActionButtons } from '../components/OrderActionButtons'
import { OrderDialog } from '../components/OrderDialog'
import type {
  AvailableFundsResponse,
  OrderRiskDefaultsResponse,
  PortfolioPosition,
  PortfolioPositionsResponse,
  PortfolioSyncResponse,
  StockBuyRequest,
  StockBuyResponse,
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

export function PortfolioPage() {
  const [positions, setPositions] = useState<PortfolioPosition[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [isSyncing, setIsSyncing] = useState(false)
  const [isOrdering, setIsOrdering] = useState(false)
  const [isFundsLoading, setIsFundsLoading] = useState(false)
  const [orderTarget, setOrderTarget] = useState<PortfolioPosition | null>(null)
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

  const summary = useMemo(() => {
    const valuations = new Map<string, number>()
    const gains = new Map<string, number>()
    const immediate = new Map<string, number>()

    let profitableCount = 0
    let losingCount = 0
    let maxUpdatedAt = ''

    for (const position of positions) {
      const currency = position.currency.toUpperCase() || 'N/A'
      valuations.set(currency, (valuations.get(currency) ?? 0) + position.valuation)
      gains.set(currency, (gains.get(currency) ?? 0) + position.gain_money)

      if (position.available_immediate !== null) {
        immediate.set(currency, (immediate.get(currency) ?? 0) + position.available_immediate)
      }

      if (position.gain_money > 0) {
        profitableCount += 1
      } else if (position.gain_money < 0) {
        losingCount += 1
      }

      if (!maxUpdatedAt || new Date(position.updated_at) > new Date(maxUpdatedAt)) {
        maxUpdatedAt = position.updated_at
      }
    }

    return {
      valuations: Array.from(valuations.entries()),
      gains: Array.from(gains.entries()),
      immediate: Array.from(immediate.entries()),
      profitableCount,
      losingCount,
      maxUpdatedAt,
    }
  }, [positions])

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

  const projectedFunds = useMemo(() => {
    if (!targetFunds || !orderTarget || parsedOrderQuantity === null) {
      return null
    }
    const dealAmount = orderTarget.last_price * parsedOrderQuantity
    const freeAfter =
      orderSide === 'buy' ? targetFunds.available_to_operate - dealAmount : targetFunds.available_to_operate + dealAmount
    return { dealAmount, freeAfter }
  }, [targetFunds, orderTarget, parsedOrderQuantity, orderSide])

  async function fetchPositions(signal?: AbortSignal): Promise<void> {
    setError(null)
    setSyncMessage(null)
    setIsLoading(true)
    try {
      const response = await fetch(makeApiUrl(PORTFOLIO_POSITIONS_PATH), { signal })
      if (!response.ok) {
        throw new Error(`Не удалось загрузить портфель (${response.status})`)
      }

      const data = (await response.json()) as PortfolioPositionsResponse
      setPositions(data.positions ?? [])
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return
      }
      const message = err instanceof Error ? err.message : 'Ошибка загрузки портфеля'
      setError(message)
    } finally {
      setIsLoading(false)
    }
  }

  async function syncPortfolio(): Promise<void> {
    setError(null)
    setSyncMessage(null)
    setIsSyncing(true)
    try {
      const response = await fetch(makeApiUrl(PORTFOLIO_SYNC_PATH), {
        method: 'POST',
      })
      if (!response.ok) {
        throw new Error(`Не удалось синхронизировать портфель (${response.status})`)
      }
      const data = (await response.json()) as PortfolioSyncResponse
      setSyncMessage(`Синхронизировано: ${data.upserted}, удалено: ${data.removed}`)
      await fetchPositions()
      await fetchAvailableFunds(true)
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Ошибка синхронизации портфеля'
      setError(message)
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

  function openOrderDialog(position: PortfolioPosition, side: OrderSide): void {
    setError(null)
    setSyncMessage(null)
    setOrderTarget(position)
    setOrderSide(side)
    setOrderQuantityInput('1')
    setStopLossEnabled(false)
    setTakeProfitEnabled(false)
    const defaults = buildRiskPriceDefaults(side, position.last_price, riskDefaults)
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
    if (!Number.isFinite(orderTarget.last_price) || orderTarget.last_price <= 0) {
      setError('Невозможно отправить ордер: отсутствует корректная цена.')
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
      precio: orderTarget.last_price,
      tipoOrden: 'precioLimite',
      monto: 0,
      idFuente: 0,
      timeframe: null,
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
          `Сигналы не пересчитывались (обновляются только на странице сигналов по кнопке пересчёта).`,
      )
      setOrderTarget(null)
      await fetchPositions()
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
    void fetchPositions(controller.signal)
    void fetchAvailableFunds()
    void fetchRiskDefaults(controller.signal)
    return () => {
      controller.abort()
    }
  }, [fetchAvailableFunds])

  return (
    <section className="page-section">
      <section className="dashboard-header">
        <div>
          <p className="eyebrow">IOL Trading</p>
          <h1>Портфель акций</h1>
          <p className="subtitle">
            Текущие позиции из snapshot-таблицы backend.
            {summary.maxUpdatedAt ? ` Обновлено: ${formatDateTime(summary.maxUpdatedAt)}` : ''}
          </p>
        </div>
        <div className="header-actions">
          <button type="button" className="btn secondary" onClick={() => void fetchPositions()}>
            Обновить
          </button>
          <button type="button" className="btn primary" onClick={() => void syncPortfolio()} disabled={isSyncing}>
            {isSyncing ? 'Синхронизация...' : 'Синхронизировать с IOL'}
          </button>
        </div>
      </section>

      {error ? <div className="status error">{error}</div> : null}
      {syncMessage ? <div className="status success">{syncMessage}</div> : null}

      <section className="metrics">
        <article className="metric-card">
          <p className="metric-label">Всего позиций</p>
          <p className="metric-value">{positions.length}</p>
        </article>
        <article className="metric-card">
          <p className="metric-label">Прибыльные / убыточные</p>
          <p className="metric-value">
            {summary.profitableCount} / {summary.losingCount}
          </p>
        </article>
        <article className="metric-card">
          <p className="metric-label">Оценка портфеля по валютам</p>
          <p className="metric-list">
            {summary.valuations.length === 0
              ? 'Нет данных'
              : summary.valuations.map(([currency, total]) => (
                  <span key={`valuation-${currency}`}>{formatCurrency(total, currency)}</span>
                ))}
          </p>
        </article>
        <article className="metric-card">
          <p className="metric-label">Общий PnL по валютам</p>
          <p className="metric-list">
            {summary.gains.length === 0
              ? 'Нет данных'
              : summary.gains.map(([currency, total]) => (
                  <span key={`gain-${currency}`} className={total >= 0 ? 'positive' : 'negative'}>
                    {formatCurrency(total, currency)}
                  </span>
                ))}
          </p>
        </article>
      </section>

      <section className="table-wrap portfolio-table-wrap">
        {isLoading ? (
          <div className="status neutral">Загрузка позиций...</div>
        ) : positions.length === 0 ? (
          <div className="status neutral">Портфель пуст. Нажми "Синхронизировать с IOL".</div>
        ) : (
          <table className="portfolio-table">
            <thead>
              <tr>
                <th className="ticker-col">Тикер</th>
                <th className="qty-col">Кол-во</th>
                <th>Цена</th>
                <th>Сред.</th>
                <th>Оценка</th>
                <th>PnL %</th>
                <th>PnL</th>
                <th>День %</th>
                <th className="available-col">Дост.</th>
                <th className="updated-col">Обновлено</th>
                <th className="deal-col">Действие</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((position) => (
                <tr key={`${position.symbol}-${position.market}-${position.plazo}-${position.currency}`}>
                  <td className="ticker-cell">
                    <span className="symbol">{position.symbol}</span>
                    <span className="meta">
                      {position.market} · {position.plazo} · {normalizeCurrencyCode(position.currency)}
                    </span>
                    {position.description ? (
                      <span className="meta ticker-description" title={position.description}>
                        {position.description}
                      </span>
                    ) : null}
                  </td>

                  <td className="qty-col">{formatNumber(position.quantity)}</td>
                  <td>{formatCurrency(position.last_price, position.currency)}</td>
                  <td>{formatCurrency(position.ppc, position.currency)}</td>
                  <td>{formatCurrency(position.valuation, position.currency)}</td>
                  <td className={position.gain_percent >= 0 ? 'positive' : 'negative'}>
                    {formatPercent(position.gain_percent)}
                  </td>
                  <td className={position.gain_money >= 0 ? 'positive' : 'negative'}>
                    {formatCurrency(position.gain_money, position.currency)}
                  </td>
                  <td className={position.daily_change >= 0 ? 'positive' : 'negative'}>
                    {formatSignedNumber(position.daily_change)}%
                  </td>
                  <td className="available-col">
                    {position.available_immediate === null
                      ? '-'
                      : formatCurrency(position.available_immediate, position.currency)}
                  </td>
                  <td className="updated-cell updated-col">{formatDate(position.updated_at)}</td>
                  <td className="deal-col">
                    <OrderActionButtons
                      onBuy={() => openOrderDialog(position, 'buy')}
                      onSell={() => openOrderDialog(position, 'sell')}
                      buyDisabled={isOrdering}
                      sellDisabled={isOrdering}
                    />
                  </td>
                </tr>
              ))}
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
          price={orderTarget.last_price}
          isFundsLoading={isFundsLoading}
          fundsError={fundsError}
          fundsCurrency={targetFunds?.currency ?? null}
          availableToOperate={targetFunds?.available_to_operate ?? null}
          totalInPesos={availableFunds?.total_in_pesos ?? 0}
          quantityInputId="portfolio-order-quantity"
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
          orderAmount={parsedOrderQuantity !== null ? orderTarget.last_price * parsedOrderQuantity : null}
          projectedFreeAfter={projectedFunds?.freeAfter ?? null}
          isSubmitting={isOrdering}
          onCancel={closeOrderDialog}
          onSubmit={() => void submitOrder()}
        />
      ) : null}
    </section>
  )
}
