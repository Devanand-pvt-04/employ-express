import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { api, send, UNAUTHORIZED_EVENT } from './api'
import type { User } from './api'

type AuthState = {
  user: User | null
  loading: boolean
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, displayName: string) => Promise<void>
  logout: () => Promise<void>
  setUser: (u: User) => void
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    api<User>('/api/auth/me')
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false))
    // Any request that finds the session gone signs the page out.
    const expired = () => setUser(null)
    window.addEventListener(UNAUTHORIZED_EVENT, expired)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, expired)
  }, [])

  const login = useCallback(async (email: string, password: string) => {
    setUser(await send<User>('POST', '/api/auth/login', { email, password }))
  }, [])

  const register = useCallback(async (email: string, password: string, displayName: string) => {
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone
    const u = await send<User>('POST', '/api/auth/register', {
      email,
      password,
      display_name: displayName,
    })
    // Default the account to the browser's timezone so digests arrive at local time.
    setUser(timezone ? await send<User>('PATCH', '/api/auth/me', { timezone }).catch(() => u) : u)
  }, [])

  const logout = useCallback(async () => {
    await send('POST', '/api/auth/logout')
    setUser(null)
  }, [])

  return (
    <AuthContext.Provider value={{ user, loading, login, register, logout, setUser }}>
      {children}
    </AuthContext.Provider>
  )
}

// oxlint-disable-next-line react/only-export-components
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth outside AuthProvider')
  return ctx
}
