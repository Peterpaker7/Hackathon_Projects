import axios from 'axios'
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Activity, AlertTriangle, Bot, Boxes, ChartNoAxesCombined, Check, CircleAlert,
  ClipboardList, Clock3, ExternalLink, KeyRound, LoaderCircle, Plug, Plus, RefreshCw,
  Save, Search, Settings as SettingsIcon, ShieldCheck, Siren, TerminalSquare, Trash2,
} from 'lucide-react'
import {
  approveRecovery, deleteMcpServer, discoverMcpTools, getAudit, getIncidents,
  getInvestigations, getLogs, getMetrics, getRecovery, getServices, getSettings,
  investigateIncident, runEnvAudit, summarizeErrorLogs, updateHealingPolicy,
  updateThresholds, upsertMcpServer,
} from '../services/api'
import type {
  ActionMode, EnvAuditResult, ErrorLogsSummaryResult, HealingPolicy, HealingSuggestionItem,
  IntegrationsPublic, Investigation, InvestigationRunResult, LogEntry, McpDiscoveryResult,
  McpServerConfig, MetricRecord, RecentLogs, RecoveryItem, SentinelSettings, SentinelThresholds,
} from '../types/metrics'

const MetricsHistoryChart = lazy(() => import('./MetricsHistoryChart'))

