import { useLocation } from 'react-router-dom'
import { useSearchParams } from 'react-router-dom'


import { PageStatusMessages } from '../components/PageStatusMessages'
import { StocksPageHeader } from '../components/StocksPageHeader'
import { readMarketScopeFromSearch } from '../lib/marketScope'
import {
  formatCurrency,
  formatDateTime,
  formatNumber,
  formatPercent,
  normalizeCurrencyCode,
} from '../lib/format'
import { useTradeJournalOperations } from '../hooks/useTradeJournalOperations'
import type { TradeJournalOperation, TradeJournalProfitability } from '../types/stocks'
import TradeJornalOpenCloseRadio from '../components/TradeJornalOpenCloseRadio'

const EXECUTION_KIND_LABELS: Record<TradeJournalOperation['open_execution_kind'], string> = {
  stop_loss: 'Авто SL',
  take_profit: 'Авто TP',
  linked: 'Авто',
  manual: 'Ручная',
}

function executionKindLabel(kind: TradeJournalOperation['open_execution_kind']): string {
  return EXECUTION_KIND_LABELS[kind]
}

const PROFITABILITY_LABELS: Record<TradeJournalProfitability, string> = {
  profit: 'Прибыль',
  loss: 'Убыток',
  breakeven: 'Безубыток',
  open: 'Открыто',
}

function profitabilityLabel(value: TradeJournalProfitability): string {
  return PROFITABILITY_LABELS[value]
}

const PROFITABILITY_CLASSES: Record<TradeJournalProfitability, string> = {
  profit: 'positive',
  loss: 'negative',
  breakeven: '',
  open: '',
}

function profitabilityClass(value: TradeJournalProfitability): string {
  return PROFITABILITY_CLASSES[value]
}

