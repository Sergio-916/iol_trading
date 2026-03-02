import './App.css'
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { MarketSourcePanel } from './components/MarketSourcePanel'
import { TopNav } from './components/TopNav'
import { PortfolioPage } from './pages/PortfolioPage'
import { QualifiedSignalsPage } from './pages/QualifiedSignalsPage'
import { TradeJournalPage } from './pages/TradeJournalPage'
import { UserStocksPage } from './pages/UserStocksPage'

function MarketScopedShell() {
  return (
    <main className="signals-workspace">
      <MarketSourcePanel />

      <section className="app-shell signals-shell">
        <TopNav />
        <Outlet />
      </section>
    </main>
  )
}

function RedirectToPortfolio() {
  const location = useLocation()
  return <Navigate to={{ pathname: '/portfolio', search: location.search }} replace />
}

function App() {
  return (
    <Routes>
      <Route element={<MarketScopedShell />}>
        <Route path="/" element={<RedirectToPortfolio />} />
        <Route path="/portfolio" element={<PortfolioPage />} />
        <Route path="/user-stocks" element={<UserStocksPage />} />
        <Route path="/signals" element={<QualifiedSignalsPage />} />
        <Route path="/trade-journal" element={<TradeJournalPage />} />
        <Route path="*" element={<RedirectToPortfolio />} />
      </Route>
    </Routes>
  )
}

export default App
