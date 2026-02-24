import { useMemo, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { buildIolChartUrl } from '../lib/api'
import { readMarketScopeFromSearch } from '../lib/marketScope'
import { fetchLiveStockLastPrice } from '../lib/stockQuotes'
import { ORDER_PLAZO_DEFAULT, type OrderSide } from '../lib/orderHelpers'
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
import { OrderDialogContainer } from '../components/OrderDialogContainer'
import { PageStatusMessages } from '../components/PageStatusMessages'
import { PositionLimitsDialog } from '../components/PositionLimitsDialog'
import { StocksPageHeader } from '../components/StocksPageHeader'
import { useAvailableFunds } from '../hooks/useAvailableFunds'
import { useOrderDialogFunds } from '../hooks/useOrderDialogFunds'
import { useOrderRiskDefaults } from '../hooks/useOrderRiskDefaults'
import {
  usePortfolioPositions,
  useSyncPortfolioMutation,
  formatSyncPortfolioMessage,
  formatLimitsSuccessMessage,
  useUpdatePositionLimitsMutation,
} from '../hooks/usePortfolioPositions'
import { useSubmitOrderMutation, formatSubmitOrderSuccessMessage } from '../hooks/useSubmitOrderMutation'
import { useStockOrderForm } from '../hooks/useStockOrderForm'
import type { PortfolioPosition } from '../types/stocks'

/** Single source of truth for one position: card (mobile) or table row (desktop). */
function PositionRow({
  position,
  layout,
  isOrdering,
  isLimitsSubmitting,
  onOpenOrder,
  onOpenLimits,
}: {
  position: PortfolioPosition
  layout: 'card' | 'table'
  isOrdering: boolean
  isLimitsSubmitting: boolean
  onOpenOrder: (p: PortfolioPosition, side: OrderSide) => void
  onOpenLimits: (p: PortfolioPosition) => void
}) {
  const hasStopLoss =
    position.stop_loss_limit !== null && position.stop_loss_limit !== undefined
  const hasTakeProfit =
    position.take_profit_limit !== null && position.take_profit_limit !== undefined

  const tickerBlock = (
    <>
      <a
        className="symbol symbol-link"
        href={buildIolChartUrl(position.symbol, position.market, position.description)}
        target="_blank"
        rel="noreferrer"
      >
        {position.symbol}
      </a>
      <span className="meta">
        {position.market} · {position.plazo} · {normalizeCurrencyCode(position.currency)}
      </span>
      {position.description ? (
        <span className="meta ticker-description" title={position.description}>
          {position.description}
        </span>
      ) : null}
    </>
  )

  const limitsBlock = (
    <>
      {!hasStopLoss && !hasTakeProfit ? (
        '-'
      ) : (
        <button
          type="button"
          className="limits-trigger"
          onClick={() => onOpenLimits(position)}
          disabled={isOrdering || isLimitsSubmitting}
        >
          {hasStopLoss ? (
            <span className="meta">{formatNumber(position.stop_loss_limit!)} /</span>
          ) : null}
          {hasTakeProfit ? (
            <span className="meta">{formatNumber(position.take_profit_limit!)}</span>
          ) : null}
        </button>
      )}
    </>
  )

  const actionsBlock = (
    <OrderActionButtons
      onBuy={() => onOpenOrder(position, 'buy')}
      onSell={() => onOpenOrder(position, 'sell')}
      buyDisabled={isOrdering}
      sellDisabled={isOrdering}
    />
  )

  if (layout === 'card') {
    return (
      <article
        className="rounded-xl border border-[rgba(140,169,184,0.2)] bg-[rgba(16,39,53,0.85)] p-4 flex flex-col gap-3"
        aria-label={`Position ${position.symbol}`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <a
              className="symbol symbol-link block"
              href={buildIolChartUrl(position.symbol, position.market, position.description)}
              target="_blank"
              rel="noreferrer"
            >
              {position.symbol}
            </a>
            <span className="meta block">
              {position.market} · {position.plazo} · {normalizeCurrencyCode(position.currency)}
            </span>
            {position.description ? (
              <span className="meta ticker-description block truncate max-w-[240px]" title={position.description}>
                {position.description}
              </span>
            ) : null}
          </div>
          <span className="text-xs text-[#9fc0d4] shrink-0">{formatDate(position.updated_at)}</span>
        </div>
        <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
          <div>
            <span className="text-[#9fc0d4]">Кол-во</span>
            <p className="font-semibold">{formatNumber(position.quantity)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Цена</span>
            <p>{formatCurrency(position.last_price, position.currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Сред.</span>
            <p>{formatCurrency(position.ppc, position.currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Оценка</span>
            <p>{formatCurrency(position.valuation, position.currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">PnL %</span>
            <p className={position.gain_percent >= 0 ? 'positive' : 'negative'}>{formatPercent(position.gain_percent)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">PnL</span>
            <p className={position.gain_money >= 0 ? 'positive' : 'negative'}>{formatCurrency(position.gain_money, position.currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">День %</span>
            <p className={position.daily_change >= 0 ? 'positive' : 'negative'}>{formatSignedNumber(position.daily_change)}%</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">SL / TP</span>
            <p className="min-h-[1.25rem] text-left">{limitsBlock}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2 pt-1 border-t border-[rgba(140,169,184,0.12)]">
          {actionsBlock}
        </div>
      </article>
    )
  }

  return (
    <tr>
      <td className="ticker-cell">{tickerBlock}</td>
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
      <td className="limits-col">{limitsBlock}</td>
      <td className="updated-cell updated-col">{formatDate(position.updated_at)}</td>
      <td className="deal-col">{actionsBlock}</td>
    </tr>
  )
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

function formatLimitInput(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value) || value <= 0) {
    return ''
  }
  return value.toFixed(2)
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

export function PortfolioPage() {
  const location = useLocation()
  const marketScope = readMarketScopeFromSearch(location.search)
  const [orderTarget, setOrderTarget] = useState<PortfolioPosition | null>(null)
  const [orderValidationError, setOrderValidationError] = useState<string | null>(null)
  const [orderPrice, setOrderPrice] = useState<number | null>(null)
  const [orderPriceSource, setOrderPriceSource] = useState<'live' | 'snapshot' | 'none'>('none')
  const [isOrderPriceLoading, setIsOrderPriceLoading] = useState(false)
  const [limitsTarget, setLimitsTarget] = useState<PortfolioPosition | null>(null)
  const [limitsValidationError, setLimitsValidationError] = useState<string | null>(null)
  const [limitsStopLossEnabled, setLimitsStopLossEnabled] = useState(false)
  const [limitsTakeProfitEnabled, setLimitsTakeProfitEnabled] = useState(false)
  const [limitsStopLossPriceInput, setLimitsStopLossPriceInput] = useState('')
  const [limitsTakeProfitPriceInput, setLimitsTakeProfitPriceInput] = useState('')

  const positionsQuery = usePortfolioPositions(marketScope)
  const positions = useMemo(
    () => positionsQuery.data?.positions ?? [],
    [positionsQuery.data],
  )
  const isLoading = positionsQuery.isPending
  const syncPortfolioMutation = useSyncPortfolioMutation()
  const isSyncing = syncPortfolioMutation.isPending
  const submitOrderMutation = useSubmitOrderMutation()
  const isOrdering = submitOrderMutation.isPending
  const limitsMutation = useUpdatePositionLimitsMutation()
  const isLimitsSubmitting = limitsMutation.isPending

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
        'обновляются только на странице сигналов по кнопке пересчёта.',
      )
    }
    if (limitsMutation.data) {
      return formatLimitsSuccessMessage(limitsMutation.data)
    }
    if (syncPortfolioMutation.data) {
      return formatSyncPortfolioMessage(syncPortfolioMutation.data, marketLabel)
    }
    return null
  }, [
    submitOrderMutation.data,
    limitsMutation.data,
    syncPortfolioMutation.data,
    orderSide,
    marketLabel,
  ])

  const summary = useMemo(() => {
    const valuations = new Map<string, number>()
    const gains = new Map<string, number>()

    let profitableCount = 0
    let losingCount = 0
    let maxUpdatedAt = ''

    for (const position of positions) {
      const currency = position.currency.toUpperCase() || 'N/A'
      valuations.set(currency, (valuations.get(currency) ?? 0) + position.valuation)
      gains.set(currency, (gains.get(currency) ?? 0) + position.gain_money)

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
      profitableCount,
      losingCount,
      maxUpdatedAt,
    }
  }, [positions])

  const { effectiveOrderPrice, targetFunds, projectedFunds } = useOrderDialogFunds(
    orderTarget,
    orderPrice,
    orderTarget?.last_price ?? null,
    parsedOrderQuantity,
    orderSide,
    availableFunds,
  )

  async function handleSyncPortfolio(): Promise<void> {
    syncPortfolioMutation.reset()
    try {
      await syncPortfolioMutation.mutateAsync()
    } catch {
      // Error and success are shown from mutation state
    }
  }

  async function fetchLiveOrderPrice(
    position: PortfolioPosition,
    side: OrderSide,
    requestId: number,
  ): Promise<void> {
    setIsOrderPriceLoading(true)
    try {
      const value = await fetchLiveStockLastPrice(position.market, position.symbol)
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

  function openOrderDialog(position: PortfolioPosition, side: OrderSide): void {
    submitOrderMutation.reset()
    setOrderValidationError(null)
    livePriceRequestIdRef.current += 1
    const requestId = livePriceRequestIdRef.current
    setOrderTarget(position)
    const snapshotPrice = Number.isFinite(position.last_price) && position.last_price > 0
      ? position.last_price
      : null
    setOrderPrice(snapshotPrice)
    setOrderPriceSource(snapshotPrice === null ? 'none' : 'snapshot')
    initOrderForm(side, position.last_price)
    void fetchAvailableFunds()
    void fetchLiveOrderPrice(position, side, requestId)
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

  function openLimitsDialog(position: PortfolioPosition): void {
    limitsMutation.reset()
    setLimitsValidationError(null)
    const stopLoss = position.stop_loss_limit ?? null
    const takeProfit = position.take_profit_limit ?? null
    setLimitsTarget(position)
    setLimitsStopLossEnabled(stopLoss !== null && Number.isFinite(stopLoss) && stopLoss > 0)
    setLimitsTakeProfitEnabled(takeProfit !== null && Number.isFinite(takeProfit) && takeProfit > 0)
    setLimitsStopLossPriceInput(formatLimitInput(stopLoss))
    setLimitsTakeProfitPriceInput(formatLimitInput(takeProfit))
  }

  function closeLimitsDialog(): void {
    if (isLimitsSubmitting) {
      return
    }
    setLimitsTarget(null)
  }

  async function submitLimitsUpdate(removeAll = false): Promise<void> {
    if (!limitsTarget) {
      return
    }
    const stopLossEnabled = removeAll ? false : limitsStopLossEnabled
    const takeProfitEnabled = removeAll ? false : limitsTakeProfitEnabled
    const stopLossPrice = stopLossEnabled ? parsePositiveDecimalInput(limitsStopLossPriceInput) : null
    const takeProfitPrice = takeProfitEnabled ? parsePositiveDecimalInput(limitsTakeProfitPriceInput) : null

    if (stopLossEnabled && stopLossPrice === null) {
      setLimitsValidationError('Укажи корректную цену Stop-loss.')
      return
    }
    if (takeProfitEnabled && takeProfitPrice === null) {
      setLimitsValidationError('Укажи корректную цену Take-profit.')
      return
    }

    setLimitsValidationError(null)
    try {
      await limitsMutation.mutateAsync({
        symbol: limitsTarget.symbol,
        market: limitsTarget.market,
        plazo: limitsTarget.plazo,
        currency: limitsTarget.currency,
        stop_loss_enabled: stopLossEnabled,
        take_profit_enabled: takeProfitEnabled,
        stop_loss_price: stopLossEnabled ? stopLossPrice : null,
        take_profit_price: takeProfitEnabled ? takeProfitPrice : null,
      })
      setLimitsTarget(null)
    } catch {
      // Error shown from limitsMutation.error
    }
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
      <StocksPageHeader
        title="Портфель акций"
        subtitle={
          <>
            Текущие позиции из snapshot-таблицы backend ({marketLabel}).
            {summary.maxUpdatedAt ? ` Обновлено: ${formatDateTime(summary.maxUpdatedAt)}` : ''}
          </>
        }
        onRefresh={() => void positionsQuery.refetch()}
        syncLabel="Синхронизировать с IOL"
        onSync={() => void handleSyncPortfolio()}
        isSyncing={isSyncing}
      />

      <PageStatusMessages
        error={positionsQuery.error?.message ?? syncPortfolioMutation.error?.message ?? null}
        success={pageSuccessMessage}
      />

      <section className="grid grid-cols-1 gap-3 mb-4 sm:grid-cols-2 lg:grid-cols-4">
        {[
          { label: 'Всего позиций', value: positions.length },
          {
            label: 'Прибыльные / убыточные',
            value: `${summary.profitableCount} / ${summary.losingCount}`,
          },
          {
            label: 'Оценка портфеля по валютам',
            value:
              summary.valuations.length === 0
                ? 'Нет данных'
                : summary.valuations.map(([currency, total]) => (
                    <span key={`valuation-${currency}`}>{formatCurrency(total, currency)}</span>
                  )),
            valueClass: 'metric-list',
          },
          {
            label: 'Общий PnL по валютам',
            value:
              summary.gains.length === 0
                ? 'Нет данных'
                : summary.gains.map(([currency, total]) => (
                    <span key={`gain-${currency}`} className={total >= 0 ? 'positive' : 'negative'}>
                      {formatCurrency(total, currency)}
                    </span>
                  )),
            valueClass: 'metric-list',
          },
        ].map(({ label, value, valueClass = 'metric-value' }) => (
          <article key={label} className="metric-card">
            <p className="metric-label">{label}</p>
            <p className={valueClass}>{value}</p>
          </article>
        ))}
      </section>

      <section className="table-wrap portfolio-table-wrap overflow-x-auto min-w-0">
        {isLoading ? (
          <div className="status neutral">Загрузка позиций...</div>
        ) : positions.length === 0 ? (
          <div className="status neutral">Портфель пуст. Нажми "Синхронизировать с IOL".</div>
        ) : (
          <>
            <div className="flex flex-col gap-3 lg:hidden">
              {positions.map((position) => (
                <PositionRow
                  key={`card-${position.symbol}-${position.market}-${position.plazo}-${position.currency}`}
                  position={position}
                  layout="card"
                  isOrdering={isOrdering}
                  isLimitsSubmitting={isLimitsSubmitting}
                  onOpenOrder={openOrderDialog}
                  onOpenLimits={openLimitsDialog}
                />
              ))}
            </div>
            <table className="portfolio-table hidden w-full min-w-[980px] lg:table">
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
                  <th className="limits-col">SL / TP</th>
                  <th className="updated-col">Обновлено</th>
                  <th className="deal-col">Действие</th>
                </tr>
              </thead>
              <tbody>
                {positions.map((position) => (
                  <PositionRow
                    key={`row-${position.symbol}-${position.market}-${position.plazo}-${position.currency}`}
                    position={position}
                    layout="table"
                    isOrdering={isOrdering}
                    isLimitsSubmitting={isLimitsSubmitting}
                    onOpenOrder={openOrderDialog}
                    onOpenLimits={openLimitsDialog}
                  />
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>

      <OrderDialogContainer
        orderTarget={orderTarget}
        quantityInputId="portfolio-order-quantity"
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

      {limitsTarget ? (
        <PositionLimitsDialog
          symbol={limitsTarget.symbol}
          market={limitsTarget.market}
          currency={limitsTarget.currency}
          stopLossEnabled={limitsStopLossEnabled}
          takeProfitEnabled={limitsTakeProfitEnabled}
          stopLossPriceInput={limitsStopLossPriceInput}
          takeProfitPriceInput={limitsTakeProfitPriceInput}
          currentStopLoss={limitsTarget.stop_loss_limit ?? null}
          currentTakeProfit={limitsTarget.take_profit_limit ?? null}
          isSubmitting={isLimitsSubmitting}
          errorMessage={limitsValidationError ?? limitsMutation.error?.message ?? null}
          onStopLossEnabledChange={setLimitsStopLossEnabled}
          onTakeProfitEnabledChange={setLimitsTakeProfitEnabled}
          onStopLossPriceInputChange={setLimitsStopLossPriceInput}
          onTakeProfitPriceInputChange={setLimitsTakeProfitPriceInput}
          onCancel={closeLimitsDialog}
          onSave={() => void submitLimitsUpdate(false)}
          onRemoveAll={() => void submitLimitsUpdate(true)}
        />
      ) : null}
    </section>
  )
}
