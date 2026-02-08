import { NavLink } from 'react-router-dom'

export function TopNav() {
  return (
    <header className="topbar">
      <p className="brand">IOL Dashboard</p>
      <nav className="tabs">
        <NavLink to="/" end className={({ isActive }) => (isActive ? 'active' : '')}>
          Главная
        </NavLink>
        <NavLink to="/portfolio" className={({ isActive }) => (isActive ? 'active' : '')}>
          Портфель
        </NavLink>
        <NavLink to="/signals" className={({ isActive }) => (isActive ? 'active' : '')}>
          Сигналы
        </NavLink>
      </nav>
    </header>
  )
}
