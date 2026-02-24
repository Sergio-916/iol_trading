import { useLocation, useNavigate } from 'react-router-dom'

import { readMarketScopeFromSearch, withMarketScopeSearch } from '../lib/marketScope'
import type { QualifiedSignalsMarketScope } from '../types/stocks'

export function MarketSourcePanel() {
  const location = useLocation()
  const navigate = useNavigate()
  const marketScope = readMarketScopeFromSearch(location.search)
  const marketLabel = marketScope === 'eeuu' ? 'Estados Unidos' : 'Argentina'

  function switchScope(scope: QualifiedSignalsMarketScope): void {
    if (scope === marketScope) {
      return
    }
    navigate(
      {
        pathname: location.pathname,
        search: withMarketScopeSearch(location.search, scope),
      },
      { replace: false },
    )
  }

  return (
    <aside className="signals-source-panel">
      <p className="eyebrow">Рынок</p>
      <h3 className="signals-source-title">Источник сигналов</h3>
      <div className="signals-source-options">
        <button
          type="button"
          className={`signals-source-btn ${marketScope === 'argentina' ? 'active' : ''}`}
          onClick={() => switchScope('argentina')}
        >
          Argentina
        </button>
        <button
          type="button"
          className={`signals-source-btn ${marketScope === 'eeuu' ? 'active' : ''}`}
          onClick={() => switchScope('eeuu')}
        >
          Estados Unidos
        </button>
      </div>
      <p className="subtitle">Текущий режим: {marketLabel}</p>
    </aside>
  )
}
