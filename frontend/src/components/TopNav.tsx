import { NavLink } from 'react-router-dom'
import { useLocation } from 'react-router-dom'

export function TopNav() {
  const location = useLocation()
  const search = location.search

  return (
    <header className="topbar">
      <p className="brand">IOL Dashboard</p>
      <nav className="tabs">
        <NavLink
          to={{ pathname: '/portfolio', search }}
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          Портфель
        </NavLink>
        <NavLink
          to={{ pathname: '/user-stocks', search }}
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          Мои тикеры
        </NavLink>
        <NavLink
          to={{ pathname: '/signals', search }}
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          Сигналы
        </NavLink>
        <NavLink
          to={{ pathname: '/trade-journal', search }}
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          Журнал сделок
        </NavLink>
      </nav>
    </header>
  )
}
