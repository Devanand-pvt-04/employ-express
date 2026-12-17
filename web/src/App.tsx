import { useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { api } from './api'
import type { TrackerSummary } from './api'
import { useAuth } from './auth'
import CoachPage from './pages/Coach'
import JobsPage from './pages/Jobs'
import Login from './pages/Login'
import PreferencesPage from './pages/Preferences'
import ProfilePage from './pages/Profile'
import ReviewPage from './pages/Review'
import SetupPage from './pages/Setup'
import TailorPage from './pages/Tailor'
import TrackerPage from './pages/Tracker'

export default function App() {
  const { user, loading, logout } = useAuth()
  const location = useLocation()
  const [summary, setSummary] = useState<TrackerSummary | null>(null)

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

  return (
    <div className="shell">
      <header className="topbar">
        <span className="brand">EmployExpress</span>
        <nav>
          <NavLink to="/jobs">Jobs</NavLink>
          <NavLink to="/tracker">
            Tracker
            {!!summary?.follow_ups_due && (
              <span className="badge" title="Follow-ups due">
                {summary.follow_ups_due}
              </span>
            )}
          </NavLink>
          <NavLink to="/review">
            Review
            {!!summary?.review && (
              <span className="badge badge-bad" title="Emails waiting for review">
                {summary.review}
              </span>
            )}
          </NavLink>
          <NavLink to="/setup">Setup</NavLink>
          <NavLink to="/preferences">Preferences</NavLink>
          <NavLink to="/profile">Profile</NavLink>
          <NavLink to="/coach">LinkedIn coach</NavLink>
        </nav>
        <div className="who">
          <span className="muted">{user.display_name || user.email}</span>
          <button className="link" onClick={logout}>
            Sign out
          </button>
        </div>
      </header>
      <main>
        <Routes>
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id/tailor" element={<TailorPage />} />
          <Route path="/tracker" element={<TrackerPage />} />
          <Route path="/review" element={<ReviewPage />} />
          <Route path="/coach" element={<CoachPage />} />
          <Route path="/setup" element={<SetupPage />} />
          <Route path="/preferences" element={<PreferencesPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="*" element={<Navigate to="/setup" replace />} />
        </Routes>
      </main>
    </div>
  )
}
