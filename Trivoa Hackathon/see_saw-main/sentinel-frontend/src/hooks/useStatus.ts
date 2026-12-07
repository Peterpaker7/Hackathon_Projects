import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import type { ConnectionState, StatusResponse } from '../types/metrics'

const POLL_INTERVAL_MS = 5000
const RETRY_INTERVAL_MS = 3500
const DISCONNECT_THRESHOLD = 3

export function useStatus(enabled = true) {
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [connection, setConnection] = useState<ConnectionState>('connecting')
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const [error, setError] = useState<string | null>(null)
  const timer = useRef<number | null>(null)
  const consecutiveFailures = useRef(0)
  const hasConnected = useRef(false)
  const inFlight = useRef(false)

  const refresh = useCallback(async () => {
    if (!enabled || inFlight.current) return
    inFlight.current = true
    try {
      const response = await api.get<StatusResponse>('/status', { timeout: 25000 })
      consecutiveFailures.current = 0
      hasConnected.current = true
      setStatus(response.data)
      setConnection(response.data.status === 'starting' ? 'connecting' : 'connected')
      setLastUpdated(new Date())
      setError(null)
    } catch (cause) {
      consecutiveFailures.current += 1
      setError(cause instanceof Error ? cause.message : 'Unable to reach SeeSaw')
      // Render free-tier instances can take 20-50s to wake or have brief blips.
      // Only transition to disconnected after consecutive failures.
      if (consecutiveFailures.current >= DISCONNECT_THRESHOLD) {
        setConnection('disconnected')
      } else if (!hasConnected.current) {
        setConnection('connecting')
      }
    } finally {
      inFlight.current = false
    }
  }, [enabled])

  useEffect(() => {
    if (!enabled) return
    let cancelled = false

    const schedule = (delayMs: number) => {
      if (cancelled) return
      if (timer.current !== null) window.clearTimeout(timer.current)
      timer.current = window.setTimeout(() => void runPoll(), delayMs)
    }

    const runPoll = async () => {
      await refresh()
      const nextDelay = consecutiveFailures.current > 0 ? RETRY_INTERVAL_MS : POLL_INTERVAL_MS
      schedule(nextDelay)
    }

    const handleWake = () => {
      if (document.visibilityState === 'visible') {
        void refresh()
      }
    }

    void runPoll()
    window.addEventListener('online', handleWake)
    document.addEventListener('visibilitychange', handleWake)

    return () => {
      cancelled = true
      if (timer.current !== null) window.clearTimeout(timer.current)
      window.removeEventListener('online', handleWake)
      document.removeEventListener('visibilitychange', handleWake)
    }
  }, [enabled, refresh])

  return { status, connection, lastUpdated, error, refresh }
}
