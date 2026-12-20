import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import type { InstanceInfo } from '../api'
import { useAuth } from '../auth'

export default function Login() {
  const { login, register } = useAuth()
  const navigate = useNavigate()
  const [info, setInfo] = useState<InstanceInfo | null>(null)
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api<InstanceInfo>('/api/auth/instance')
      .then((i) => {
        setInfo(i)
        if (i.users === 0) setMode('register')
      })
      .catch(() => {})
  }, [])

  async function submit(e: FormEvent) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      if (mode === 'login') await login(email, password)
      else await register(email, password, name)
      navigate(mode === 'register' ? '/settings/connections' : '/today')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const first = info?.users === 0
  return (
    <div className="auth-page">
      <form className="card auth-card" onSubmit={submit}>
        <img src="/favicon.svg" alt="" width={40} height={40} className="auth-logo" />
        <h1>EmployExpress</h1>
        <p className="muted">
          {first
            ? 'Create the first account on this instance.'
            : mode === 'login'
              ? 'Sign in to your job search.'
              : 'Create your account.'}
        </p>
        {mode === 'register' && (
          <label>
            Name
            <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
          </label>
        )}
        <label>
          Email
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
          />
        </label>
        <label>
          Password
          <input
            type="password"
            required
            minLength={mode === 'register' ? 8 : undefined}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
          />
        </label>
        {error && <p className="error">{error}</p>}
        <button className="primary" disabled={busy}>
          {mode === 'login' ? 'Sign in' : 'Create account'}
        </button>
        {!first && (
          <p className="muted small">
            {mode === 'login' ? (
              info?.signup_open ? (
                <>
                  New here?{' '}
                  <button type="button" className="link" onClick={() => setMode('register')}>
                    Create an account
                  </button>{' '}
                  ({info.users} of {info.max_users} used)
                </>
              ) : (
                'This instance is full or sign-up is off.'
              )
            ) : (
              <>
                Have an account?{' '}
                <button type="button" className="link" onClick={() => setMode('login')}>
                  Sign in
                </button>
              </>
            )}
          </p>
        )}
      </form>
    </div>
  )
}
