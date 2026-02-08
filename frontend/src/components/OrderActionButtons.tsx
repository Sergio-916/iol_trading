type OrderActionButtonsProps = {
  onBuy: () => void
  onSell: () => void
  buyDisabled?: boolean
  sellDisabled?: boolean
}

export function OrderActionButtons({
  onBuy,
  onSell,
  buyDisabled = false,
  sellDisabled = false,
}: OrderActionButtonsProps) {
  return (
    <div className="table-actions">
      <button type="button" className="btn primary table-action-btn" onClick={onBuy} disabled={buyDisabled}>
        Buy
      </button>
      <button type="button" className="btn danger table-action-btn" onClick={onSell} disabled={sellDisabled}>
        Sell
      </button>
    </div>
  )
}
