import { useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useSearchParams } from 'react-router-dom'
import { api } from './api'
import type { TrackerSummary } from './api'
import { useAuth } from './auth'
import CoachPage from './pages/Coach'
import JobsPage from './pages/Jobs'
import Login from './pages/Login'
import ProfilePage from './pages/Profile'
import SettingsPage from './pages/Settings'
import TailorPage from './pages/Tailor'
import TodayPage from './pages/Today'
import TrackerPage from './pages/Tracker'

/** Old addresses (bookmarks, links in digests sent before the redesign) still land somewhere. */
function LegacyPreferences() {
  const [params] = useSearchParams()
  return <Navigate to={params.get('tab') === 'companies' ? '/settings/companies' : '/settings/search'} replace />
}

export default function App() {
  const { user, loading, logout } = useAuth()
  const location = useLocation()
  const [summary, setSummary] = useState<TrackerSummary | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)

  useEffect(() => {
    if (!user) return
    api<TrackerSummary>('/api/tracker/summary').then(setSummary).catch(() => {})
  }, [user, location.pathname])

  if (loading) return <div className="center muted">Loading…</div>
  if (!user) {
    return (
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    )
  }

  const trackerAttention = (summary?.follow_ups_due ?? 0) + (summary?.review ?? 0)

  return (
    <div className="shell">
      <header className="topbar">
        <NavLink to="/today" className="brand">
          EmployExpress
        </NavLink>
        <button
          className="menu-button"
          aria-expanded={menuOpen}
          aria-controls="main-nav"
          onClick={() => setMenuOpen(!menuOpen)}
        >
          {menuOpen ? 'Close' : 'Menu'}
          {!menuOpen && trackerAttention > 0 && <span className="dot" aria-hidden />}
        </button>
        <nav id="main-nav" className={menuOpen ? 'open' : ''} aria-label="Main" onClick={() => setMenuOpen(false)}>
          <NavLink to="/today">Today</NavLink>
          <NavLink to="/jobs">Jobs</NavLink>
          <NavLink to="/tracker">
            Tracker
            {trackerAttention > 0 && (
              <span
                className={`badge ${summary?.review ? 'badge-bad' : ''}`}
                title={[
                  summary?.review ? `${summary.review} emails to review` : '',
                  summary?.follow_ups_due ? `${summary.follow_ups_due} follow-ups due` : '',
                ]
                  .filter(Boolean)
                  .join(', ')}
              >
                {trackerAttention}
              </span>
            )}
          </NavLink>
          <NavLink to="/profile">Profile</NavLink>
          <NavLink to="/coach">LinkedIn</NavLink>
          <NavLink to="/settings">Settings</NavLink>
          <div className="who">
            <span className="muted">{user.display_name || user.email}</span>
            <button className="link" onClick={logout}>
              Sign out
            </button>
          </div>
        </nav>
      </header>
      <main>
        <Routes>
          <Route path="/today" element={<TodayPage />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id/tailor" element={<TailorPage />} />
          <Route path="/tracker" element={<TrackerPage />} />
          <Route path="/tracker/review" element={<TrackerPage />} />
          <Route path="/coach" element={<CoachPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="/settings" element={<Navigate to="/settings/search" replace />} />
          <Route path="/settings/:tab" element={<SettingsPage />} />
          <Route path="/review" element={<Navigate to="/tracker/review" replace />} />
          <Route path="/setup" element={<Navigate to="/settings/connections" replace />} />
          <Route path="/preferences" element={<LegacyPreferences />} />
          <Route path="/login" element={<Navigate to="/today" replace />} />
          <Route path="*" element={<Navigate to="/today" replace />} />
        </Routes>
      </main>
    </div>
  )
}
