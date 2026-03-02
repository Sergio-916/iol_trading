import type { QualifiedSignalsMarketScope } from '../types/stocks'

export const queryKeys = {
  portfolio: {
    all: ['portfolio'] as const,
    positions: (scope: QualifiedSignalsMarketScope) =>
      ['portfolio', 'positions', scope] as const,
    sync: () => ['portfolio', 'sync'] as const,
  },
  qualifiedSignals: {
    all: ['qualifiedSignals'] as const,
    list: (scope: QualifiedSignalsMarketScope) =>
      ['qualifiedSignals', 'list', scope] as const,
    sync: (scope: QualifiedSignalsMarketScope) =>
      ['qualifiedSignals', 'sync', scope] as const,
  },
  tradeJournal: {
    all: ['tradeJournal'] as const,
    operations: (scope: QualifiedSignalsMarketScope) =>
      ['tradeJournal', 'operations', scope] as const,
  },
  availableFunds: () => ['availableFunds'] as const,
  riskDefaults: () => ['riskDefaults'] as const,
  userStocks: {
    all: ['userStocks'] as const,
    list: () => ['userStocks', 'list'] as const,
  },
} as const