function renderCurrencyTotals(map: Record<string, number>): string {
  const entries = Object.entries(map)
  if (entries.length === 0) {
    return 'Нет данных'
  }
  return entries
    .map(([currency, value]) => formatCurrency(value, normalizeCurrencyCode(currency)))
    .join(' · ')
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isValidDeal(item: TradeJournalOperation): boolean {
  switch (true) {
    case !item.deal_id:
    case !item.opened_at:
    case !isFiniteNumber(item.quantity):
    case item.quantity <= 0:
    case !isFiniteNumber(item.entry_price):
    case item.entry_price <= 0:
    case item.status === 'closed' && !isFiniteNumber(item.exit_price):
      return false
    default:
      return true
  }
}

/** Filter by status and sort by closed_at descending (newest first). */
function filterAndSortOperations(
  items: TradeJournalOperation[],
  statusFilter: string,
): TradeJournalOperation[] {
  const filtered =
    statusFilter === 'all'
      ? items
      : items.filter((item) => item.status === statusFilter)
  return [...filtered].sort((a, b) => {
    const timeA = a.closed_at ? new Date(a.closed_at).getTime() : 0
    const timeB = b.closed_at ? new Date(b.closed_at).getTime() : 0
    return timeB - timeA
  })
}

/** Single row: card (mobile) or table row (desktop). */
function JournalRow({
  item,
  layout,
}: {
  item: TradeJournalOperation
  layout: 'card' | 'table'
}) {
  const pnlContent =
    item.realized_pnl_amount === null ? (
      <span className={profitabilityClass(item.profitability)}>
        {profitabilityLabel(item.profitability)}
      </span>
    ) : (
      <span className={profitabilityClass(item.profitability)}>
        {formatCurrency(item.realized_pnl_amount, item.currency)}
        {item.realized_pnl_percent === null
          ? ''
          : ` (${formatPercent(item.realized_pnl_percent)})`}
      </span>
    )

  if (layout === 'card') {
    return (
      <article
        className="rounded-xl border border-[rgba(140,169,184,0.2)] bg-[rgba(16,39,53,0.85)] p-4 flex flex-col gap-3"
        aria-label={`Deal ${item.symbol} ${item.deal_id}`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <span className="symbol font-semibold">{item.symbol}</span>
          <span className="text-xs text-[#9fc0d4]">
            {item.status === 'closed' ? 'Закрыта' : 'Открыта'}
          </span>
        </div>
        <span className="meta block text-sm">
          {item.market} · {item.plazo} · {item.currency}
        </span>
        <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
          <div>
            <span className="text-[#9fc0d4]">Открытие</span>
            <p>{formatDateTime(item.opened_at)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Закрытие</span>
            <p>{item.closed_at ? formatDateTime(item.closed_at) : '-'}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Qty</span>
            <p>{formatNumber(item.quantity)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Entry</span>
            <p>{formatCurrency(item.entry_price, item.currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Exit</span>
            <p>
              {item.exit_price === null ? '-' : formatCurrency(item.exit_price, item.currency)}
            </p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Комиссия</span>
            <p>{formatCurrency(item.commission_amount, item.currency)}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">PnL</span>
            <p>{pnlContent}</p>
          </div>
          <div>
            <span className="text-[#9fc0d4]">Закрытие</span>
            <p>
              {item.close_execution_kind === null
                ? '-'
                : executionKindLabel(item.close_execution_kind)}
            </p>
          </div>
          <div className="col-span-2">
            <span className="text-[#9fc0d4]">Операции</span>
            <p className="text-xs">
              B:{item.buy_broker_operation_id ?? '-'} / S:{item.sell_broker_operation_id ?? '-'}
            </p>
          </div>
        </div>
      </article>
    )
  }

  return (
    <tr>
      <td>{formatDateTime(item.opened_at)}</td>
      <td>{item.closed_at ? formatDateTime(item.closed_at) : '-'}</td>
      <td>
        <span className="symbol">{item.symbol}</span>
        <span className="meta">
          {item.market} · {item.plazo} · {item.currency}
        </span>
      </td>
      <td>{formatNumber(item.quantity)}</td>
      <td>{formatCurrency(item.entry_price, item.currency)}</td>
      <td>
        {item.exit_price === null ? '-' : formatCurrency(item.exit_price, item.currency)}
      </td>
      <td>{formatCurrency(item.commission_amount, item.currency)}</td>
      <td>{pnlContent}</td>
      <td>{item.status === 'closed' ? 'Закрыта' : 'Открыта'}</td>
      <td>
        {item.close_execution_kind === null
          ? '-'
          : executionKindLabel(item.close_execution_kind)}
      </td>
      <td>
        B:{item.buy_broker_operation_id ?? '-'} / S:{item.sell_broker_operation_id ?? '-'}
      </td>
    </tr>
  )
}

export function TradeJournalPage() {
  const location = useLocation()
  const marketScope = readMarketScopeFromSearch(location.search)
  const marketLabel = marketScope === 'eeuu' ? 'Estados Unidos' : 'Argentina'
  const query = useTradeJournalOperations(marketScope)
  const data = query.data ?? null
  const items = (data?.items ?? []).filter(isValidDeal)

  const [searchParams] = useSearchParams();
  const currentStatus = searchParams.get('status') || 'all';

  const selectedItems = filterAndSortOperations(items, currentStatus)

  const metrics = [
    { label: 'Всего сделок / Открыто', value: `${data?.count ?? 0} / ${data?.open_count ?? 0}`, type: 'value' as const },
    { label: 'Сделок прибыльных / убыточных', value: `${data?.profitable_count ?? 0} / ${data?.loss_count ?? 0}`, type: 'value' as const },
    { label: 'Реализованный PnL', value: renderCurrencyTotals(data?.realized_pnl_by_currency ?? {}), type: 'list' as const },
    { label: 'Комиссии', value: renderCurrencyTotals(data?.commission_by_currency ?? {}), type: 'list' as const },
  ]

  return (
    <section className="page-section p-3 min-w-0 sm:p-4 md:p-5">
      <StocksPageHeader
        title="Журнал сделок"
        subtitle={
          <>
            Агрегированные сделки buy→sell с оценкой комиссии и PnL ({marketLabel}). Комиссия:{' '}
            {data ? formatPercent(data.commission_rate * 100) : '0.6%'}.
          </>
        }
        onRefresh={() => void query.refetch()}
        syncLabel="Обновить журнал"
        onSync={() => void query.refetch()}
        isSyncing={query.isFetching}
      />

      <PageStatusMessages
        error={query.error instanceof Error ? query.error.message : null}
        success={null}
      />

      <section className="grid grid-cols-1 gap-3 mb-4 sm:grid-cols-2 lg:grid-cols-4">
        {metrics.map((m) => (
          <article key={m.label} className="metric-card">
            <p className="metric-label">{m.label}</p>
            <p className={m.type === 'list' ? 'metric-list' : 'metric-value'}>{m.value}</p>
          </article>
        ))}
      </section>

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <TradeJornalOpenCloseRadio />
      </div>

      <section className="table-wrap overflow-x-auto min-w-0">
        {query.isPending ? (
          <div className="status neutral">Загрузка журнала...</div>
        ) : items.length === 0 ? (
          <div className="status neutral">Операции не найдены.</div>
        ) : (
          <>
            <div className="flex flex-col gap-3 lg:hidden">
              {selectedItems.map((item) => (
                <JournalRow key={`card-${item.deal_id}`} item={item} layout="card" />
              ))}
            </div>
            <table className="journal-table hidden w-full min-w-[900px] lg:table">
              <thead>
                <tr>
                  <th>Открытие</th>
                  <th>Закрытие</th>
                  <th>Тикер</th>
                  <th>Qty</th>
                  <th>Entry</th>
                  <th>Exit</th>
                  <th>Комиссия</th>
                  <th>PnL</th>
                  <th>Статус</th>
                  <th>Закрытие</th>
                  <th>Операции</th>
                </tr>
              </thead>
              <tbody>
                {selectedItems.map((item) => (
                  <JournalRow key={`row-${item.deal_id}`} item={item} layout="table" />
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>
    </section>
  )
}
