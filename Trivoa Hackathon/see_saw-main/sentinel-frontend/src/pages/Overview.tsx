import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, Cpu, Database, Gauge, RadioTower, ShieldCheck, Siren, TimerReset } from 'lucide-react'
import { API_BASE_URL, getIncidents, getLogs } from '../services/api'
import type { Incident, LogEntry, RecentLogs, StatusResponse } from '../types/metrics'

interface OverviewProps {
  status: StatusResponse | null
  connection: 'connecting' | 'connected' | 'disconnected'
  error: string | null
}

function MetricCard({ label, value, unit, icon: Icon, tone = 'normal' }: {
  label: string
  value: string
  unit?: string
  icon: typeof Cpu
  tone?: 'normal' | 'good' | 'warning'
}) {
  return <article className="metric-card">
    <div className="metric-head"><span>{label}</span><Icon size={16} /></div>
    <div className="metric-value"><strong>{value}</strong>{unit && <span>{unit}</span>}</div>
    <div className="metric-foot"><span className={`status-dot ${tone}`} /><span>{tone === 'good' ? 'Nominal' : tone === 'warning' ? 'Degraded' : 'Live status'}</span></div>
  </article>
}

function formatTime(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function formatLogDetail(detail: unknown) {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') return JSON.stringify(detail) ?? ''
  return ''
}

function logLabel(entry: LogEntry) {
  const response = entry.status ? `HTTP ${entry.status}` : entry.event_type
  return [entry.method, entry.endpoint, response].filter(Boolean).join(' · ') || formatLogDetail(entry.detail) || entry.kind || 'Target app event'
}

function formatLogSubline(entry: LogEntry) {
  if (entry.error) return entry.error
  const parts: string[] = []
  if (typeof entry.latency_ms === 'number') parts.push(`${entry.latency_ms.toFixed(1)} ms`)
  if (entry.request_id) parts.push(`#${entry.request_id.slice(0, 8)}`)
  if (entry.kind) parts.push(entry.kind)
  return parts.join(' · ') || 'Target app request'
}

export function Overview({ status, connection, error }: OverviewProps) {
  const [incidents, setIncidents] = useState<Incident[]>([])
  const [logs, setLogs] = useState<RecentLogs | null>(null)
  const [dataError, setDataError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    let timer: number | undefined

    const refresh = async () => {
      try {
        const [incidentData, logData] = await Promise.all([getIncidents(5), getLogs(5)])
        if (!cancelled) {
          setIncidents(incidentData)
          setLogs(logData)
          setDataError(logData.error ?? null)
        }
      } catch (cause) {
        if (!cancelled) setDataError(cause instanceof Error ? cause.message : 'Unable to load dashboard activity')
      } finally {
        if (!cancelled) {
          timer = window.setTimeout(() => void refresh(), 15000)
        }
      }
    }

    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        if (timer !== undefined) window.clearTimeout(timer)
        void refresh()
      }
    }

    void refresh()
    document.addEventListener('visibilitychange', handleVisibility)
    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', handleVisibility)
    }
  }, [])

  const cpu = status?.cpu_percent
  const memory = status?.memory_mb
  const latency = status?.p95_latency_ms
  const healthTone = status?.is_healthy && !status.monitoring_error ? 'good' : 'warning'
  const serviceLabel = status?.monitoring_error ? 'Setup required' : status ? (status.is_healthy ? 'Healthy' : 'Degraded') : '-'
  const recentLogs = logs?.items ?? logs?.requests ?? logs?.events ?? []
  const targets = status?.targets ?? []

  return <div className="page-content">
    {connection === 'disconnected' && <section className="disconnect-banner" role="alert">
      <div><strong>Backend disconnected</strong><p>{error || 'Unable to reach SeeSaw'} — verify FastAPI is running at {API_BASE_URL}.</p></div>
      <button type="button" onClick={() => window.location.reload()}>Retry connection</button>
    </section>}
    {connection === 'connecting' && <section className="info-banner"><span className="status-dot connecting" /><span>Waiting for SeeSaw to return its first monitoring sample.</span></section>}
    {dataError && connection === 'connected' && <section className="data-error" role="status">{dataError}</section>}

    <section className="metric-grid" aria-label="System health summary">
      <MetricCard label="Service Status" value={serviceLabel} icon={ShieldCheck} tone={healthTone} />
      <MetricCard label="CPU Usage" value={cpu == null ? '-' : cpu.toFixed(1)} unit="%" icon={Cpu} tone={cpu != null && cpu > 80 ? 'warning' : 'good'} />
      <MetricCard label="Memory Usage" value={memory == null ? '-' : memory.toFixed(1)} unit="MB" icon={Database} tone="good" />
      <MetricCard label="P95 Latency" value={latency == null ? '-' : latency.toFixed(1)} unit="ms" icon={TimerReset} tone={latency != null && latency > 500 ? 'warning' : 'good'} />
    </section>

    {targets.length > 0 && <section className="targets-strip" aria-label="Configured targets">
      <div className="targets-strip-list">
        {targets.map((target) => {
          const liveMs = target.p95_latency_ms ?? target.monitoring_latency_ms
          return (
            <Link className="target-chip" key={target.service_name ?? target.target_url} to="/services">
              <span className={`status-dot ${target.is_healthy ? 'good' : 'warning'}`} />
              <strong>{target.service_name}</strong>
              <span>{target.target_type?.toUpperCase() ?? 'API'}{liveMs != null ? ` · ${liveMs.toFixed(0)} ms` : ''}</span>
            </Link>
          )
        })}
      </div>
      <Link className="text-button" to="/settings">Configure URLs & thresholds</Link>
    </section>}

    <section className="workflow-panel">
      <div className="section-heading"><div><span className="eyebrow">Response pipeline</span><h2>SeeSaw workflow</h2></div><span className="live-badge"><RadioTower size={13} /> Live</span></div>
      <div className="workflow">
        {[
          ['Target app', 'Health + metrics', Activity], ['Collection', 'Every 5 seconds', Gauge], ['Detection', 'Threshold analysis', Siren],
          ['Investigation', 'Live evidence; AI optional', ShieldCheck], ['Approval', 'Human control', ShieldCheck], ['Recovery', 'Approve & verify', Activity],
        ].map(([label, detail, Icon]) => {
          const WorkflowIcon = Icon as typeof Activity
          return <div className="workflow-step" key={String(label)}>
            <div className="workflow-icon"><WorkflowIcon size={17} /></div>
            <div><strong>{String(label)}</strong><span>{String(detail)}</span></div>
          </div>
        })}
      </div>
    </section>

    <section className="overview-grid">
      <article className="panel incident-panel">
        <div className="panel-header"><div><span className="eyebrow">Incident command</span><h2>Recent incidents</h2></div><Link className="text-button" to="/incidents">View all</Link></div>
        {incidents.length ? <div className="overview-list">{incidents.map((incident) => (
          <Link className="overview-row" key={incident.id} to={`/investigator?incident_id=${encodeURIComponent(incident.id)}`}>
            <span className={`severity-pill ${incident.severity.toLowerCase()}`}>{incident.severity}</span>
            <span className="overview-row-copy">
              <strong>{incident.incident_type.replaceAll('_', ' ')}</strong>
              <span>{incident.service_name} · {incident.status} — {incident.description}</span>
            </span>
            <time>{formatTime(incident.created_at)}</time>
          </Link>
        ))}</div> : <div className="incident-empty">
          <div className="empty-icon"><Siren size={18} /></div>
          <div><strong>No incidents recorded</strong><span>{status?.monitoring_error || (connection === 'connected' ? 'SeeSaw is monitoring; an incident will appear here when thresholds are crossed.' : 'Incident data is unavailable until the backend reconnects.')}</span></div>
        </div>}
      </article>

      <article className="panel activity-panel">
        <div className="panel-header"><div><span className="eyebrow">Target app stream</span><h2>Recent logs</h2></div><Link className="text-button" to="/audit">View logs</Link></div>
        {recentLogs.length ? <div className="overview-activity-list">{recentLogs.slice(0, 5).map((entry, index) => (
          <div className="activity-item" key={entry.request_id ?? `${entry.ts}-${index}`}>
            <span className={`activity-dot ${entry.error ? 'warning' : ''}`} />
            <div><strong>{logLabel(entry)}</strong><span>{formatLogSubline(entry)}</span></div>
            <time>{formatTime(entry.ts)}</time>
          </div>
        ))}</div> : <div className="activity-empty">{dataError ? 'Target app logs could not be loaded.' : 'No recent target app logs.'}</div>}
      </article>
    </section>
  </div>
}