function usePolling<T>(load: () => Promise<T>, interval = 15000) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const mountedRef = useRef(true)

  const refresh = useCallback(async () => {
    try {
      const result = await load()
      if (!mountedRef.current) return
      setData(result)
      setError(null)
    } catch (cause) {
      if (!mountedRef.current) return
      setError(cause instanceof Error ? cause.message : 'Unable to load data')
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [load])

  useEffect(() => {
    mountedRef.current = true
    let cancelled = false
    let timer: number | undefined

    const runCycle = async () => {
      try {
        const result = await load()
        if (!cancelled) {
          setData(result)
          setError(null)
        }
      } catch (cause) {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : 'Unable to load data')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
          if (interval) {
            timer = window.setTimeout(() => void runCycle(), interval)
          }
        }
      }
    }

    void runCycle()
    return () => {
      mountedRef.current = false
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [interval, load])

  return { data, loading, error, refresh }
}

function PageHeader({ eyebrow, title, description, onRefresh, refreshing }: {
  eyebrow: string
  title: string
  description: string
  onRefresh?: () => void
  refreshing?: boolean
}) {
  return <div className="page-title-row">
    <div><span className="eyebrow">{eyebrow}</span><h2>{title}</h2><p>{description}</p></div>
    {onRefresh && <button className="action-button secondary" type="button" onClick={onRefresh} disabled={refreshing}>
      <RefreshCw size={14} className={refreshing ? 'spinning' : ''} /> Refresh
    </button>}
  </div>
}

function DataState({ loading, error, empty, emptyText }: {
  loading: boolean
  error: string | null
  empty: boolean
  emptyText: string
}) {
  if (loading) return <div className="state-card"><LoaderCircle className="spinning" size={18} /> Loading live data…</div>
  if (error) return <div className="state-card error-state" role="alert"><CircleAlert size={18} /><span>{error}</span></div>
  if (empty) return <div className="state-card"><Activity size={18} /><span>{emptyText}</span></div>
  return null
}

function formatTime(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function formatLogDetail(detail: unknown) {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') return JSON.stringify(detail) ?? ''
  return ''
}

function getLogRows(data: RecentLogs | null): LogEntry[] {
  return data?.items ?? data?.requests ?? data?.events ?? []
}

function severityClass(value: string) {
  return `severity-pill ${value.toLowerCase()}`
}

function extractErrorMessage(cause: unknown, fallback: string) {
  if (axios.isAxiosError(cause)) {
    const detail = (cause.response?.data as { detail?: unknown } | undefined)?.detail
    if (typeof detail === 'string' && detail.trim()) return detail
  }
  return cause instanceof Error ? cause.message : fallback
}

export function Services() {
  const load = useCallback(() => getServices(), [])
  const { data, loading, error, refresh } = usePolling(load, 15000)
  const services = data ?? []

  return <div className="page-content">
    <PageHeader eyebrow="Services" title="Service inventory" description="Live health checks and the latest collected metrics for monitored Render and Vercel targets." onRefresh={() => void refresh()} refreshing={loading} />
    <div className="summary-strip">
      <span><strong>{services.length}</strong> monitored target{services.length === 1 ? '' : 's'}</span>
      <Link className="table-link" to="/settings">Add or edit target URLs <ExternalLink size={13} /></Link>
    </div>
    <DataState loading={loading} error={error} empty={!services.length} emptyText="No monitored targets are configured. Add a Render or Vercel URL in Settings." />
    <div className="service-grid">{services.map((service) => {
      const isWeb = service.target_type === 'web' || service.metrics.target_type === 'web'
      return <article className="panel service-card" key={service.id ?? service.service_name}>
        <div className="panel-header">
          <div className="service-title">
            <span className={`status-dot ${service.status === 'healthy' ? 'good' : 'disconnected'}`} />
            <div>
              <span className="eyebrow">{isWeb ? 'Web frontend (Vercel / HTTP)' : 'API target (Render / Metrics)'}</span>
              <h3>{service.service_name}</h3>
            </div>
          </div>
          <span className={`state-badge ${service.status}`}>{service.status}</span>
        </div>
        {isWeb ? <div className="service-metrics">
          <div><span>HTTP status</span><strong>{service.health.http_status ?? service.metrics.http_status ?? '—'}</strong></div>
          <div><span>Response latency</span><strong>{service.metrics.monitoring_latency_ms == null ? '—' : `${service.metrics.monitoring_latency_ms.toFixed(1)} ms`}</strong></div>
          <div><span>Check mode</span><strong>HTTP GET</strong></div>
        </div> : <div className="service-metrics">
          <div><span>CPU</span><strong>{service.metrics.cpu_percent == null ? '—' : `${service.metrics.cpu_percent.toFixed(1)}%`}</strong></div>
          <div><span>Memory</span><strong>{service.metrics.memory_mb == null ? '—' : `${service.metrics.memory_mb.toFixed(1)} MB`}</strong></div>
          <div><span>P95 latency</span><strong>{service.metrics.p95_latency_ms == null ? '—' : `${service.metrics.p95_latency_ms.toFixed(1)} ms`}</strong></div>
        </div>}
        <div className="service-health">
          <strong>{service.url ?? 'Health endpoint'}</strong>
          <span>{service.health.error ?? service.health.response ?? `HTTP ${service.health.http_status ?? '—'}`}</span>
        </div>
        <div className="panel-foot">Last sample: {formatTime(service.metrics.collected_at ?? service.checked_at)}</div>
      </article>
    })}</div>
  </div>
}

export function Metrics() {
  const [selectedService, setSelectedService] = useState<string>('')
  const load = useCallback(() => getMetrics(150, selectedService || undefined), [selectedService])
  const servicesLoad = useCallback(() => getServices(), [])
  const { data, loading, error, refresh } = usePolling(load, 15000)
  const { data: servicesData } = usePolling(servicesLoad, 30000)
  const records = data ?? []
  const serviceOptions = Array.from(
    new Set([
      ...(servicesData ?? []).map((item) => item.service_name),
      ...records.map((item) => item.service_name),
    ]),
  ).filter(Boolean)

  const targetTypeMap = new Map((servicesData ?? []).map((item) => [item.service_name, item.target_type]))
  const isVercelRecord = (record: MetricRecord) => {
    const kind = record.target_type ?? targetTypeMap.get(record.service_name)
    if (kind === 'web') return true
    if (kind === 'api') return false
    const host = (record.service_name || '').toLowerCase()
    return host.includes('vercel') || (record.cpu_percent == null && record.memory_mb == null && record.p95_latency_ms == null)
  }

  const renderRecords = records.filter((record) => !isVercelRecord(record))
  const vercelRecords = records.filter((record) => isVercelRecord(record))
  const latestRender = renderRecords[0]
  const latestVercel = vercelRecords[0]

  const chartData = [...records].reverse().map((record) => {
    const parsed = new Date(record.recorded_at)
    return {
      ...record,
      time: Number.isNaN(parsed.getTime())
        ? record.recorded_at
        : parsed.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    }
  })

  return <div className="page-content">
    <PageHeader eyebrow="Metrics" title="Metrics history" description="Persisted monitoring samples segregated vertically by Render backend and Vercel frontend." onRefresh={() => void refresh()} refreshing={loading} />
    {serviceOptions.length > 1 && <div className="summary-strip">
      <label htmlFor="metrics-service-filter">Target filter:</label>
      <select id="metrics-service-filter" className="inline-select" value={selectedService} onChange={(event) => setSelectedService(event.target.value)}>
        <option value="">All monitored targets</option>
        {serviceOptions.map((name) => <option key={name} value={name}>{name}</option>)}
      </select>
    </div>}
    <DataState loading={loading} error={error} empty={!records.length} emptyText="No metric samples are available. Configure a target URL in Settings and confirm it is reachable." />
    {!!records.length && <>
      {records.every((record) => record.cpu_percent == null && record.memory_mb == null && record.p95_latency_ms == null && record.monitoring_latency_ms == null) && <div className="data-error">The collector has no target metric values yet. Configure a target URL in Settings and confirm it is reachable.</div>}
      <section className="metric-grid compact-grid">
        <article className="metric-card">
          <div className="metric-head"><span>Render / API samples</span><ChartNoAxesCombined size={16} /></div>
          <div className="metric-value"><strong>{renderRecords.length}</strong><span>of {records.length}</span></div>
          <div className="metric-foot"><span className={`status-dot ${latestRender ? (latestRender.is_healthy ? 'good' : 'warning') : 'normal'}`} /><span>{latestRender?.service_name ?? 'No Render target'}</span></div>
        </article>
        <article className="metric-card">
          <div className="metric-head"><span>Latest Render CPU</span><Activity size={16} /></div>
          <div className="metric-value"><strong>{latestRender?.cpu_percent?.toFixed(1) ?? '—'}</strong><span>%</span></div>
          <div className="metric-foot"><span className={`status-dot ${latestRender?.cpu_percent != null && latestRender.cpu_percent > 85 ? 'warning' : latestRender ? 'good' : 'normal'}`} /><span>{latestRender ? formatTime(latestRender.recorded_at) : 'No sample'}</span></div>
        </article>
        <article className="metric-card">
          <div className="metric-head"><span>Latest Render memory</span><Boxes size={16} /></div>
          <div className="metric-value"><strong>{latestRender?.memory_mb?.toFixed(1) ?? '—'}</strong><span>MB</span></div>
          <div className="metric-foot"><span className={`status-dot ${latestRender?.p95_latency_ms != null && latestRender.p95_latency_ms > 1000 ? 'warning' : latestRender ? 'good' : 'normal'}`} /><span>P95: {latestRender?.p95_latency_ms?.toFixed(1) ?? '—'} ms</span></div>
        </article>
        <article className="metric-card">
          <div className="metric-head"><span>Latest Vercel latency</span><Clock3 size={16} /></div>
          <div className="metric-value"><strong>{latestVercel?.monitoring_latency_ms?.toFixed(1) ?? '—'}</strong><span>ms</span></div>
          <div className="metric-foot"><span className={`status-dot ${latestVercel ? (latestVercel.is_healthy ? 'good' : 'warning') : 'normal'}`} /><span>{latestVercel?.service_name ?? 'No Vercel target'}</span></div>
        </article>
      </section>
      <section className="panel chart-panel">
        <div className="panel-header"><div><span className="eyebrow">Historical samples</span><h3>CPU, memory and latency</h3></div><span className="chart-caption">Most recent {records.length} samples</span></div>
        <Suspense fallback={<div className="state-card">Loading chart…</div>}>
          <MetricsHistoryChart data={chartData} />
        </Suspense>
      </section>

      <div className="platforms-vertical-split">
        <section className="panel table-panel platform-pane">
          <div className="panel-header">
            <div>
              <span className="eyebrow">Render · API Backend</span>
              <h3>{latestRender?.service_name || 'Render samples'}</h3>
            </div>
            <span className="state-badge">{renderRecords.length} samples</span>
          </div>
          {renderRecords.length ? (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr><th>Recorded</th><th>Health</th><th>CPU</th><th>Memory</th><th>P95 latency</th><th>Probe</th></tr>
                </thead>
                <tbody>
                  {renderRecords.slice(0, 30).map((record) => (
                    <tr key={record.id}>
                      <td>{formatTime(record.recorded_at)}</td>
                      <td><span className={`state-badge ${record.is_healthy ? 'healthy' : 'unhealthy'}`}>{record.is_healthy ? 'Healthy' : 'Unhealthy'}</span></td>
                      <td>{record.cpu_percent == null ? '—' : `${record.cpu_percent.toFixed(2)}%`}</td>
                      <td>{record.memory_mb == null ? '—' : `${record.memory_mb.toFixed(2)} MB`}</td>
                      <td>{record.p95_latency_ms == null ? '—' : `${record.p95_latency_ms.toFixed(2)} ms`}</td>
                      <td>{record.monitoring_latency_ms == null ? '—' : `${record.monitoring_latency_ms.toFixed(2)} ms`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="state-card"><Activity size={16} /><span>No Render backend samples in current filter.</span></div>
          )}
        </section>

        <section className="panel table-panel platform-pane">
          <div className="panel-header">
            <div>
              <span className="eyebrow">Vercel · Web Frontend</span>
              <h3>{latestVercel?.service_name || 'Vercel samples'}</h3>
            </div>
            <span className="state-badge">{vercelRecords.length} samples</span>
          </div>
          {vercelRecords.length ? (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr><th>Recorded</th><th>Service</th><th>Health</th><th>Response latency</th></tr>
                </thead>
                <tbody>
                  {vercelRecords.slice(0, 30).map((record) => (
                    <tr key={record.id}>
                      <td>{formatTime(record.recorded_at)}</td>
                      <td>{record.service_name}</td>
                      <td><span className={`state-badge ${record.is_healthy ? 'healthy' : 'unhealthy'}`}>{record.is_healthy ? 'Healthy' : 'Unhealthy'}</span></td>
                      <td>{record.monitoring_latency_ms == null ? '—' : `${record.monitoring_latency_ms.toFixed(2)} ms`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="state-card"><Activity size={16} /><span>No Vercel frontend samples in current filter.</span></div>
          )}
        </section>
      </div>
    </>}
  </div>
}

export function Incidents() {
  const [statusFilter, setStatusFilter] = useState<'all' | 'open' | 'resolved'>('all')
  const load = useCallback(() => getIncidents(200), [])
  const { data, loading, error, refresh } = usePolling(load, 10000)
  const incidents = data ?? []
  const active = incidents.filter((incident) => incident.status === 'open')
  const visibleIncidents = statusFilter === 'all'
    ? incidents
    : incidents.filter((incident) => incident.status === statusFilter)

  return <div className="page-content">
    <PageHeader eyebrow="Incident command" title="Incident management" description="Automatically detected incidents with status, severity and an evidence-backed investigation workflow." onRefresh={() => void refresh()} refreshing={loading} />
    <div className="summary-strip summary-strip-split">
      <div className="summary-strip-metrics">
        <span><strong>{active.length}</strong> active</span>
        <span><strong>{incidents.length}</strong> total records</span>
        <span>Detection monitors health, CPU and P95 latency.</span>
      </div>
      {incidents.length > 0 && (
        <div className="segmented-toggle" role="group" aria-label="Filter incidents by status">
          {(['all', 'open', 'resolved'] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              className={statusFilter === tab ? 'active' : ''}
              onClick={() => setStatusFilter(tab)}
            >
              {tab === 'all' ? 'All' : tab === 'open' ? `Open (${active.length})` : `Resolved (${incidents.length - active.length})`}
            </button>
          ))}
        </div>
      )}
    </div>
    <DataState loading={loading} error={error} empty={!visibleIncidents.length} emptyText={incidents.length ? `No ${statusFilter} incidents in current view.` : 'No incidents have been recorded. SeeSaw is collecting metrics and opens incidents when configured thresholds are crossed.'} />
    {!!visibleIncidents.length && <section className="panel table-panel">
      <div className="table-scroll"><table className="data-table"><thead><tr><th>Severity</th><th>Incident</th><th>Service</th><th>Status</th><th>Created</th><th>Action</th></tr></thead>
        <tbody>{visibleIncidents.map((incident) => <tr key={incident.id}>
          <td><span className={severityClass(incident.severity)}>{incident.severity}</span></td>
          <td><strong>{incident.incident_type.replaceAll('_', ' ')}</strong><span className="table-secondary">{incident.description}</span></td>
          <td>{incident.service_name}</td><td><span className={`state-badge ${incident.status}`}>{incident.status}</span></td><td>{formatTime(incident.created_at)}</td>
          <td><Link className="table-link" to={`/investigator?incident_id=${encodeURIComponent(incident.id)}`}>Investigate <ExternalLink size={13} /></Link></td>
        </tr>)}</tbody>
      </table></div>
    </section>}
  </div>
}

function HealingSuggestionsGrid({
  suggestions,
}: {
  suggestions?: { short_term?: HealingSuggestionItem[]; long_term?: HealingSuggestionItem[] }
}) {
  const shortTerm = suggestions?.short_term ?? []
  const longTerm = suggestions?.long_term ?? []
  if (!shortTerm.length && !longTerm.length) return null

  const renderColumn = (
    title: string,
    subtitle: string,
    items: HealingSuggestionItem[],
    toneClass: 'short-term' | 'long-term',
  ) => (
    <div className={`solution-column ${toneClass}`}>
      <div className="solution-column-head">
        <div>
          <span className="eyebrow">{subtitle}</span>
          <h5>{title}</h5>
        </div>
        <span className="state-badge">{items.length}</span>
      </div>
      {items.length ? (
        <div className="solution-list">
          {items.map((item, idx) => (
            <article key={`${toneClass}-${idx}-${item.title}`} className="solution-item">
              <div className="solution-item-head">
                <strong>{item.title}</strong>
                {item.risk && <span className={`severity-pill ${item.risk}`}>{item.risk} risk</span>}
              </div>
              <p>{item.description}</p>
              <div className="solution-item-foot">
                <code>{item.action}</code>
                {item.impact && <span>{item.impact}</span>}
              </div>
            </article>
          ))}
        </div>
      ) : (
        <div className="muted-tag">No {title.toLowerCase()} generated yet.</div>
      )}
    </div>
  )

  return (
    <div className="evidence-list">
      <h4>Healing suggestions (Short-Term vs Long-Term)</h4>
      <div className="solutions-split-grid">
        {renderColumn('Short-Term Solutions', 'Immediate mitigation', shortTerm, 'short-term')}
        {renderColumn('Long-Term Solutions', 'Permanent root-cause fix', longTerm, 'long-term')}
      </div>
    </div>
  )
}

export function Investigator() {
  const [searchParams] = useSearchParams()
  const [selectedOverride, setSelectedOverride] = useState<string | null>(null)
  const [run, setRun] = useState<InvestigationRunResult | null>(null)
  const [runError, setRunError] = useState<string | null>(null)
  const [running, setRunning] = useState(false)
  const incidentsLoad = useCallback(() => getIncidents(200), [])
  const { data: incidentsData, loading, error, refresh } = usePolling(incidentsLoad, 15000)
  const incidents = incidentsData ?? []
  const preferredId = selectedOverride ?? searchParams.get('incident_id')
  const selectedId = incidents.some((incident) => incident.id === preferredId)
    ? preferredId ?? ''
    : incidents[0]?.id ?? ''
  const selected = incidents.find((incident) => incident.id === selectedId)
  const investigationsLoad = useCallback(() => selectedId ? getInvestigations(selectedId) : Promise.resolve([] as Investigation[]), [selectedId])
  const { data: investigationsData, loading: investigationsLoading, refresh: refreshInvestigations } = usePolling(investigationsLoad, 15000)
  const investigations = (investigationsData ?? []).filter((item) => item.incident_id === selectedId)
  const latestSaved = investigations[0]

  const runInvestigation = async () => {
    if (!selectedId) return
    setRunning(true)
    setRunError(null)
    try {
      const result = await investigateIncident(selectedId)
      setRun(result)
      await refreshInvestigations()
    } catch (cause) {
      setRunError(cause instanceof Error ? cause.message : 'Investigation failed')
    } finally {
      setRunning(false)
    }
  }

  const currentRun = run?.incident_id === selectedId ? run : null
  const report = currentRun?.investigation ?? latestSaved?.report
  const decision = currentRun?.decision ?? report?.decision

  return <div className="page-content">
    <PageHeader eyebrow="AI Investigator" title="Incident investigation" description="Run an evidence-first investigation using real target logs, health checks and historical metrics." onRefresh={() => void refresh()} refreshing={loading} />
    {error && <DataState loading={false} error={error} empty={false} emptyText="" />}
    {!loading && !error && !incidents.length && <div className="state-card"><Siren size={18} /><span>No incidents are available to investigate. The service is currently below its alert thresholds.</span><Link className="table-link" to="/incidents">View incidents</Link></div>}
    {!!incidents.length && <section className="panel investigator-panel">
      <div className="investigator-controls">
        <label htmlFor="incident-select"><Search size={15} /> Select incident</label>
        <select id="incident-select" value={selectedId} onChange={(event) => { setSelectedOverride(event.target.value); setRun(null); setRunError(null) }}>
          {incidents.map((incident) => <option key={incident.id} value={incident.id}>{incident.severity.toUpperCase()} · {incident.incident_type.replaceAll('_', ' ')} · {formatTime(incident.created_at)}</option>)}
        </select>
        <button className="action-button" type="button" onClick={() => void runInvestigation()} disabled={!selectedId || running}>
          {running ? <LoaderCircle size={15} className="spinning" /> : <TerminalSquare size={15} />} {running ? 'Investigating…' : 'Run investigation'}
        </button>
      </div>
      {selected && <div className="incident-context"><span className={severityClass(selected.severity)}>{selected.severity}</span><strong>{selected.description}</strong><span>{selected.service_name} · {selected.status} · {formatTime(selected.created_at)}</span></div>}
      {runError && <div className="data-error" role="alert">{runError}</div>}
      {investigationsLoading && !report && selectedId ? (
        <div className="state-card"><LoaderCircle size={18} className="spinning" /><span>Loading investigation details…</span></div>
      ) : report ? <div className="investigation-result">
        <div className="result-header">
          <div className="result-header-main">
            <span className="eyebrow">{currentRun ? 'Latest investigation' : 'Saved investigation'}</span>
            <h3>{report.summary || latestSaved?.summary || 'Investigation report'}</h3>
            {!!report.tools_used?.length && (
              <div className="tools-used-strip">
                <span>Tools checked:</span>
                {report.tools_used.map((tool, i) => (
                  <code key={`${tool}-${i}`} className="tool-chip">{tool}</code>
                ))}
              </div>
            )}
          </div>
          <div className="result-header-badges">
            {report.severity && <span className={severityClass(report.severity)}>{report.severity}</span>}
            {typeof report.confidence === 'number' && (
              <span className="status-pill tone-healthy">{Math.round(report.confidence * 100)}% confidence</span>
            )}
            <span className="state-badge">{currentRun ? 'Completed' : report.model_used || latestSaved?.model_used || 'Saved'}</span>
          </div>
        </div>

        <div className="details-grid">
          <article className="detail-card">
            <div className="detail-card-head">
              <span className="eyebrow">Root cause</span>
            </div>
            <p className="detail-prose">{report.root_cause || latestSaved?.root_cause || 'No root cause was provided.'}</p>
          </article>

          <article className="detail-card">
            <div className="detail-card-head">
              <span className="eyebrow">Recommended action</span>
              <span className="status-pill tone-info">{report.recommended_action?.action ?? 'none'}</span>
            </div>
            <p className="detail-prose">{report.recommended_action?.reason ?? 'No recommendation detail.'}</p>
            <div className="detail-badges">
              <span className={`status-pill ${report.recommended_action?.risk === 'high' ? 'tone-critical' : report.recommended_action?.risk === 'medium' ? 'tone-warning' : 'tone-muted'}`}>
                Risk: {report.recommended_action?.risk ?? 'unknown'}
              </span>
              <span className="status-pill tone-muted">
                Approval: {report.recommended_action?.requires_approval ? 'Required' : 'Auto'}
              </span>
            </div>
            {report.recommended_action?.env_patch?.key && (
              <div className="action-params-box">
                <span className="eyebrow">Env patch target</span>
                <div>
                  <code>{report.recommended_action.env_patch.key}</code>
                  {report.recommended_action.env_patch.value !== undefined && (
                    <span> = <code>{String(report.recommended_action.env_patch.value)}</code></span>
                  )}
                </div>
              </div>
            )}
            {report.recommended_action?.fix_patch?.title && (
              <div className="action-params-box">
                <span className="eyebrow">PR fix patch</span>
                <div>{report.recommended_action.fix_patch.title}</div>
              </div>
            )}
            {report.recommended_action?.mcp_params?.tool && (
              <div className="action-params-box">
                <span className="eyebrow">MCP action</span>
                <div><code>{report.recommended_action.mcp_params.server}/{report.recommended_action.mcp_params.tool}</code></div>
              </div>
            )}
          </article>
        </div>

        {decision && <div className="decision-note"><ShieldCheck size={16} /><span>{decision.reason || decision.status || 'Recommendation evaluated'}{!report.recovery_execution && decision.requires_approval ? ' Human approval is required before execution.' : ''}</span></div>}
        <HealingSuggestionsGrid suggestions={report.healing_suggestions} />
        {report.recovery_execution && <div className={`recovery-outcome ${report.recovery_execution.success ? 'ok' : 'fail'}`}>
          <strong>{report.recovery_execution.auto_executed ? 'Auto-healed by SeeSaw AI' : (report.recovery_execution.success ? 'Approved recovery executed' : 'Recovery execution failed')}</strong>
          <span>
            {report.recovery_execution.error
              || (report.recovery_verification?.reason || `Action '${report.recovery_execution.action}' completed at ${formatTime(report.recovery_execution.executed_at)}`)}
          </span>
          {report.recovery_execution.pr_url && <a className="table-link" href={report.recovery_execution.pr_url} target="_blank" rel="noreferrer">Open GitHub Pull Request <ExternalLink size={13} /></a>}
        </div>}

        {!!report.evidence?.length && (
          <div className="evidence-list">
            <h4>Observed evidence ({report.evidence.length})</h4>
            <div className="evidence-grid">
              {report.evidence.map((item, index) => (
                <article key={`${item.source}-${index}`}>
                  <strong>{item.source}</strong>
                  <p>{item.observation}</p>
                  {item.relevance && <small>{item.relevance}</small>}
                </article>
              ))}
            </div>
          </div>
        )}

        {!!report.hypotheses?.length && (
          <div className="evidence-list">
            <h4>Hypotheses ({report.hypotheses.length})</h4>
            <ul className="hypotheses-list">
              {report.hypotheses.map((item, idx) => (
                <li key={`${idx}-${item}`}>{item}</li>
              ))}
            </ul>
          </div>
        )}

        {!!report.limitations?.length && (
          <div className={report.limitations.some((l) => l.includes('Could not parse')) ? 'data-error settings-feedback' : 'limitations-note'}>
            <AlertTriangle size={15} />
            <div>
              <strong>Limitations &amp; Caveats:</strong>{' '}
              <span>{report.limitations.join(' · ')}</span>
            </div>
          </div>
        )}
      </div> : <div className="state-card"><Activity size={18} /><span>{investigations.length ? 'No saved report for this incident yet.' : 'Run an investigation to collect live evidence and generate a report.'}</span></div>}
    </section>}
  </div>
}

function recoveryStatusLabel(item: RecoveryItem) {
  if (item.execution_status === 'executed') return item.auto_executed ? 'Auto-healed' : 'Executed'
  if (item.execution_status === 'failed') return 'Failed'
  if (item.execution_status === 'awaiting_approval') return 'Awaiting approval'
  return 'Not executed'
}

export function Recovery() {
  const load = useCallback(() => getRecovery(100), [])
  const { data, loading, error, refresh } = usePolling(load, 15000)
  const [executingId, setExecutingId] = useState<string | null>(null)
  const [confirmExecuteId, setConfirmExecuteId] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const actions = data ?? []

  const handleApprove = async (item: RecoveryItem) => {
    setConfirmExecuteId(null)
    setExecutingId(item.id)
    setActionError(null)
    try {
      await approveRecovery(item.id)
      await refresh()
    } catch (cause) {
      setActionError(extractErrorMessage(cause, 'Recovery approval failed'))
    } finally {
      setExecutingId(null)
    }
  }

  return <div className="page-content">
    <PageHeader eyebrow="Recovery actions" title="Autonomous & controlled recovery" description="Auto-healed remediations, approval-gated actions, GitHub fix PRs, and post-recovery health verification." onRefresh={() => void refresh()} refreshing={loading} />
    <div className="safety-banner"><ShieldCheck size={17} /><span>Healing policy active: actions marked Auto-heal execute autonomously when incidents open; actions marked Ask permission wait here for explicit human approval.</span></div>
    {actionError && <div className="data-error" role="alert">{actionError}</div>}
    <DataState loading={loading} error={error} empty={!actions.length} emptyText="No recovery actions yet. When an incident is detected or investigated, remediation details appear here." />
    {!!actions.length && <div className="action-list">{actions.map((item) => {
      const actionName = item.recommended_action.action ?? ''
      const isObserveOnly = actionName === 'investigate_logs' || actionName === 'monitor' || actionName === 'none' || !actionName
      const canApprove = item.decision.allowed
        && item.decision.requires_approval
        && !isObserveOnly
        && item.execution_status !== 'executed'
      const badgeClass = item.execution_status.replaceAll('_', '-')

      return <article className="panel recovery-card" key={item.id}>
        <div className="panel-header">
          <div>
            <span className="eyebrow">
              Incident {item.incident_id.slice(0, 8)} · {actionName === 'github_create_pr' ? 'Long-term permanent fix' : 'Short-term mitigation'}
            </span>
            <h3>{item.recommended_action.action ?? 'No action recommended'}</h3>
          </div>
          <span className={`state-badge ${badgeClass}`}>{recoveryStatusLabel(item)}</span>
        </div>
        <p>{item.recommended_action.reason || item.summary || 'No reason provided.'}</p>
        <div className="recovery-meta">
          <span>Risk: <strong>{item.recommended_action.risk ?? 'unknown'}</strong></span>
          <span>Approval: <strong>{item.decision.requires_approval ? 'Required' : 'Auto-approved'}</strong></span>
          <span>Decision: <strong>{item.decision.status ?? 'Recommendation only'}</strong></span>
        </div>
        {item.recovery_execution && <div className={`recovery-outcome ${item.recovery_execution.success ? 'ok' : 'fail'}`}>
          <strong>{item.recovery_execution.auto_executed ? 'Autonomous healing executed' : (item.recovery_execution.success ? 'Execution succeeded' : 'Execution failed')}</strong>
          <span>
            {item.recovery_execution.error
              || (item.verification
                ? (item.verification.verified
                  ? (item.verification.reason || `Health verified on attempt ${item.verification.attempt ?? 1}.`)
                  : item.verification.reason || 'Health verification failed.')
                : `Executed at ${formatTime(item.recovery_execution.executed_at)}`)}
          </span>
          {item.recovery_execution.pr_url && <a className="table-link" href={item.recovery_execution.pr_url} target="_blank" rel="noreferrer">Open Pull Request #{item.recovery_execution.pr_number ?? ''} <ExternalLink size={13} /></a>}
        </div>}
        <div className="recovery-footer">
          <span>{item.decision.reason}</span>
          <div className="recovery-footer-actions">
            {canApprove && (
              confirmExecuteId === item.id ? (
                <>
                  <button className="action-button compact" type="button" onClick={() => void handleApprove(item)} disabled={executingId === item.id}>
                    {executingId === item.id ? <LoaderCircle size={14} className="spinning" /> : <ShieldCheck size={14} />}
                    Confirm Execute
                  </button>
                  <button className="action-button secondary compact" type="button" onClick={() => setConfirmExecuteId(null)} disabled={executingId === item.id}>
                    Cancel
                  </button>
                </>
              ) : (
                <button className="action-button" type="button" onClick={() => setConfirmExecuteId(item.id)} disabled={executingId === item.id}>
                  {executingId === item.id ? <LoaderCircle size={14} className="spinning" /> : <ShieldCheck size={14} />}
                  {executingId === item.id ? 'Executing…' : 'Approve & execute'}
                </button>
              )
            )}
            <Link className="table-link" to={`/investigator?incident_id=${encodeURIComponent(item.incident_id)}`}>View investigation <ExternalLink size={13} /></Link>
          </div>
        </div>
      </article>
    })}</div>}
  </div>
}

export function AuditLogs() {
  const auditLoad = useCallback(() => getAudit(100), [])
  const logsLoad = useCallback(() => getLogs(50), [])
  const audit = usePolling(auditLoad, 15000)
  const logs = usePolling(logsLoad, 15000)
  const events = audit.data ?? []
  const rows = getLogRows(logs.data)

  const [logFilter, setLogFilter] = useState<'all' | 'errors' | 'slow'>('all')
  const [logSummary, setLogSummary] = useState<ErrorLogsSummaryResult | null>(null)
  const [summarizing, setSummarizing] = useState(false)
  const [summaryError, setSummaryError] = useState<string | null>(null)

  const errorRowsCount = rows.filter((entry) => Boolean(entry.error) || (typeof entry.status === 'number' && entry.status >= 400)).length
  const slowRowsCount = rows.filter((entry) => typeof entry.latency_ms === 'number' && entry.latency_ms >= 1000).length
  const visibleLogRows = rows.filter((entry) => {
    if (logFilter === 'errors') return Boolean(entry.error) || (typeof entry.status === 'number' && entry.status >= 400)
    if (logFilter === 'slow') return typeof entry.latency_ms === 'number' && entry.latency_ms >= 1000
    return true
  })

  const handleSummarizeLogs = async () => {
    setSummarizing(true)
    setSummaryError(null)
    try {
      const result = await summarizeErrorLogs(100)
      setLogSummary(result)
      if (!result.ok && result.error) setSummaryError(result.error)
    } catch (cause) {
      setSummaryError(extractErrorMessage(cause, 'Unable to summarize application logs.'))
    } finally {
      setSummarizing(false)
    }
  }

  return <div className="page-content">
    <PageHeader eyebrow="Audit & logs" title="Operational event stream & AI Error Summary" description="Target application request logs, AI-powered error log summarization with short-term & long-term healing plans, and incident history." onRefresh={() => { void audit.refresh(); void logs.refresh() }} refreshing={audit.loading || logs.loading} />
    {(audit.error || logs.error) && <div className="data-error" role="alert">{[audit.error, logs.error].filter(Boolean).join(' · ')}</div>}

    <section className="panel table-panel">
      <div className="panel-header">
        <div>
          <span className="eyebrow">AI Error Log Intelligence</span>
          <h3>Error logs summarization &amp; healing plan</h3>
        </div>
        <button className="action-button" type="button" onClick={() => void handleSummarizeLogs()} disabled={summarizing}>
          {summarizing ? <LoaderCircle size={14} className="spinning" /> : <Bot size={14} />}
          {summarizing ? 'Summarizing Logs…' : 'Summarize Error Logs'}
        </button>
      </div>
      <div className="settings-form">
        {summaryError && <div className="data-error settings-feedback" role="alert">{summaryError}</div>}
        {!logSummary ? (
          <div className="state-card" style={{ margin: 0 }}>
            <TerminalSquare size={18} />
            <span>Click <strong>Summarize Error Logs</strong> to analyze recent target request logs for HTTP errors, latency outliers, affected endpoints, and classified short-term &amp; long-term solutions.</span>
          </div>
        ) : (
          <div className="log-summary-body">
            <div className="summary-strip" style={{ margin: 0 }}>
              <span><strong>{logSummary.total_logs}</strong> logs scanned</span>
              <span><strong>{logSummary.error_count}</strong> error{logSummary.error_count === 1 ? '' : 's'}</span>
              <span><strong>{logSummary.slow_count}</strong> slow (&ge;1000 ms)</span>
              <span><strong>{logSummary.status_breakdown['2xx']}</strong> 2xx · <strong>{logSummary.status_breakdown['4xx']}</strong> 4xx · <strong>{logSummary.status_breakdown['5xx']}</strong> 5xx</span>
              {logSummary.model_used && <span className="state-badge">{logSummary.model_used}</span>}
            </div>

            <div className="analysis-summary-card">
              <strong>{logSummary.headline}</strong>
              <p>{logSummary.summary}</p>
            </div>

            {!!logSummary.error_patterns?.length && (
              <div className="evidence-list">
                <h4>Detected error &amp; latency patterns</h4>
                <div className="evidence-grid">
                  {logSummary.error_patterns.map((pat, idx) => (
                    <article key={`${idx}-${pat.pattern}`}>
                      <strong>{pat.severity} · {pat.count} hits</strong>
                      <p>{pat.pattern}</p>
                      {pat.likely_cause && <small>{pat.likely_cause}</small>}
                    </article>
                  ))}
                </div>
              </div>
            )}

            <HealingSuggestionsGrid suggestions={logSummary.healing_suggestions} />
          </div>
        )}
      </div>
    </section>
    <section className="panel table-panel">
      <div className="panel-header">
        <div><span className="eyebrow">Target application</span><h3>Recent request logs</h3></div>
        <div className="panel-header-actions">
          {rows.length > 0 && (
            <div className="segmented-toggle" role="group" aria-label="Filter recent logs">
              <button type="button" className={logFilter === 'all' ? 'active' : ''} onClick={() => setLogFilter('all')}>
                All ({rows.length})
              </button>
              <button type="button" className={logFilter === 'errors' ? 'active' : ''} onClick={() => setLogFilter('errors')}>
                Errors ({errorRowsCount})
              </button>
              <button type="button" className={logFilter === 'slow' ? 'active' : ''} onClick={() => setLogFilter('slow')}>
                Slow ({slowRowsCount})
              </button>
            </div>
          )}
          <span className="chart-caption">{logs.data?.count ?? rows.length} events</span>
        </div>
      </div>
      {logs.loading ? <DataState loading error={null} empty={false} emptyText="" /> : visibleLogRows.length ? <div className="table-scroll"><table className="data-table"><thead><tr><th>Time</th><th>Kind</th><th>Request</th><th>Status</th><th>Latency</th><th>Error</th></tr></thead>
        <tbody>{visibleLogRows.map((entry, index) => {
          const st = entry.status
          const statusTone = typeof st === 'number' ? (st >= 500 ? 'tone-critical' : st >= 400 ? 'tone-warning' : 'tone-healthy') : 'tone-muted'
          return <tr key={entry.request_id ?? `${entry.ts}-${index}`}>
            <td>{formatTime(entry.ts)}</td>
            <td>{entry.kind ?? entry.event_type ?? 'request'}</td>
            <td>{[entry.method, entry.endpoint].filter(Boolean).join(' ') || formatLogDetail(entry.detail) || '—'}</td>
            <td>{st != null ? <span className={`status-pill ${statusTone}`}>{st}</span> : '—'}</td>
            <td>{entry.latency_ms == null ? '—' : `${entry.latency_ms.toFixed(1)} ms`}</td>
            <td className={entry.error ? 'error-text' : ''}>{entry.error || '—'}</td>
          </tr>
        })}</tbody>
      </table></div> : <div className="state-card"><Activity size={18} /><span>{rows.length ? `No ${logFilter} log entries in the current batch.` : (logs.data?.error || 'No target application logs returned.')}</span></div>}
    </section>
    <section className="panel table-panel">
      <div className="panel-header"><div><span className="eyebrow">SeeSaw history</span><h3>Incidents and investigations</h3></div><span className="chart-caption">{events.length} events</span></div>
      {audit.loading ? <DataState loading error={null} empty={false} emptyText="" /> : events.length ? <div className="audit-event-list">{events.map((event) => <article className="audit-event" key={event.id}>
        <span className={`audit-marker ${event.event_type.startsWith('incident') ? 'incident' : 'investigation'}`} />
        <div><strong>{event.event_type.replaceAll('_', ' ')}</strong><span>{event.description || event.incident_id || 'Recorded operational event'}</span></div>
        <time>{formatTime(event.occurred_at)}</time>
      </article>)}</div> : <div className="state-card"><ClipboardList size={18} /><span>No incidents or investigations have been recorded yet.</span></div>}
    </section>
  </div>
}

function ThresholdsForm({
  initialThresholds,
  onSaved,
}: {
  initialThresholds: SentinelThresholds
  onSaved: (updated: SentinelSettings) => void
}) {
  const [cpuWarning, setCpuWarning] = useState(String(initialThresholds.cpu_warning))
  const [cpuCritical, setCpuCritical] = useState(String(initialThresholds.cpu_critical))
  const [latencyWarning, setLatencyWarning] = useState(String(initialThresholds.latency_warning_ms))
  const [latencyCritical, setLatencyCritical] = useState(String(initialThresholds.latency_critical_ms))
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setSaveError(null)
    setSaveSuccess(null)

    const payload: SentinelThresholds = {
      cpu_warning: Number(cpuWarning),
      cpu_critical: Number(cpuCritical),
      latency_warning_ms: Number(latencyWarning),
      latency_critical_ms: Number(latencyCritical),
    }

    if (
      Number.isNaN(payload.cpu_warning)
      || Number.isNaN(payload.cpu_critical)
      || Number.isNaN(payload.latency_warning_ms)
      || Number.isNaN(payload.latency_critical_ms)
    ) {
      setSaveError('All threshold values must be valid numbers.')
      return
    }

    setSaving(true)
    try {
      const updated = await updateThresholds(payload)
      onSaved(updated)
      setSaveSuccess('Alert thresholds saved and active immediately.')
    } catch (cause) {
      setSaveError(extractErrorMessage(cause, 'Unable to save alert thresholds.'))
    } finally {
      setSaving(false)
    }
  }

  return <form className="settings-form" onSubmit={(event) => void handleSubmit(event)}>
    <div className="threshold-form-grid">
      <div className="field-group">
        <label htmlFor="cpu-warning-input">CPU warning (%)</label>
        <input id="cpu-warning-input" type="number" step="0.1" min="1" max="99.9" value={cpuWarning} onChange={(e) => setCpuWarning(e.target.value)} required />
      </div>
      <div className="field-group">
        <label htmlFor="cpu-critical-input">CPU critical (%)</label>
        <input id="cpu-critical-input" type="number" step="0.1" min="1" max="100" value={cpuCritical} onChange={(e) => setCpuCritical(e.target.value)} required />
      </div>
      <div className="field-group">
        <label htmlFor="latency-warning-input">Latency warning (ms)</label>
        <input id="latency-warning-input" type="number" step="1" min="1" value={latencyWarning} onChange={(e) => setLatencyWarning(e.target.value)} required />
      </div>
      <div className="field-group">
        <label htmlFor="latency-critical-input">Latency critical (ms)</label>
        <input id="latency-critical-input" type="number" step="1" min="1" value={latencyCritical} onChange={(e) => setLatencyCritical(e.target.value)} required />
      </div>
    </div>
    {saveError && <div className="data-error settings-feedback" role="alert">{saveError}</div>}
    {saveSuccess && <div className="success-banner settings-feedback" role="status"><Check size={15} /><span>{saveSuccess}</span></div>}
    <div className="form-actions">
      <button className="action-button" type="submit" disabled={saving}>
        {saving ? <LoaderCircle size={14} className="spinning" /> : <Save size={14} />}
        {saving ? 'Saving limits…' : 'Save thresholds'}
      </button>
    </div>
  </form>
}

const ACTION_LABELS: Array<[string, string, string]> = [
  ['restart_service', 'Restart target service', 'Target /recovery/execute restart'],
  ['reduce_cpu_load', 'Reduce target CPU load', 'Throttle / shed load on target'],
  ['target_reconcile', 'Reconcile target state', 'Target /recovery/execute reconcile'],
  ['render_restart', 'Render restart service', 'Restart Render web service'],
  ['render_redeploy', 'Render redeploy', 'Trigger new Render deployment'],
  ['render_rollback', 'Render rollback', 'Roll back to previous live deploy'],
  ['render_update_env_var', 'Render update env var', 'Fix Render env var & redeploy'],
  ['vercel_redeploy', 'Vercel redeploy', 'Redeploy Vercel project'],
  ['vercel_rollback', 'Vercel rollback', 'Roll back to previous READY deploy'],
  ['vercel_update_env_var', 'Vercel update env var', 'Fix Vercel env var & redeploy'],
  ['github_create_pr', 'GitHub fix Pull Request', 'Branch, commit AI patch, open PR'],
  ['supabase_reconcile', 'Supabase reconcile', 'Verify DB & run reconciliation'],
  ['mcp_tool', 'External MCP tool call', 'Execute mutating tool on MCP server'],
]

function HealingPolicyForm({
  initialPolicy,
  onSaved,
}: {
  initialPolicy: HealingPolicy
  onSaved: (updated: SentinelSettings) => void
}) {
  const [autoHealEnabled, setAutoHealEnabled] = useState(initialPolicy.auto_heal_enabled)
  const [cooldownSeconds, setCooldownSeconds] = useState(String(initialPolicy.cooldown_seconds))
  const [actionModes, setActionModes] = useState<Record<string, ActionMode>>(initialPolicy.action_modes)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setSaveError(null)
    setSaveSuccess(null)
    const cooldown = Number(cooldownSeconds)
    if (Number.isNaN(cooldown) || cooldown < 0) {
      setSaveError('Cooldown must be a non-negative number of seconds.')
      return
    }
    setSaving(true)
    try {
      const updated = await updateHealingPolicy({
        auto_heal_enabled: autoHealEnabled,
        cooldown_seconds: cooldown,
        action_modes: actionModes,
      })
      onSaved(updated)
      setSaveSuccess('Autonomous healing policy updated.')
    } catch (cause) {
      setSaveError(extractErrorMessage(cause, 'Unable to update healing policy.'))
    } finally {
      setSaving(false)
    }
  }

  return <form className="settings-form" onSubmit={(event) => void handleSubmit(event)}>
    <div className="policy-top-row">
      <label className="checkbox-row">
        <input type="checkbox" checked={autoHealEnabled} onChange={(e) => setAutoHealEnabled(e.target.checked)} />
        <span>Enable automatic AI investigation & self-healing when new incidents open</span>
      </label>
      <div className="field-group">
        <label htmlFor="cooldown-input">Cooldown (seconds)</label>
        <input id="cooldown-input" type="number" min="0" max="86400" value={cooldownSeconds} onChange={(e) => setCooldownSeconds(e.target.value)} />
      </div>
    </div>
    <div className="policy-grid">
      {ACTION_LABELS.map(([actionKey, label, hint]) => (
        <div className="policy-row" key={actionKey}>
          <div><strong>{label}</strong><span>{hint}</span></div>
          <select
            aria-label={label}
            value={actionModes[actionKey] ?? 'approval'}
            onChange={(e) => setActionModes((prev) => ({ ...prev, [actionKey]: e.target.value as ActionMode }))}
          >
            <option value="auto">Auto-heal</option>
            <option value="approval">Ask permission</option>
            <option value="disabled">Disabled</option>
          </select>
        </div>
      ))}
    </div>
    {saveError && <div className="data-error settings-feedback" role="alert">{saveError}</div>}
    {saveSuccess && <div className="success-banner settings-feedback" role="status"><Check size={15} /><span>{saveSuccess}</span></div>}
    <div className="form-actions">
      <button className="action-button" type="submit" disabled={saving}>
        {saving ? <LoaderCircle size={14} className="spinning" /> : <Bot size={14} />}
        {saving ? 'Saving policy…' : 'Save healing policy'}
      </button>
    </div>
  </form>
}

function McpServersPanel({
  servers,
  onUpdated,
}: {
  servers: McpServerConfig[]
  onUpdated: (updated: SentinelSettings) => void
}) {
  const [name, setName] = useState('')
  const [transport, setTransport] = useState<'http' | 'stdio'>('http')
  const [url, setUrl] = useState('')
  const [command, setCommand] = useState('')
  const [argsText, setArgsText] = useState('')
  const [authToken, setAuthToken] = useState('')
  const [autoApprove, setAutoApprove] = useState(false)
  const [saving, setSaving] = useState(false)
  const [discoveringId, setDiscoveringId] = useState<string | null>(null)
  const [discoveries, setDiscoveries] = useState<Record<string, McpDiscoveryResult>>({})
  const [mcpError, setMcpError] = useState<string | null>(null)

  const handleAdd = async (event: FormEvent) => {
    event.preventDefault()
    setMcpError(null)
    setSaving(true)
    try {
      const updated = await upsertMcpServer({
        name: name.trim(),
        transport,
        url: transport === 'http' ? url.trim() : '',
        command: transport === 'stdio' ? command.trim() : '',
        args: transport === 'stdio' && argsText.trim() ? argsText.trim().split(/\s+/) : [],
        auth_token: authToken.trim() || undefined,
        enabled: true,
        auto_approve_tools: autoApprove,
      })
      onUpdated(updated)
      setName('')
      setUrl('')
      setCommand('')
      setArgsText('')
      setAuthToken('')
      setAutoApprove(false)
    } catch (cause) {
      setMcpError(extractErrorMessage(cause, 'Unable to save MCP server.'))
    } finally {
      setSaving(false)
    }
  }

  const handleDiscover = async (serverId: string) => {
    setDiscoveringId(serverId)
    try {
      const res = await discoverMcpTools(serverId)
      setDiscoveries((prev) => ({ ...prev, [serverId]: res }))
    } catch (cause) {
      setDiscoveries((prev) => ({
        ...prev,
        [serverId]: { success: false, error: extractErrorMessage(cause, 'Discovery failed') },
      }))
    } finally {
      setDiscoveringId(null)
    }
  }

  const handleRemove = async (serverId: string) => {
    setMcpError(null)
    try {
      const updated = await deleteMcpServer(serverId)
      onUpdated(updated)
    } catch (cause) {
      setMcpError(extractErrorMessage(cause, 'Unable to remove MCP server.'))
    }
  }

  return <>
    <div className="target-list">
      {servers.length ? servers.map((srv) => {
        const disc = discoveries[srv.id]
        return <div className="target-row" key={srv.id}>
          <div className="target-row-main">
            <div className="target-row-title">
              <strong>{srv.name}</strong>
              <span className="state-badge">{srv.transport.toUpperCase()}</span>
              {srv.auto_approve_tools && <span className="state-badge healthy">Auto-heal tools</span>}
            </div>
            <span className="target-url">{srv.transport === 'http' ? srv.url : `${srv.command} ${srv.args.join(' ')}`}</span>
            {disc && <div className="mcp-tools-list">
              {disc.success
                ? `Discovered ${disc.tools?.length ?? 0} tool(s): ${(disc.tools ?? []).map((t) => t.name).join(', ') || 'none'}`
                : `Discovery error: ${disc.error}`}
            </div>}
          </div>
          <div className="recovery-footer-actions">
            <button className="action-button secondary" type="button" onClick={() => void handleDiscover(srv.id)} disabled={discoveringId === srv.id}>
              {discoveringId === srv.id ? <LoaderCircle size={13} className="spinning" /> : <Plug size={13} />}
              Test tools
            </button>
            <button className="action-button secondary danger-button" type="button" onClick={() => void handleRemove(srv.id)}>
              <Trash2 size={13} /> Remove
            </button>
          </div>
        </div>
      }) : <div className="state-card target-empty"><Plug size={16} /><span>No external MCP servers configured. Add HTTP or stdio MCP servers for Render, Vercel, GitHub, or Supabase.</span></div>}
    </div>
    <form className="settings-form" onSubmit={(event) => void handleAdd(event)}>
      <div className="target-form-grid">
        <div className="field-group">
          <label htmlFor="mcp-name">MCP Server Name</label>
          <input id="mcp-name" type="text" placeholder="e.g. render-mcp or github-mcp" value={name} onChange={(e) => setName(e.target.value)} required />
        </div>
        <div className="field-group">
          <label htmlFor="mcp-transport">Transport</label>
          <select id="mcp-transport" value={transport} onChange={(e) => setTransport(e.target.value as 'http' | 'stdio')}>
            <option value="http">HTTP / Streamable MCP</option>
            <option value="stdio">Local stdio command</option>
          </select>
        </div>
        {transport === 'http' ? <div className="field-group">
          <label htmlFor="mcp-url">MCP Endpoint URL</label>
          <input id="mcp-url" type="url" placeholder="https://mcp.render.com/mcp" value={url} onChange={(e) => setUrl(e.target.value)} required />
        </div> : <div className="field-group">
          <label htmlFor="mcp-cmd">Command</label>
          <input id="mcp-cmd" type="text" placeholder="npx" value={command} onChange={(e) => setCommand(e.target.value)} required />
        </div>}
      </div>
      <div className="target-form-grid" style={{ marginTop: 10 }}>
        {transport === 'http' ? <div className="field-group">
          <label htmlFor="mcp-token">Bearer Token (optional)</label>
          <input id="mcp-token" type="password" placeholder="Optional Authorization bearer token" value={authToken} onChange={(e) => setAuthToken(e.target.value)} />
        </div> : <div className="field-group">
          <label htmlFor="mcp-args">Arguments (space-separated)</label>
          <input id="mcp-args" type="text" placeholder="-y @modelcontextprotocol/server-github" value={argsText} onChange={(e) => setArgsText(e.target.value)} />
        </div>}
        <label className="checkbox-row">
          <input type="checkbox" checked={autoApprove} onChange={(e) => setAutoApprove(e.target.checked)} />
          <span>Allow auto-healing tool calls from this MCP server</span>
        </label>
      </div>
      {mcpError && <div className="data-error settings-feedback" role="alert">{mcpError}</div>}
      <div className="form-actions">
        <button className="action-button" type="submit" disabled={saving}>
          {saving ? <LoaderCircle size={14} className="spinning" /> : <Plus size={14} />}
          {saving ? 'Adding MCP…' : 'Add MCP server'}
        </button>
      </div>
    </form>
  </>
}

const DEFAULT_HEALING_POLICY: HealingPolicy = {
  auto_heal_enabled: true,
  cooldown_seconds: 120,
  action_modes: {
    restart_service: 'approval',
    reduce_cpu_load: 'auto',
    target_reconcile: 'auto',
    render_restart: 'auto',
    render_redeploy: 'approval',
    render_rollback: 'approval',
    render_update_env_var: 'approval',
    vercel_redeploy: 'approval',
    vercel_rollback: 'approval',
    vercel_update_env_var: 'approval',
    github_create_pr: 'auto',
    supabase_reconcile: 'approval',
    mcp_tool: 'approval',
  },
}

function EnvAuditPanel() {
  const [audit, setAudit] = useState<EnvAuditResult | null>(null)
  const [checking, setChecking] = useState(false)
  const [auditError, setAuditError] = useState<string | null>(null)

  const handleCheck = async () => {
    setChecking(true)
    setAuditError(null)
    try {
      const result = await runEnvAudit()
      setAudit(result)
    } catch (cause) {
      setAuditError(extractErrorMessage(cause, 'Unable to check Render & Vercel environment variables.'))
    } finally {
      setChecking(false)
    }
  }

  return <div className="settings-form">
    <div className="env-audit-header">
      <span>Inspects Render and Vercel environment variables (and repository <code>.env.example</code> files if GitHub is configured) for empty values, localhost URLs, URL mismatches, missing production targets, and client-exposed secrets.</span>
      <button className="action-button" type="button" onClick={() => void handleCheck()} disabled={checking}>
        {checking ? <LoaderCircle size={14} className="spinning" /> : <RefreshCw size={14} />}
        {checking ? 'Checking env vars…' : 'Check Render & Vercel Env Vars'}
      </button>
    </div>
    {auditError && <div className="data-error settings-feedback" role="alert">{auditError}</div>}
    {audit && <div className="env-audit-results">
      <div className="summary-strip">
        <span><strong>{audit.render.count}</strong> Render vars{audit.render.error ? ` (error: ${audit.render.error})` : ''}</span>
        <span><strong>{audit.vercel.count}</strong> Vercel vars{audit.vercel.error ? ` (error: ${audit.vercel.error})` : ''}</span>
        <span><strong>{audit.summary.total_issues}</strong> issue{audit.summary.total_issues === 1 ? '' : 's'} detected</span>
        {!!audit.checked_repo_examples.length && <span>Checked repo: {audit.checked_repo_examples.join(', ')}</span>}
      </div>

      {audit.findings.length ? <div className="env-findings-list">
        {audit.findings.map((finding, idx) => (
          <article className="env-finding-card" key={`${finding.platform}-${finding.key}-${idx}`}>
            <div className="env-finding-head">
              <div className="target-row-title">
                <span className={severityClass(finding.severity)}>{finding.severity}</span>
                <span className="state-badge">{finding.platform.toUpperCase()}</span>
                <strong>{finding.key}</strong>
              </div>
            </div>
            <p>{finding.issue}</p>
            {finding.suggestion && <small>Fix: {finding.suggestion}</small>}
          </article>
        ))}
      </div> : <div className="success-banner"><Check size={15} /><span>No Render or Vercel environment variable mistakes detected.</span></div>}

      {(audit.render.env_vars.length > 0 || audit.vercel.env_vars.length > 0) && <div className="env-preview-grid">
        {audit.render.env_vars.length > 0 && <div className="panel table-panel">
          <div className="panel-header"><div><span className="eyebrow">Render</span><h3>Configured variables (secrets masked)</h3></div></div>
          <div className="table-scroll"><table className="data-table"><thead><tr><th>Key</th><th>Value preview</th></tr></thead>
            <tbody>{audit.render.env_vars.map((v) => <tr key={v.key}><td><strong>{v.key}</strong></td><td><code>{v.value_preview || '""'}</code></td></tr>)}</tbody>
          </table></div>
        </div>}
        {audit.vercel.env_vars.length > 0 && <div className="panel table-panel">
          <div className="panel-header"><div><span className="eyebrow">Vercel</span><h3>Configured variables (secrets masked)</h3></div></div>
          <div className="table-scroll"><table className="data-table"><thead><tr><th>Key</th><th>Targets</th><th>Value preview</th></tr></thead>
            <tbody>{audit.vercel.env_vars.map((v) => <tr key={v.key}><td><strong>{v.key}</strong></td><td>{(v.target ?? []).join(', ') || '—'}</td><td><code>{v.value_preview || '""'}</code></td></tr>)}</tbody>
          </table></div>
        </div>}
      </div>}
    </div>}
  </div>
}

const DEFAULT_INTEGRATIONS: IntegrationsPublic = {
  render: { configured: false, api_key_configured: false, api_key_hint: null, service_id: '' },
  vercel: { configured: false, token_configured: false, token_hint: null, project_id: '', team_id: '' },
  github: { configured: false, token_configured: false, token_hint: null, repo: '', base_branch: 'main' },
  supabase: { configured: false, access_token_configured: false, access_token_hint: null },
  recovery_token_configured: false,
}

const DEFAULT_THRESHOLDS: SentinelThresholds = {
  cpu_warning: 85,
  cpu_critical: 95,
  latency_warning_ms: 1000,
  latency_critical_ms: 3000,
}

export function Settings({ onSettingsUpdated }: { onSettingsUpdated?: (updated: SentinelSettings) => void } = {}) {
  const load = useCallback(() => getSettings(), [])
  const { data, loading, error, refresh } = usePolling(load, 0)
  const [overrideSettings, setOverrideSettings] = useState<SentinelSettings | null>(null)

  const handleSettingsChange = (updated: SentinelSettings) => {
    setOverrideSettings(updated)
    onSettingsUpdated?.(updated)
  }

  const rawSettings = overrideSettings ?? data
  const backendMissingNewFields = Boolean(
    rawSettings && (!rawSettings.healing_policy || !rawSettings.integrations || !rawSettings.mcp_servers),
  )
  const settings: SentinelSettings | null = rawSettings
    ? {
        ...rawSettings,
        targets: rawSettings.targets ?? [],
        thresholds: rawSettings.thresholds ?? DEFAULT_THRESHOLDS,
        healing_policy: {
          ...DEFAULT_HEALING_POLICY,
          ...(rawSettings.healing_policy ?? {}),
          action_modes: {
            ...DEFAULT_HEALING_POLICY.action_modes,
            ...(rawSettings.healing_policy?.action_modes ?? {}),
          },
        },
        integrations: {
          render: { ...DEFAULT_INTEGRATIONS.render, ...(rawSettings.integrations?.render ?? {}) },
          vercel: { ...DEFAULT_INTEGRATIONS.vercel, ...(rawSettings.integrations?.vercel ?? {}) },
          github: { ...DEFAULT_INTEGRATIONS.github, ...(rawSettings.integrations?.github ?? {}) },
          supabase: { ...DEFAULT_INTEGRATIONS.supabase, ...(rawSettings.integrations?.supabase ?? {}) },
          recovery_token_configured: Boolean(rawSettings.integrations?.recovery_token_configured),
        },
        mcp_servers: rawSettings.mcp_servers ?? [],
      }
    : null

  const handleRefresh = async () => {
    setOverrideSettings(null)
    await refresh()
  }

  const thresholdKey = settings
    ? `${settings.thresholds.cpu_warning}-${settings.thresholds.cpu_critical}-${settings.thresholds.latency_warning_ms}-${settings.thresholds.latency_critical_ms}`
    : 'empty'
  const policyKey = settings ? JSON.stringify(settings.healing_policy) : 'empty-policy'

  return <div className="page-content">
    <PageHeader eyebrow="Settings" title="SeeSaw configuration" description="Run environment audits, tune alert thresholds, configure autonomous healing rules, and manage external MCP servers." onRefresh={() => void handleRefresh()} refreshing={loading} />
    <DataState loading={loading} error={error} empty={!settings} emptyText="" />
    {settings && <>
      {backendMissingNewFields && <div className="data-error" role="alert">Your running FastAPI backend started before the latest Settings update and does not expose the new policy/integration routes yet. Restart <code>uvicorn main:app</code> and click Refresh.</div>}
      <section className="panel config-panel">
        <div className="panel-header">
          <div><span className="eyebrow">Connections</span><h3>Platform URLs &amp; API credentials</h3></div>
          <Link className="action-button secondary compact" to="/setup">
            <KeyRound size={13} /> Manage in Connections &amp; Keys
          </Link>
        </div>
        <div className="connections-overview-bar">
          <span className={`state-badge ${settings.integrations.render.configured ? 'healthy' : 'not-executed'}`}>
            Render {settings.integrations.render.configured ? 'Connected' : 'Pending'}
          </span>
          <span className={`state-badge ${settings.integrations.vercel.configured ? 'healthy' : 'not-executed'}`}>
            Vercel {settings.integrations.vercel.configured ? 'Connected' : 'Pending'}
          </span>
          <span className={`state-badge ${settings.integrations.github.configured ? 'healthy' : 'not-executed'}`}>
            GitHub {settings.integrations.github.configured ? 'Connected' : 'Pending'}
          </span>
          <span className={`state-badge ${settings.integrations.supabase.configured ? 'healthy' : 'not-executed'}`}>
            Supabase {settings.integrations.supabase.configured ? 'Connected' : 'SQLite fallback'}
          </span>
          <span className="chart-caption">{settings.targets.length} monitored target{settings.targets.length === 1 ? '' : 's'}</span>
        </div>
      </section>

      <section className="panel config-panel">
        <div className="panel-header"><div><span className="eyebrow">Config Audit</span><h3>Render &amp; Vercel environment variable check</h3></div><ShieldCheck size={17} /></div>
        <EnvAuditPanel />
      </section>

      <section className="panel config-panel">
        <div className="panel-header"><div><span className="eyebrow">Detection</span><h3>Alert thresholds</h3></div><AlertTriangle size={17} /></div>
        <ThresholdsForm key={thresholdKey} initialThresholds={settings.thresholds} onSaved={handleSettingsChange} />
      </section>

      <section className="panel config-panel">
        <div className="panel-header"><div><span className="eyebrow">Autonomy</span><h3>Self-healing policy &amp; permissions</h3></div><Bot size={17} /></div>
        <HealingPolicyForm key={policyKey} initialPolicy={settings.healing_policy} onSaved={handleSettingsChange} />
      </section>

      <section className="panel config-panel">
        <div className="panel-header"><div><span className="eyebrow">Model Context Protocol</span><h3>External MCP servers</h3></div><Plug size={17} /></div>
        <McpServersPanel servers={settings.mcp_servers} onUpdated={handleSettingsChange} />
      </section>

      <section className="panel config-panel">
        <div className="panel-header"><div><span className="eyebrow">Runtime</span><h3>Monitoring configuration</h3></div><SettingsIcon size={17} /></div>
        <div className="config-grid">
          <div><span>Primary service</span><strong>{settings.service_name}</strong></div>
          <div><span>Collection interval</span><strong>{settings.monitoring_interval_seconds} seconds</strong></div>
          <div><span>Target endpoints</span><strong className={settings.target_configured ? 'config-good' : 'error-text'}>{settings.target_configured ? `${settings.targets.length} configured` : 'Missing'}</strong></div>
          <div><span>AI provider</span><strong className={settings.llm_configured ? 'config-good' : 'error-text'}>{settings.llm_configured ? 'Configured' : 'Missing API key'}</strong></div>
          <div><span>Metrics storage</span><strong>{settings.storage_backend}</strong></div>
          <div><span>Config storage</span><strong>{settings.config_storage_backend ?? 'sqlite'}</strong></div>
          <div><span>Primary model</span><strong>{settings.primary_model}</strong></div>
          <div><span>Fallback model</span><strong>{settings.fallback_model}</strong></div>
        </div>
        {settings.storage_note && <div className="data-error settings-note" role="status">{settings.storage_note}</div>}
        {settings.config_storage_note && <div className="data-error settings-note" role="status">{settings.config_storage_note}</div>}
      </section>

      <div className="decision-note"><Check size={16} /><span>Secrets (such as API keys and database credentials) remain protected in the backend environment file and are never exposed to the browser.</span></div>
    </>}
  </div>
}
