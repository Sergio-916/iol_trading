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
    <div className="table-actions flex flex-wrap gap-2">
      <button type="button" className="btn primary table-action-btn min-h-[44px] min-w-[64px] touch-manipulation" onClick={onBuy} disabled={buyDisabled}>
        Buy
      </button>
      <button type="button" className="btn danger table-action-btn min-h-[44px] min-w-[64px] touch-manipulation" onClick={onSell} disabled={sellDisabled}>
        Sell
      </button>
    </div>
  )
}
