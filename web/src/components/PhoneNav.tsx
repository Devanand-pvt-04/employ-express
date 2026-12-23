import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router-dom'

function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      {children}
    </svg>
  )
}

/** The tab bar at the bottom of a phone's screen. The four everyday pages are one tap away;
 * the rest sit under More. Wider screens show the top navigation instead (see index.css). */
export default function PhoneNav({
  name,
  attention,
  urgent,
  onSignOut,
}: {
  name: string
  attention: number
  urgent: boolean
  onSignOut: () => void
}) {
  const [open, setOpen] = useState(false)
  const { pathname } = useLocation()
  const ref = useRef<HTMLElement>(null)
  const inMore = pathname.startsWith('/coach') || pathname.startsWith('/settings')

  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('pointerdown', outside)
    window.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('keydown', esc)
    }
  }, [open])

  return (
    <nav className="phone-nav" aria-label="Main" ref={ref}>
      {open && (
        <div className="phone-more" id="phone-more" onClick={() => setOpen(false)}>
          <NavLink to="/coach">LinkedIn coach</NavLink>
          <NavLink to="/settings">Settings</NavLink>
          <div className="phone-who">
            <span className="avatar" aria-hidden>
              {name.trim().charAt(0).toUpperCase()}
            </span>
            <span className="muted">{name}</span>
            <button className="link" onClick={onSignOut}>
              Sign out
            </button>
          </div>
        </div>
      )}
      <div className="phone-tabs" onClick={(e) => (e.target as HTMLElement).closest('a') && setOpen(false)}>
        <NavLink to="/today">
          <Icon>
            <path d="M4 11 12 4l8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z" />
          </Icon>
          Today
        </NavLink>
        <NavLink to="/jobs">
          <Icon>
            <rect x="3" y="8" width="18" height="12" rx="2" />
            <path d="M9 8V6a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2M3 13h18" />
          </Icon>
          Jobs
        </NavLink>
        <NavLink to="/tracker">
          <Icon>
            <rect x="3" y="4" width="5" height="16" rx="1.5" />
            <rect x="9.5" y="4" width="5" height="11" rx="1.5" />
            <rect x="16" y="4" width="5" height="7" rx="1.5" />
          </Icon>
          Tracker
          {attention > 0 && (
            <span className={`badge ${urgent ? 'badge-bad' : ''}`}>
              {attention}
              <span className="sr-only"> need attention</span>
            </span>
          )}
        </NavLink>
        <NavLink to="/profile">
          <Icon>
            <circle cx="12" cy="8" r="4" />
            <path d="M4.5 20a7.5 7.5 0 0 1 15 0" />
          </Icon>
          Profile
        </NavLink>
        <button
          className={inMore || open ? 'active' : ''}
          aria-expanded={open}
          aria-controls="phone-more"
          onClick={() => setOpen(!open)}
        >
          <Icon>
            <path d="M5 7h14M5 12h14M5 17h14" />
          </Icon>
          More
        </button>
      </div>
    </nav>
  )
}
