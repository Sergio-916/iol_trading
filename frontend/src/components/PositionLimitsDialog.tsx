import { useRef } from 'react'
import { formatCurrency, normalizeCurrencyCode } from '../lib/format'

function sanitizeDecimalInput(value: string): string {
  const normalized = value.replace(',', '.').replace(/[^0-9.]/g, '')
  const [integerPart, ...rest] = normalized.split('.')
  if (rest.length === 0) {
    return integerPart
  }
  return `${integerPart}.${rest.join('')}`
}

type PositionLimitsDialogProps = {
  symbol: string
  market: string
  currency: string
  stopLossEnabled: boolean
  takeProfitEnabled: boolean
  stopLossPriceInput: string
  takeProfitPriceInput: string
  currentStopLoss: number | null
  currentTakeProfit: number | null
  isSubmitting: boolean
  errorMessage?: string | null
  onStopLossEnabledChange: (value: boolean) => void
  onTakeProfitEnabledChange: (value: boolean) => void
  onStopLossPriceInputChange: (value: string) => void
  onTakeProfitPriceInputChange: (value: string) => void
  onCancel: () => void
  onSave: () => void
  onRemoveAll: () => void
}

export function PositionLimitsDialog({
  symbol,
  market,
  currency,
  stopLossEnabled,
  takeProfitEnabled,
  stopLossPriceInput,
  takeProfitPriceInput,
  currentStopLoss,
  currentTakeProfit,
  isSubmitting,
  errorMessage,
  onStopLossEnabledChange,
  onTakeProfitEnabledChange,
  onStopLossPriceInputChange,
  onTakeProfitPriceInputChange,
  onCancel,
  onSave,
  onRemoveAll,
}: PositionLimitsDialogProps) {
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
        <h2>Лимиты позиции</h2>
        <p className="subtitle">
          {symbol} · {market} · {normalizeCurrencyCode(currency)}
        </p>
        <p className="subtitle">
          Текущие: SL {currentStopLoss === null ? '-' : formatCurrency(currentStopLoss, currency)} · TP{' '}
          {currentTakeProfit === null ? '-' : formatCurrency(currentTakeProfit, currency)}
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
        {errorMessage ? <div className="status error modal-status">{errorMessage}</div> : null}

        <div className="modal-actions limits-modal-actions">
          <button type="button" className="btn secondary" onClick={onCancel} disabled={isSubmitting}>
            Отмена
          </button>
          <button type="button" className="btn danger" onClick={onRemoveAll} disabled={isSubmitting}>
            Удалить SL/TP
          </button>
          <button type="button" className="btn primary" onClick={onSave} disabled={isSubmitting}>
            {isSubmitting ? 'Сохранение...' : 'Сохранить'}
          </button>
        </div>
      </div>
    </div>
  )
}
