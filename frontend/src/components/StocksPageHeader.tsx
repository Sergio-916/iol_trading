import type { ReactNode } from 'react'

export type StocksPageHeaderProps = {
  title: string
  subtitle: ReactNode
  onRefresh: () => void
  syncLabel: string
  onSync: () => void
  isSyncing: boolean
  refreshLabel?: string
}

export function StocksPageHeader({
  title,
  subtitle,
  onRefresh,
  syncLabel,
  onSync,
  isSyncing,
  refreshLabel = 'Обновить',
}: StocksPageHeaderProps) {
  return (
    <section className="dashboard-header flex flex-col gap-4 mb-4 md:flex-row md:justify-between md:items-start">
      <div className="min-w-0">
        <p className="eyebrow">IOL Trading</p>
        <h1 className="text-xl font-bold md:text-2xl">{title}</h1>
        <p className="subtitle">{subtitle}</p>
      </div>
      <div className="header-actions flex flex-col gap-2 w-full md:flex-row md:w-auto md:gap-3">
        <button type="button" className="btn secondary min-h-[44px] md:min-h-0" onClick={() => void onRefresh()}>
          {refreshLabel}
        </button>
        <button type="button" className="btn primary min-h-[44px] md:min-h-0" onClick={() => void onSync()} disabled={isSyncing}>
          {isSyncing ? 'Синхронизация...' : syncLabel}
        </button>
      </div>
    </section>
  )
}
