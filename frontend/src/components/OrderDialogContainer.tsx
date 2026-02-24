import { OrderDialog, type OrderDialogProps } from './OrderDialog'

export type OrderTarget = { symbol: string; market: string; currency: string }

export type OrderDialogContainerProps = {
  orderTarget: OrderTarget | null
} & Omit<OrderDialogProps, 'symbol' | 'market' | 'currency'>

export function OrderDialogContainer({
  orderTarget,
  ...rest
}: OrderDialogContainerProps) {
  if (!orderTarget) {
    return null
  }
  return (
    <OrderDialog
      symbol={orderTarget.symbol}
      market={orderTarget.market}
      currency={orderTarget.currency}
      {...rest}
    />
  )
}
