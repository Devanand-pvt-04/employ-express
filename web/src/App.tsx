import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from './auth'
import CoachPage from './pages/Coach'
import JobsPage from './pages/Jobs'
import Login from './pages/Login'
import PreferencesPage from './pages/Preferences'
import ProfilePage from './pages/Profile'
import SetupPage from './pages/Setup'
import TailorPage from './pages/Tailor'

// Screens from later milestones, shown so the shape of the app is visible.
const LATER = ['Tracker', 'Review']

export default function App() {
  const { user, loading, logout } = useAuth()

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
          <NavLink to="/setup">Setup</NavLink>
          <NavLink to="/preferences">Preferences</NavLink>
          <NavLink to="/profile">Profile</NavLink>
          <NavLink to="/coach">LinkedIn coach</NavLink>
          {LATER.map((label) => (
            <span key={label} className="nav-later" title="Coming in a later milestone">
              {label}
            </span>
          ))}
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
