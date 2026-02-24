import { useRef } from 'react'
import { formatCurrency, formatNumber, normalizeCurrencyCode } from '../lib/format'
import type { OrderRiskDefaultsResponse } from '../types/stocks'

type OrderSide = 'buy' | 'sell'

function sanitizeDecimalInput(value: string): string {
  const normalized = value.replace(',', '.').replace(/[^0-9.]/g, '')
  const [integerPart, ...rest] = normalized.split('.')
  if (rest.length === 0) {
    return integerPart
  }
  return `${integerPart}.${rest.join('')}`
}

export type OrderDialogProps = {
  side: OrderSide
  symbol: string
  market: string
  currency: string
  price: number | null
  isPriceLoading: boolean
  priceSource: 'live' | 'snapshot' | 'none'
  isFundsLoading: boolean
  fundsError: string | null
  fundsCurrency: string | null
  availableToOperate: number | null
  totalInPesos: number
  quantityInputId: string
  quantityInput: string
  onQuantityChange: (value: string) => void
  riskDefaults: OrderRiskDefaultsResponse | null
  stopLossEnabled: boolean
  takeProfitEnabled: boolean
  stopLossPriceInput: string
  takeProfitPriceInput: string
  onStopLossEnabledChange: (value: boolean) => void
  onTakeProfitEnabledChange: (value: boolean) => void
  onStopLossPriceInputChange: (value: string) => void
  onTakeProfitPriceInputChange: (value: string) => void
  orderAmount: number | null
  projectedFreeAfter: number | null
  isSubmitting: boolean
  errorMessage?: string | null
  onCancel: () => void
  onSubmit: () => void
}

export function OrderDialog({
  side,
  symbol,
  market,
  currency,
  price,
  isPriceLoading,
  priceSource,
  isFundsLoading,
  fundsError,
  fundsCurrency,
  availableToOperate,
  totalInPesos,
  quantityInputId,
  quantityInput,
  onQuantityChange,
  riskDefaults,
  stopLossEnabled,
  takeProfitEnabled,
  stopLossPriceInput,
  takeProfitPriceInput,
  onStopLossEnabledChange,
  onTakeProfitEnabledChange,
  onStopLossPriceInputChange,
  onTakeProfitPriceInputChange,
  orderAmount,
  projectedFreeAfter,
  isSubmitting,
  errorMessage,
  onCancel,
  onSubmit,
}: OrderDialogProps) {
  const mousedownOnOverlayRef = useRef(false)

  function handleOverlayMouseDown(event: React.MouseEvent) {
    mousedownOnOverlayRef.current = event.target === event.currentTarget
  }

  function handleOverlayClick(event: React.MouseEvent) {
    if (mousedownOnOverlayRef.current && event.target === event.currentTarget) {
      onCancel()
    }
    mousedownOnOverlayRef.current = false
  }

  return (
    <div
      className="modal-overlay"
      onMouseDown={handleOverlayMouseDown}
      onClick={handleOverlayClick}
    >
      <div className="modal-card">
        <h2>{side === 'buy' ? 'Покупка акции' : 'Продажа акции'}</h2>
        <p className="subtitle">
          {symbol} · {market} · {normalizeCurrencyCode(currency)}
        </p>
        <p className="subtitle">
          Цена:{' '}
          {price === null ? '-' : formatCurrency(price, currency)}{' '}
          {isPriceLoading
            ? '(обновление...)'
            : priceSource === 'live'
              ? '(live)'
              : priceSource === 'snapshot'
                ? '(snapshot)'
                : ''}
        </p>
        <p className="subtitle">
          {isFundsLoading
            ? 'Доступный лимит: загрузка...'
            : fundsError
              ? `Доступный лимит: ошибка (${fundsError})`
              : fundsCurrency !== null && availableToOperate !== null
                ? `Доступный лимит (${normalizeCurrencyCode(fundsCurrency)}): ${formatNumber(availableToOperate)}`
                : 'Доступный лимит: нет счёта в валюте инструмента'}
        </p>
        <p className="subtitle">Общий капитал (ARS): {formatNumber(totalInPesos)}</p>
        <label className="modal-label" htmlFor={quantityInputId}>
          Количество
        </label>
        <input
          id={quantityInputId}
          className="modal-input"
          type="text"
          inputMode="numeric"
          pattern="[0-9]*"
          value={quantityInput}
          onChange={(event) => onQuantityChange(event.target.value.replace(/\D/g, ''))}
        />
        <p className="subtitle risk-defaults-note">
          Настройки риска (YAML): риск {formatNumber((riskDefaults?.risk_per_trade ?? 0) * 100)}%, SL ATR ×
          {formatNumber(riskDefaults?.sl_atr_mult ?? 0)}, TP RR {formatNumber(riskDefaults?.tp_rr ?? 0)}
        </p>
        <div className="modal-risk-grid">
          <label className="modal-check">
            <input
              type="checkbox"
              checked={stopLossEnabled}
              onChange={(event) => onStopLossEnabledChange(event.target.checked)}
            />
            Stop-loss
          </label>
          {stopLossEnabled ? (
            <input
              className="modal-input"
              type="text"
              inputMode="decimal"
              placeholder="Цена Stop-loss"
              value={stopLossPriceInput}
              onChange={(event) => onStopLossPriceInputChange(sanitizeDecimalInput(event.target.value))}
            />
          ) : null}
          <label className="modal-check">
            <input
              type="checkbox"
              checked={takeProfitEnabled}
              onChange={(event) => onTakeProfitEnabledChange(event.target.checked)}
            />
            Take-profit
          </label>
          {takeProfitEnabled ? (
            <input
              className="modal-input"
              type="text"
              inputMode="decimal"
              placeholder="Цена Take-profit"
              value={takeProfitPriceInput}
              onChange={(event) => onTakeProfitPriceInputChange(sanitizeDecimalInput(event.target.value))}
            />
          ) : null}
        </div>
        <p className="subtitle">Сумма ордера: {orderAmount === null ? '-' : formatCurrency(orderAmount, currency)}</p>
        <p className="subtitle">
          Остаток свободных средств после ордера:{' '}
          {projectedFreeAfter === null ? (
            '-'
          ) : (
            <span className={projectedFreeAfter >= 0 ? 'positive' : 'negative'}>
              {formatCurrency(projectedFreeAfter, currency)}
            </span>
          )}
        </p>
        {errorMessage ? <div className="status error modal-status">{errorMessage}</div> : null}
        <div className="modal-actions">
          <button type="button" className="btn secondary" onClick={onCancel} disabled={isSubmitting}>
            Отмена
          </button>
          <button type="button" className={side === 'buy' ? 'btn primary' : 'btn danger'} onClick={onSubmit} disabled={isSubmitting}>
            {isSubmitting ? 'Отправка...' : side === 'buy' ? 'Купить' : 'Продать'}
          </button>
        </div>
      </div>
    </div>
  )
}
