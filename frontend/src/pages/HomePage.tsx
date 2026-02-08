import { Link } from 'react-router-dom'

export function HomePage() {
  return (
    <section className="page-section">
      <div className="dashboard-header">
        <div>
          <p className="eyebrow">IOL Trading</p>
          <h1>Торговый дашборд</h1>
          <p className="subtitle">Выбери раздел: портфель или квалифицированные сигналы.</p>
        </div>
      </div>

      <section className="metrics">
        <Link to="/portfolio" className="card-link">
          <article className="metric-card clickable">
            <p className="metric-label">Портфель</p>
            <p className="metric-value">Открыть</p>
            <p className="subtitle">Текущие позиции и PnL.</p>
          </article>
        </Link>
        <Link to="/signals" className="card-link">
          <article className="metric-card clickable">
            <p className="metric-label">Квалифицированные акции</p>
            <p className="metric-value">Открыть</p>
            <p className="subtitle">Buy/Sell/None по логике `main_stocks.py`.</p>
          </article>
        </Link>
      </section>
    </section>
  )
}
