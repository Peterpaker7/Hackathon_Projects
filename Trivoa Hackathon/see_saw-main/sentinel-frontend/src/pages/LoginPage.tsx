import axios from 'axios'
import { useState, type FormEvent } from 'react'
import { LoaderCircle, Lock } from 'lucide-react'
import { API_BASE_URL, loginOperator } from '../services/api'
import type { AuthSession } from '../types/metrics'

interface LoginPageProps {
  onLoggedIn: (session: AuthSession) => void
}

export function LoginPage({ onLoggedIn }: LoginPageProps) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setError(null)
    setLoading(true)
    try {
      const session = await loginOperator(username.trim(), password)
      onLoggedIn(session)
    } catch (cause) {
      if (axios.isAxiosError(cause)) {
        const detail = (cause.response?.data as { detail?: unknown } | undefined)?.detail
        if (typeof detail === 'string' && detail.trim()) {
          setError(detail)
        } else if (!cause.response) {
          setError(`Cannot reach SeeSaw backend at ${API_BASE_URL}.`)
        } else {
          setError(cause.message)
        }
      } else {
        setError(cause instanceof Error ? cause.message : 'Sign-in failed')
      }
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="auth-screen">
      <div className="auth-card">
        <div className="auth-header">
          <div className="brand-mark auth-logo"><img src="/seesaw-logo.png" alt="SeeSaw logo" /></div>
          <div>
            <span className="eyebrow">Autonomous Operations</span>
            <h1>SeeSaw</h1>
          </div>
        </div>
        <p className="auth-subtitle">
          Sign in to configure your Render &amp; Vercel URLs, API credentials, autonomous healing rules, and live monitoring.
        </p>

        <form className="auth-form" onSubmit={(event) => void handleSubmit(event)}>
          <div className="field-group">
            <label htmlFor="login-username">Operator username</label>
            <input
              id="login-username"
              type="text"
              autoComplete="username"
              placeholder="Enter username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
            />
          </div>
          <div className="field-group">
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              placeholder="Enter password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </div>

          {error && <div className="data-error settings-feedback" role="alert">{error}</div>}

          <button className="action-button auth-submit" type="submit" disabled={loading}>
            {loading ? <LoaderCircle size={15} className="spinning" /> : <Lock size={15} />}
            {loading ? 'Signing in…' : 'Sign in to SeeSaw'}
          </button>
        </form>
      </div>
    </div>
  )
}
