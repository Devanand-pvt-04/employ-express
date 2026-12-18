import { Navigate, NavLink, useParams } from 'react-router-dom'
import Companies from '../discovery/Companies'
import Connections from '../settings/Connections'
import SearchSettings from '../settings/SearchSettings'

const TABS = [
  {
    key: 'search',
    label: 'Search and digest',
    blurb: 'What the search looks for and scores on, and when your daily digest arrives.',
  },
  {
    key: 'companies',
    label: 'Companies',
    blurb: 'Companies whose career boards are checked every few hours, and ones the app suggests.',
  },
  {
    key: 'connections',
    label: 'Connections',
    blurb: 'Your job inbox, digest channels, AI model and job-site keys, step by step.',
  },
] as const

/** One place for everything you set once and rarely touch: search, watch list, connections. */
export default function SettingsPage() {
  const { tab } = useParams()
  const current = TABS.find((t) => t.key === tab)
  if (!current) return <Navigate to="/settings/search" replace />
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p className="muted">{current.blurb}</p>
        </div>
      </div>
      <nav className="tabs page-tabs" aria-label="Settings">
        {TABS.map((t) => (
          <NavLink key={t.key} to={`/settings/${t.key}`} className={({ isActive }) => (isActive ? 'tab active' : 'tab')}>
            {t.label}
          </NavLink>
        ))}
      </nav>
      {current.key === 'search' && <SearchSettings />}
      {current.key === 'companies' && <Companies />}
      {current.key === 'connections' && <Connections />}
    </div>
  )
}
