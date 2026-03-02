import { useMemo, useRef, useState } from 'react'
import { buildIolChartUrl } from '../lib/api'
import { formatCurrency, formatSignedNumber, normalizeCurrencyCode, trendStateArrow } from '../lib/format'
import { ORDER_PLAZO_DEFAULT, type OrderSide } from '../lib/orderHelpers'
import { fetchLiveStockLastPrice } from '../lib/stockQuotes'
import { OrderActionButtons } from '../components/OrderActionButtons'
import { OrderDialogContainer } from '../components/OrderDialogContainer'
import { PageStatusMessages } from '../components/PageStatusMessages'
import { useAvailableFunds } from '../hooks/useAvailableFunds'
import { useOrderDialogFunds } from '../hooks/useOrderDialogFunds'
import { useOrderRiskDefaults } from '../hooks/useOrderRiskDefaults'
import { useSubmitOrderMutation, formatSubmitOrderSuccessMessage } from '../hooks/useSubmitOrderMutation'
import { useStockOrderForm } from '../hooks/useStockOrderForm'
import { useQualifiedSignals } from '../hooks/useQualifiedSignals'
import { useUserStocks } from '../hooks/useUserStocks'
import type { QualifiedSignal, UserStockTitulo } from '../types/stocks'

function resolveCurrency(moneda: string | undefined): string {
  const m = (moneda ?? '').trim()
  if (m === '1' || m === '') return 'ARS'
  return m
}

function resolveMarket(mercado: string | undefined): string {
  const m = (mercado ?? '').trim()
  if (m === '1') return 'bCBA'
  if (m === '2') return 'bCS'
  return m || 'bCBA'
}

type UserStockOrderTarget = {
  symbol: string
  market: string
  currency: string
  last_price: number
}

function toOrderTarget(item: UserStockTitulo): UserStockOrderTarget {
  return {
    symbol: item.simbolo,
    market: resolveMarket(item.mercado),
    currency: resolveCurrency(item.moneda),
    last_price: item.ultimoPrecio,
  }
}

const ABORT_ORDER_MESSAGE =
  'Превышено время ожидания ответа по ордеру. Проверь статус в журнале/портфеле и попробуй позже.'

function formatOrderMutationError(err: Error | null): string | null {
  if (!err) return null
  if (err instanceof DOMException && err.name === 'AbortError') {
    return ABORT_ORDER_MESSAGE
  }
  return err instanceof Error ? err.message : 'Ошибка отправки ордера'
}

type SignalInfo = { state: QualifiedSignal; event: QualifiedSignal }

