import { useMemo, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { buildIolChartUrl } from '../lib/api'
import { readMarketScopeFromSearch } from '../lib/marketScope'
import { fetchLiveStockLastPrice } from '../lib/stockQuotes'
import { formatCurrency, formatNumber, formatPercent, statNumber } from '../lib/format'
import { ORDER_PLAZO_DEFAULT, type OrderSide } from '../lib/orderHelpers'
import { OrderActionButtons } from '../components/OrderActionButtons'
import { OrderDialogContainer } from '../components/OrderDialogContainer'
import { PageStatusMessages } from '../components/PageStatusMessages'
import { StocksPageHeader } from '../components/StocksPageHeader'
import { useAvailableFunds } from '../hooks/useAvailableFunds'
import { useOrderDialogFunds } from '../hooks/useOrderDialogFunds'
import { useOrderRiskDefaults } from '../hooks/useOrderRiskDefaults'
import {
  useQualifiedSignals,
  useSyncQualifiedSignalsMutation,
  formatSyncSignalsMessage,
} from '../hooks/useQualifiedSignals'
import { useSubmitOrderMutation, formatSubmitOrderSuccessMessage } from '../hooks/useSubmitOrderMutation'
import { useStockOrderForm } from '../hooks/useStockOrderForm'
import type { QualifiedStockSignal, QualifiedSignal } from '../types/stocks'

function trendStateArrow(state: QualifiedSignal): string {
  if (state === 'buy') return '↗'
  if (state === 'sell') return '↘'
  return '→'
}

const SIGNAL_TABLE_HEADERS = [
  'Тикер',
  'State',
  'Event',
  'Цена',
  'Дата события',
  'Return %',
  'Sharpe',
  'Max DD %',
  'Win Rate %',
  'SQN',
  'Действие',
] as const

/** Single source of truth for one signal: card (mobile) or table row (desktop). */
function SignalRow({
  item,
  layout,
  isOrdering,
  onOpenOrder,
}: {
  item: QualifiedStockSignal
  layout: 'card' | 'table'
  isOrdering: boolean
  onOpenOrder: (item: QualifiedStockSignal, side: OrderSide) => void
}) {
  const ret = statNumber(item.stats, 'Return [%]')
  const sharpe = statNumber(item.stats, 'Sharpe Ratio')
  const maxDd = statNumber(item.stats, 'Max. Drawdown [%]')
  const winRate = statNumber(item.stats, 'Win Rate [%]')
  const sqn = statNumber(item.stats, 'SQN')
  const state = item.signal_state ?? 'none'
  const event = item.signal_event ?? item.signal ?? 'none'
  const stateArrow = trendStateArrow(state)

  const tickerBlock = (
    <>
      <a
        className="symbol symbol-link"
        href={buildIolChartUrl(item.symbol, item.market, item.description)}
        target="_blank"
        rel="noreferrer"
      >
        {item.symbol}
      </a>
      <span className="meta">
        {item.market} · {item.timeframe} · {item.currency}
      </span>
      {item.description ? (
        <span className="meta ticker-description" title={item.description}>
          {item.description}
        </span>
      ) : null}
    </>
  )

  const badgesBlock = (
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
  )

  const actionsBlock = (
    <OrderActionButtons
      onBuy={() => onOpenOrder(item, 'buy')}
      onSell={() => onOpenOrder(item, 'sell')}
      buyDisabled={item.last_close === null || isOrdering}
      sellDisabled={item.last_close === null || isOrdering}
    />
  )

  if (layout === 'card') {
    return (
      <article
        className="rounded-xl border border-[rgba(140,169,184,0.2)] bg-[rgba(16,39,53,0.85)] p-4 flex flex-col gap-3"
        aria-label={`Signal ${item.symbol}`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <a
              className="symbol symbol-link block"
              href={buildIolChartUrl(item.symbol, item.market, item.description)}
              target="_blank"
              rel="noreferrer"
            >
              {item.symbol}
            </a>
            <span className="meta block">
              {item.market} · {item.timeframe} · {item.currency}
            </span>
            {item.description ? (
              <span className="meta ticker-description block truncate max-w-[240px]" title={item.description}>
                {item.description}
              </span>
            ) : null}
          </div>
          <div className="flex gap-2 shrink-0">{badgesBlock}</div>
        </div>
        <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
          {[
            { label: 'Цена', content: item.last_close === null ? '-' : formatCurrency(item.last_close, item.currency) },
            { label: 'Дата события', content: item.signal_date ?? '-' },
            {
              label: 'Return %',
              content: ret === null ? '-' : formatPercent(ret),
              valueClass: ret !== null && ret >= 0 ? 'positive' : 'negative',
            },
            { label: 'Sharpe', content: sharpe === null ? '-' : formatNumber(sharpe) },
            { label: 'Max DD %', content: maxDd === null ? '-' : formatNumber(maxDd) },
            { label: 'Win Rate %', content: winRate === null ? '-' : formatNumber(winRate) },
            { label: 'SQN', content: sqn === null ? '-' : formatNumber(sqn) },
          ].map(({ label, content, valueClass }) => (
            <div key={label}>
              <span className="text-[#9fc0d4]">{label}</span>
              <p className={valueClass}>{content}</p>
            </div>
          ))}
        </div>
        <div className="flex flex-wrap gap-2 pt-1 border-t border-[rgba(140,169,184,0.12)]">
          {actionsBlock}
        </div>
      </article>
    )
  }

  return (
    <tr>
      <td>{tickerBlock}</td>
      <td>
        <span
          className={`signal-badge ${state}`}
          title={state === 'buy' ? 'Тренд вверх' : state === 'sell' ? 'Тренд вниз' : 'Боковой тренд'}
          aria-label={state === 'buy' ? 'trend up' : state === 'sell' ? 'trend down' : 'trend sideways'}
        >
          {stateArrow}
        </span>
      </td>
      <td>
        <span className={`signal-badge ${event}`}>{event.toUpperCase()}</span>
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
      <td>{actionsBlock}</td>
    </tr>
  )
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

export function QualifiedSignalsPage() {
  const location = useLocation()
  const marketScope = readMarketScopeFromSearch(location.search)
  const [orderTarget, setOrderTarget] = useState<QualifiedStockSignal | null>(null)
  const [orderValidationError, setOrderValidationError] = useState<string | null>(null)
  const [orderPrice, setOrderPrice] = useState<number | null>(null)
  const [orderPriceSource, setOrderPriceSource] = useState<'live' | 'snapshot' | 'none'>('none')
  const [isOrderPriceLoading, setIsOrderPriceLoading] = useState(false)

  const signalsQuery = useQualifiedSignals(marketScope)
  const data = signalsQuery.data ?? null
  const items = data?.items ?? []
  const isLoading = signalsQuery.isPending
  const syncSignalsMutation = useSyncQualifiedSignalsMutation()
  const isSyncing = syncSignalsMutation.isPending
  const submitOrderMutation = useSubmitOrderMutation()
  const isOrdering = submitOrderMutation.isPending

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
  const livePriceRequestIdRef = useRef(0)
  const marketLabel = marketScope === 'eeuu' ? 'Estados Unidos' : 'Argentina'

  const pageSuccessMessage = useMemo(() => {
    if (submitOrderMutation.data) {
      return formatSubmitOrderSuccessMessage(
        submitOrderMutation.data,
        orderSide,
        'обновляются только кнопкой "Пересчитать и синхронизировать".',
      )
    }
    if (syncSignalsMutation.data) {
      return formatSyncSignalsMessage(syncSignalsMutation.data, marketLabel)
    }
    return null
  }, [submitOrderMutation.data, syncSignalsMutation.data, orderSide, marketLabel])

  const summary = useMemo(() => {
    const list = data?.items ?? []
    const stateCounts = { buy: 0, sell: 0, none: 0 }
    const eventCounts = { buy: 0, sell: 0, none: 0 }
    for (const item of list) {
      const state = item.signal_state === 'buy' || item.signal_state === 'sell' ? item.signal_state : 'none'
      const rawEvent = item.signal_event ?? item.signal ?? 'none'
      const event = rawEvent === 'buy' || rawEvent === 'sell' ? rawEvent : 'none'
      stateCounts[state] += 1
      eventCounts[event] += 1
    }
    return {
      stateBuy: stateCounts.buy,
      stateSell: stateCounts.sell,
      stateNone: stateCounts.none,
      eventBuy: eventCounts.buy,
      eventSell: eventCounts.sell,
      eventNone: eventCounts.none,
    }
  }, [data?.items])

  const { effectiveOrderPrice, targetFunds, projectedFunds } = useOrderDialogFunds(
    orderTarget,
    orderPrice,
    orderTarget?.last_close ?? null,
    parsedOrderQuantity,
    orderSide,
    availableFunds,
  )

  async function fetchLiveOrderPrice(
    item: QualifiedStockSignal,
    side: OrderSide,
    requestId: number,
  ): Promise<void> {
    setIsOrderPriceLoading(true)
    try {
      const value = await fetchLiveStockLastPrice(item.market, item.symbol)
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

  async function handleSyncSignals(): Promise<void> {
    syncSignalsMutation.reset()
    try {
      await syncSignalsMutation.mutateAsync({ scope: marketScope })
    } catch {
      // Error and success are shown from mutation state
    }
  }

  function openOrderDialog(item: QualifiedStockSignal, side: OrderSide): void {
    submitOrderMutation.reset()
    setOrderValidationError(null)
    livePriceRequestIdRef.current += 1
    const requestId = livePriceRequestIdRef.current
    setOrderTarget(item)
    setOrderPrice(item.last_close)
    setOrderPriceSource(item.last_close === null ? 'none' : 'snapshot')
    initOrderForm(side, item.last_close)
    void fetchAvailableFunds()
    void fetchLiveOrderPrice(item, side, requestId)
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
    if (!orderTarget) {
      return
    }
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
      timeframe: orderTarget.timeframe,
      stop_loss_enabled: stopLossEnabled,
      take_profit_enabled: takeProfitEnabled,
      stop_loss_price: stopLossEnabled ? stopLossPrice : null,
      take_profit_price: takeProfitEnabled ? takeProfitPrice : null,
    }

    try {
      await submitOrderMutation.mutateAsync({ orderSide, basePayload })
      setOrderTarget(null)
    } catch {
      // Error shown from submitOrderMutation.error
    }
  }

  return (
    <section className="page-section">
      <StocksPageHeader
        title="Квалифицированные акции"
        subtitle={`Сигналы из snapshot-таблицы backend (${marketLabel}).`}
        onRefresh={() => void signalsQuery.refetch()}
        syncLabel="Пересчитать и синхронизировать"
        onSync={() => void handleSyncSignals()}
        isSyncing={isSyncing}
      />

      <PageStatusMessages
        error={signalsQuery.error?.message ?? syncSignalsMutation.error?.message ?? null}
        success={pageSuccessMessage}
      />

      <section className="grid grid-cols-1 gap-3 mb-4 sm:grid-cols-2 lg:grid-cols-4">
        {[
          { label: 'Квалифицировано', value: data?.count ?? 0 },
          {
            label: 'State: Buy / Sell / None',
            value: (
              <>
                <span className="positive">{summary.stateBuy}</span> /{' '}
                <span className="negative">{summary.stateSell}</span> / {summary.stateNone}
              </>
            ),
          },
          {
            label: 'Event: Buy / Sell / None',
            value: (
              <>
                <span className="positive">{summary.eventBuy}</span> /{' '}
                <span className="negative">{summary.eventSell}</span> / {summary.eventNone}
              </>
            ),
          },
          { label: 'Обработано', value: data?.processed ?? 0 },
          { label: 'Пропущено (нет данных)', value: data?.skipped_empty ?? 0 },
        ].map(({ label, value }) => (
          <article key={label} className="metric-card">
            <p className="metric-label">{label}</p>
            <p className="metric-value">{value}</p>
          </article>
        ))}
      </section>

      <section className="table-wrap overflow-x-auto min-w-0">
        {isLoading ? (
          <div className="status neutral">Загрузка сигналов...</div>
        ) : items.length === 0 ? (
          <div className="status neutral">Нет квалифицированных акций.</div>
        ) : (
          <>
            <div className="flex flex-col gap-3 lg:hidden">
              {items.map((item) => (
                <SignalRow
                  key={`card-${item.symbol}-${item.market}-${item.timeframe}-${item.currency}`}
                  item={item}
                  layout="card"
                  isOrdering={isOrdering}
                  onOpenOrder={openOrderDialog}
                />
              ))}
            </div>
            <table className="hidden w-full min-w-[900px] lg:table">
              <thead>
                <tr>
                  {SIGNAL_TABLE_HEADERS.map((label) => (
                    <th key={label}>{label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <SignalRow
                    key={`row-${item.symbol}-${item.market}-${item.timeframe}-${item.currency}`}
                    item={item}
                    layout="table"
                    isOrdering={isOrdering}
                    onOpenOrder={openOrderDialog}
                  />
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>

      <OrderDialogContainer
        orderTarget={orderTarget}
        quantityInputId="order-quantity"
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
