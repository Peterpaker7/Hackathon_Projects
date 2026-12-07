import axios from 'axios'
import { Component, useCallback, useEffect, useState, type ErrorInfo, type ReactNode } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { LoaderCircle } from 'lucide-react'
import { AppShell } from './components/layout/AppShell'
import { useStatus } from './hooks/useStatus'
import { CodeStudioPage } from './pages/CodeStudioPage'
import { AuditLogs, Incidents, Investigator, Metrics, Recovery, Services, Settings } from './pages/DashboardPages'
import { DatabaseStudioPage } from './pages/DatabaseStudioPage'
import { HostingControlPage } from './pages/HostingControlPage'
import { LoginPage } from './pages/LoginPage'
import { Overview } from './pages/Overview'
import { SetupPage } from './pages/SetupPage'
import {
  clearAuthSession, getAuthToken, getAuthUsername, getCurrentUser, getSettings,
  setAuthSession, setUnauthorizedHandler,
} from './services/api'
import type { AuthSession, SentinelSettings } from './types/metrics'

class PageErrorBoundary extends Component<{ children: ReactNode }, { errorMessage: string | null }> {
  state = { errorMessage: null as string | null }

  static getDerivedStateFromError(error: Error) {
    return { errorMessage: error.message || 'An unexpected UI error occurred.' }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('SeeSaw UI render error:', error, info)
  }

  render() {
    if (this.state.errorMessage) {
      return (
        <div className="page-content">
          <div className="state-card error-state" role="alert">
            <span>Unable to render this view: {this.state.errorMessage}</span>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

function AuthenticatedApp({
  username,
  initialSettings,
  onSettingsUpdated,
  onSignOut,
}: {
  username: string
  initialSettings: SentinelSettings | null
  onSettingsUpdated: (updated: SentinelSettings) => void
  onSignOut: () => void
}) {
  const { status, connection, lastUpdated, error } = useStatus(true)
  const needsSetup = initialSettings ? initialSettings.setup_completed === false : false

  useEffect(() => {
    if (initialSettings !== null || connection !== 'connected') return
    let active = true
    getSettings()
      .then((loaded) => {
        if (active) onSettingsUpdated(loaded)
      })
      .catch(() => {
        // retry on next status change
      })
    return () => {
      active = false
    }
  }, [initialSettings, connection, onSettingsUpdated])

  return (
    <BrowserRouter>
      <Routes>
        <Route
          element={
            <AppShell
              lastUpdated={lastUpdated}
              targetName={status?.service_name ?? initialSettings?.service_name ?? 'target-app'}
              username={username}
              onSignOut={onSignOut}
            />
          }
        >
          <Route
            index
            element={
              needsSetup
                ? <Navigate to="/setup" replace />
                : <PageErrorBoundary><Overview status={status} connection={connection} error={error} /></PageErrorBoundary>
            }
          />
          <Route
            path="setup"
            element={
              initialSettings ? (
                <PageErrorBoundary>
                  <SetupPage settings={initialSettings} onSettingsUpdated={onSettingsUpdated} />
                </PageErrorBoundary>
              ) : (
                <div className="page-content"><div className="state-card"><LoaderCircle size={16} className="spinning" /> Loading setup…</div></div>
              )
            }
          />
          <Route path="code" element={<PageErrorBoundary><CodeStudioPage /></PageErrorBoundary>} />
          <Route path="database" element={<PageErrorBoundary><DatabaseStudioPage /></PageErrorBoundary>} />
          <Route path="hosting" element={<PageErrorBoundary><HostingControlPage /></PageErrorBoundary>} />
          <Route path="services" element={<PageErrorBoundary><Services /></PageErrorBoundary>} />
          <Route path="metrics" element={<PageErrorBoundary><Metrics /></PageErrorBoundary>} />
          <Route path="incidents" element={<PageErrorBoundary><Incidents /></PageErrorBoundary>} />
          <Route path="investigator" element={<PageErrorBoundary><Investigator /></PageErrorBoundary>} />
          <Route path="recovery" element={<PageErrorBoundary><Recovery /></PageErrorBoundary>} />
          <Route path="audit" element={<PageErrorBoundary><AuditLogs /></PageErrorBoundary>} />
          <Route path="settings" element={<PageErrorBoundary><Settings onSettingsUpdated={onSettingsUpdated} /></PageErrorBoundary>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}

function App() {
  const [username, setUsername] = useState<string | null>(() => (getAuthToken() ? (getAuthUsername() ?? 'operator') : null))
  const [checkingSession, setCheckingSession] = useState<boolean>(() => Boolean(getAuthToken()))
  const [initialSettings, setInitialSettings] = useState<SentinelSettings | null>(null)

  const handleSignOut = useCallback(() => {
    clearAuthSession()
    setUsername(null)
    setInitialSettings(null)
  }, [])

  useEffect(() => {
    setUnauthorizedHandler(handleSignOut)
    return () => setUnauthorizedHandler(null)
  }, [handleSignOut])

  useEffect(() => {
    const token = getAuthToken()
    if (!token) return
    let active = true
    Promise.all([getCurrentUser(), getSettings()])
      .then(([user, loadedSettings]) => {
        if (!active) return
        setUsername(user.username)
        setInitialSettings(loadedSettings)
      })
      .catch((cause) => {
        if (!active) return
        if (axios.isAxiosError(cause) && cause.response?.status === 401) {
          clearAuthSession()
          setUsername(null)
          setInitialSettings(null)
        }
      })
      .finally(() => {
        if (active) setCheckingSession(false)
      })
    return () => {
      active = false
    }
  }, [])

  const handleLoggedIn = async (session: AuthSession) => {
    setAuthSession(session.token, session.username)
    setUsername(session.username)
    try {
      const loaded = await getSettings()
      setInitialSettings(loaded)
    } catch {
      setInitialSettings(null)
    }
  }

  if (checkingSession) {
    return (
      <div className="auth-screen">
        <div className="auth-loading-stack">
          <div className="brand-mark auth-logo"><img src="/seesaw-logo.png" alt="SeeSaw logo" /></div>
          <div className="state-card"><LoaderCircle size={18} className="spinning" /> Verifying operator session…</div>
        </div>
      </div>
    )
  }

  if (!username) {
    return <LoginPage onLoggedIn={(session) => void handleLoggedIn(session)} />
  }

  return (
    <AuthenticatedApp
      username={username}
      initialSettings={initialSettings}
      onSettingsUpdated={setInitialSettings}
      onSignOut={handleSignOut}
    />
  )
}

export default App