function UserStockRow({
  item,
  layout,
  isOrdering,
  onOpenOrder,
  signal,
}: {
  item: UserStockTitulo
  layout: 'card' | 'table'
  isOrdering: boolean
  onOpenOrder: (item: UserStockTitulo, side: OrderSide) => void
  signal: SignalInfo | null
}) {
  const currency = resolveCurrency(item.moneda)
  const market = resolveMarket(item.mercado)
  const chartUrl = buildIolChartUrl(item.simbolo, market, item.descripcionTitulo || undefined)

  const tickerBlock = (
    <>
      <a className="symbol symbol-link" href={chartUrl} target="_blank" rel="noreferrer">
        {item.simbolo}
      </a>
      <span className="meta">
        {market} · {item.plazo ?? 't0'} · {normalizeCurrencyCode(currency)}
      </span>
      {item.descripcionTitulo ? (
        <span className="meta ticker-description" title={item.descripcionTitulo}>
          {item.descripcionTitulo}
        </span>
      ) : null}
    </>
  )

  const pointsChange = item.ultimoPrecio - item.apertura
  const percentChange =
    item.apertura !== 0
      ? ((item.ultimoPrecio - item.apertura) / item.apertura) * 100
      : (item.variacion ?? 0)
  const variationBlock = (
    <span className={pointsChange >= 0 ? 'positive' : 'negative'}>
      {formatCurrency(pointsChange, currency)} ({formatSignedNumber(percentChange)}%)
    </span>
  )

  const state = signal?.state ?? 'none'
  const event = signal?.event ?? 'none'
  const stateArrow = trendStateArrow(state)
  const signalBadgesBlock = signal ? (
    <>
      <span
        className={`signal-badge ${state}`}
        title={state === 'buy' ? 'Тренд вверх' : state === 'sell' ? 'Тренд вниз' : 'Боковой тренд'}
        aria-label={state === 'buy' ? 'trend up' : state === 'sell' ? 'trend down' : 'trend sideways'}
      >
        {stateArrow}
      </span>
      <span className={`signal-badge ${event}`}>{event.toUpperCase()}</span>
    </>
  ) : null

  const actionsBlock = (
    <OrderActionButtons
      onBuy={() => onOpenOrder(item, 'buy')}
      onSell={() => onOpenOrder(item, 'sell')}
      buyDisabled={isOrdering}
      sellDisabled={isOrdering}
    />
  )

  if (layout === 'card') {
    return (
      <article
        className="rounded-xl border border-[rgba(140,169,184,0.2)] bg-[rgba(16,39,53,0.85)] p-4 flex flex-col gap-3"
        aria-label={`Stock ${item.simbolo}`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <a className="symbol symbol-link block" href={chartUrl} target="_blank" rel="noreferrer">
              {item.simbolo}
            </a>
            <span className="meta block">
              {market} · {item.plazo ?? 't0'} · {normalizeCurrencyCode(currency)}
            </span>
            {item.descripcionTitulo ? (
              <span className="meta ticker-description block truncate max-w-[240px]" title={item.descripcionTitulo}>
                {item.descripcionTitulo}
              </span>
            ) : null}
          </div>
          {signalBadgesBlock ? <div className="flex gap-2 shrink-0">{signalBadgesBlock}</div> : null}
        </div>
        <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
          <div>
            <span className="text-[#9fc0d4]">Цена</span>
            <p className="font-semibold">{formatCurrency(item.ultimoPrecio, currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Variación diaria</span>
            <p>{variationBlock}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Открытие</span>
            <p>{formatCurrency(item.apertura, currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Макс / Мин</span>
            <p className="whitespace-pre-line">{formatCurrency(item.maximo, currency)}\n{formatCurrency(item.minimo, currency)}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2 pt-1 border-t border-[rgba(140,169,184,0.12)]">
          {actionsBlock}
        </div>
      </article>
    )
  }

  const maxMinBlock = (
    <>
      {formatCurrency(item.maximo, currency)}
      <br />
      {formatCurrency(item.minimo, currency)}
    </>
  )

  return (
    <tr>
      <td className="ticker-cell">{tickerBlock}</td>
      <td>{signalBadgesBlock ?? '-'}</td>
      <td>{formatCurrency(item.ultimoPrecio, currency)}</td>
      <td>{variationBlock}</td>
      <td>{formatCurrency(item.apertura, currency)}</td>
      <td>{maxMinBlock}</td>
      <td className="deal-col">{actionsBlock}</td>
    </tr>
  )
}

export function UserStocksPage() {
  const query = useUserStocks()
  const signalsQuery = useQualifiedSignals('argentina')
  const titulos = useMemo(() => query.data?.titulos ?? [], [query.data])
  const signalsBySymbol = useMemo(() => {
    const items = signalsQuery.data?.items ?? []
    const map: Record<string, SignalInfo> = {}
    for (const s of items) {
      const key = (s.symbol ?? '').trim().toUpperCase()
      if (key) {
        map[key] = {
          state: s.signal_state ?? 'none',
          event: s.signal_event ?? s.signal ?? 'none',
        }
      }
    }
    return map
  }, [signalsQuery.data?.items])
  const isLoading = query.isPending

  const [orderTarget, setOrderTarget] = useState<UserStockOrderTarget | null>(null)
  const [orderValidationError, setOrderValidationError] = useState<string | null>(null)
  const [orderPrice, setOrderPrice] = useState<number | null>(null)
  const [orderPriceSource, setOrderPriceSource] = useState<'live' | 'snapshot' | 'none'>('none')
  const [isOrderPriceLoading, setIsOrderPriceLoading] = useState(false)
  const livePriceRequestIdRef = useRef(0)

  const { availableFunds, isFundsLoading, fundsError, fetchAvailableFunds } = useAvailableFunds()
  const { riskDefaults } = useOrderRiskDefaults()
  const {
    orderSide,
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
  } = useStockOrderForm(riskDefaults)

  const submitOrderMutation = useSubmitOrderMutation()
  const isOrdering = submitOrderMutation.isPending

  const { effectiveOrderPrice, targetFunds, projectedFunds } = useOrderDialogFunds(
    orderTarget,
    orderPrice,
    orderTarget?.last_price ?? null,
    parsedOrderQuantity,
    orderSide,
    availableFunds,
  )

  const pageSuccessMessage = useMemo(() => {
    if (submitOrderMutation.data) {
      return formatSubmitOrderSuccessMessage(
        submitOrderMutation.data,
        orderSide,
        'обновляются только на странице сигналов по кнопке пересчёта.',
      )
    }
    return null
  }, [submitOrderMutation.data, orderSide])

  async function fetchLiveOrderPrice(
    target: UserStockOrderTarget,
    side: OrderSide,
    requestId: number,
  ): Promise<void> {
    setIsOrderPriceLoading(true)
    try {
      const value = await fetchLiveStockLastPrice(target.market, target.symbol)
      if (value === null) {
        return
      }
      if (requestId !== livePriceRequestIdRef.current) {
        return
      }
      setOrderPrice(value)
      setOrderPriceSource('live')
      applyRiskDefaults(side, value)
    } catch {
      // Keep snapshot price if live quote request fails.
    } finally {
      if (requestId === livePriceRequestIdRef.current) {
        setIsOrderPriceLoading(false)
      }
    }
  }

  function openOrderDialog(item: UserStockTitulo, side: OrderSide): void {
    submitOrderMutation.reset()
    setOrderValidationError(null)
    livePriceRequestIdRef.current += 1
    const requestId = livePriceRequestIdRef.current
    const target = toOrderTarget(item)
    setOrderTarget(target)
    const snapshotPrice = Number.isFinite(item.ultimoPrecio) && item.ultimoPrecio > 0
      ? item.ultimoPrecio
      : null
    setOrderPrice(snapshotPrice)
    setOrderPriceSource(snapshotPrice === null ? 'none' : 'snapshot')
    initOrderForm(side, item.ultimoPrecio)
    void fetchAvailableFunds()
    void fetchLiveOrderPrice(target, side, requestId)
  }

  function closeOrderDialog(): void {
    if (isOrdering) {
      return
    }
    livePriceRequestIdRef.current += 1
    setOrderTarget(null)
    setOrderPrice(null)
    setOrderPriceSource('none')
    setIsOrderPriceLoading(false)
  }

  async function submitOrder(): Promise<void> {
    if (!orderTarget) return
    if (effectiveOrderPrice === null) {
      setOrderValidationError('Невозможно отправить ордер: отсутствует актуальная цена.')
      return
    }
    const validation = validateSubmit()
    if ('error' in validation) {
      setOrderValidationError(validation.error)
      return
    }
    setOrderValidationError(null)
    const { quantity, stopLossPrice, takeProfitPrice } = validation

    const basePayload = {
      simbolo: orderTarget.symbol,
      mercado: orderTarget.market,
      plazo: ORDER_PLAZO_DEFAULT,
      currency: orderTarget.currency,
      cantidad: quantity,
      precio: effectiveOrderPrice,
      tipoOrden: 'precioLimite',
      monto: 0,
      idFuente: 0,
      timeframe: null,
      stop_loss_enabled: stopLossEnabled,
      take_profit_enabled: takeProfitEnabled,
      stop_loss_price: stopLossEnabled ? stopLossPrice : null,
      take_profit_price: takeProfitEnabled ? takeProfitPrice : null,
    }

    try {
      await submitOrderMutation.mutateAsync({ orderSide, basePayload })
      livePriceRequestIdRef.current += 1
      setOrderTarget(null)
      setOrderPrice(null)
      setOrderPriceSource('none')
      setIsOrderPriceLoading(false)
    } catch {
      // Error shown from submitOrderMutation.error
    }
  }

  return (
    <section className="page-section p-3 min-w-0 sm:p-4 md:p-5">
      <section className="dashboard-header flex flex-col gap-4 mb-4 md:flex-row md:justify-between md:items-start">
        <div className="min-w-0">
          <p className="eyebrow">IOL Trading</p>
          <h1 className="text-xl font-bold md:text-2xl">Мои тикеры</h1>
          <p className="subtitle">
            Watchlist Argentina Acciones. Данные из IOL API, описания из БД.
          </p>
        </div>
        <div className="header-actions flex flex-col gap-2 w-full md:flex-row md:w-auto md:gap-3">
          <button
            type="button"
            className="btn secondary min-h-[44px] md:min-h-0"
            onClick={() => void query.refetch()}
          >
            Обновить
          </button>
        </div>
      </section>

      <PageStatusMessages
        error={query.error?.message ?? submitOrderMutation.error?.message ?? null}
        success={pageSuccessMessage}
      />

      <section className="grid grid-cols-1 gap-3 mb-4 sm:grid-cols-2 lg:grid-cols-3">
        <article className="metric-card">
          <p className="metric-label">Тикеров</p>
          <p className="metric-value">{titulos.length}</p>
        </article>
      </section>

      <section className="table-wrap portfolio-table-wrap overflow-x-auto min-w-0">
        {isLoading ? (
          <div className="status neutral">Загрузка...</div>
        ) : titulos.length === 0 ? (
          <div className="status neutral">Нет данных.</div>
        ) : (
          <>
            <div className="flex flex-col gap-3 lg:hidden">
              {titulos.map((item) => (
                <UserStockRow
                  key={item.simbolo}
                  item={item}
                  layout="card"
                  isOrdering={isOrdering}
                  onOpenOrder={openOrderDialog}
                  signal={signalsBySymbol[(item.simbolo ?? '').trim().toUpperCase()] ?? null}
                />
              ))}
            </div>
            <table className="portfolio-table hidden w-full min-w-[640px] lg:table">
              <thead>
                <tr>
                  <th className="ticker-col">Тикер</th>
                  <th>State / Event</th>
                  <th>Цена</th>
                  <th>Variación diaria</th>
                  <th>Открытие</th>
                  <th>Макс / Мин</th>
                  <th className="deal-col">Действие</th>
                </tr>
              </thead>
              <tbody>
                {titulos.map((item) => (
                  <UserStockRow
                    key={item.simbolo}
                    item={item}
                    layout="table"
                    isOrdering={isOrdering}
                    onOpenOrder={openOrderDialog}
                    signal={signalsBySymbol[(item.simbolo ?? '').trim().toUpperCase()] ?? null}
                  />
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>

      <OrderDialogContainer
        orderTarget={orderTarget}
        quantityInputId="user-stocks-order-quantity"
        side={orderSide}
        price={effectiveOrderPrice}
        isPriceLoading={isOrderPriceLoading}
        priceSource={orderPriceSource}
        isFundsLoading={isFundsLoading}
        fundsError={fundsError}
        fundsCurrency={targetFunds?.currency ?? null}
        availableToOperate={targetFunds?.available_to_operate ?? null}
        totalInPesos={availableFunds?.total_in_pesos ?? 0}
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
          effectiveOrderPrice !== null && parsedOrderQuantity !== null
            ? effectiveOrderPrice * parsedOrderQuantity
            : null
        }
        projectedFreeAfter={projectedFunds?.freeAfter ?? null}
        isSubmitting={isOrdering}
        errorMessage={orderValidationError ?? formatOrderMutationError(submitOrderMutation.error)}
        onCancel={closeOrderDialog}
        onSubmit={() => void submitOrder()}
      />
    </section>
  )
}
