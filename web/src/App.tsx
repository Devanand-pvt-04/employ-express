import { lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useSearchParams } from 'react-router-dom'
import { api, TRACKER_CHANGED_EVENT } from './api'
import type { TrackerSummary } from './api'
import { useAuth } from './auth'
import { PageSkeleton } from './components/Skeleton'
import Login from './pages/Login'
import TodayPage from './pages/Today'

// Today is the landing page and ships in the main bundle; the rest load when first opened,
// so a phone on mobile data shows the home screen sooner.
const JobsPage = lazy(() => import('./pages/Jobs'))
const TrackerPage = lazy(() => import('./pages/Tracker'))
const TailorPage = lazy(() => import('./pages/Tailor'))
const CoachPage = lazy(() => import('./pages/Coach'))
const ProfilePage = lazy(() => import('./pages/Profile'))
const SettingsPage = lazy(() => import('./pages/Settings'))

const BADGE_REFRESH_MS = 5 * 60 * 1000

/** The tracker badge's counts. Fetched once, then after tracker changes, when the tab comes
 * back into view, and every few minutes, instead of on every page change: each request can
 * wake the API from zero and costs Turso reads. */
function useTrackerSummary(signedIn: boolean): TrackerSummary | null {
  const [summary, setSummary] = useState<TrackerSummary | null>(null)
  useEffect(() => {
    if (!signedIn) return
    let last = 0
    const load = (force = false) => {
      if (!force && Date.now() - last < 30_000) return
      last = Date.now()
      api<TrackerSummary>('/api/tracker/summary').then(setSummary).catch(() => {})
    }
    const changed = () => setTimeout(() => load(true), 300) // after the change settles
    const visible = () => document.visibilityState === 'visible' && load()
    load(true)
    const timer = setInterval(() => document.visibilityState === 'visible' && load(true), BADGE_REFRESH_MS)
    window.addEventListener(TRACKER_CHANGED_EVENT, changed)
    document.addEventListener('visibilitychange', visible)
    return () => {
      clearInterval(timer)
      window.removeEventListener(TRACKER_CHANGED_EVENT, changed)
      document.removeEventListener('visibilitychange', visible)
    }
  }, [signedIn])
  return summary
}

/** Old addresses (bookmarks, links in digests sent before the redesign) still land somewhere. */
function LegacyPreferences() {
  const [params] = useSearchParams()
  return <Navigate to={params.get('tab') === 'companies' ? '/settings/companies' : '/settings/search'} replace />
}

export default function App() {
  const { user, loading, logout } = useAuth()
  const summary = useTrackerSummary(!!user)
  const [menuOpen, setMenuOpen] = useState(false)

  if (loading)
    return (
      <div className="center">
        <span className="spinner" aria-label="Loading" />
      </div>
    )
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
          <img src="/favicon.svg" alt="" width={22} height={22} />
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
            <span className="avatar" aria-hidden>
              {(user.display_name || user.email).trim().charAt(0).toUpperCase()}
            </span>
            <span className="muted">{user.display_name || user.email}</span>
            <button className="link" onClick={logout}>
              Sign out
            </button>
          </div>
        </nav>
      </header>
      <main>
        <Suspense fallback={<PageSkeleton />}>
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
        </Suspense>
      </main>
    </div>
  )
}
