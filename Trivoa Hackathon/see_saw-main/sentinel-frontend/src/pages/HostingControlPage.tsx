import axios from 'axios'
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  Check,
  Cloud,
  ExternalLink,
  Eye,
  EyeOff,
  History,
  KeyRound,
  LoaderCircle,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Rocket,
  Server,
  Trash2,
} from 'lucide-react'
import {
  deleteRenderEnvVar,
  deleteVercelEnvVar,
  fetchHostingOverview,
  redeployRenderService,
  redeployVercelProject,
  restartRenderService,
  rollbackRenderService,
  rollbackVercelDeployment,
  upsertRenderEnvVar,
  upsertVercelEnvVar,
} from '../services/api'
import type { HostingOverviewResult, VercelEnvVar } from '../types/metrics'

function extractError(cause: unknown, fallback: string): string {
  if (axios.isAxiosError(cause)) {
    const data = cause.response?.data as { detail?: unknown; error?: unknown } | undefined
    if (typeof data?.detail === 'string' && data.detail) return data.detail
    if (typeof data?.error === 'string' && data.error) return data.error
    if (cause.message) return cause.message
  }
  if (cause instanceof Error && cause.message) return cause.message
  return fallback
}

function formatWhen(value?: string | number | null): string {
  if (!value) return '—'
  const dt = new Date(value)
  if (Number.isNaN(dt.getTime())) return String(value)
  return dt.toLocaleString()
}

function deployStateTone(state?: string | null): string {
  const s = (state || '').toLowerCase()
  if (s === 'live' || s === 'ready' || s === 'succeeded') return 'tone-healthy'
  if (s.includes('fail') || s.includes('error') || s.includes('cancel')) return 'tone-critical'
  if (s.includes('build') || s.includes('progress') || s.includes('queue') || s.includes('update')) return 'tone-warning'
  return 'tone-muted'
}

const VERCEL_TARGET_OPTIONS = ['production', 'preview', 'development'] as const

export function HostingControlPage() {
  const [overview, setOverview] = useState<HostingOverviewResult | null>(null)
  const [loading, setLoading] = useState(true)
  const [platformTab, setPlatformTab] = useState<'all' | 'render' | 'vercel'>('all')
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [confirmActionKey, setConfirmActionKey] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [revealRenderSecrets, setRevealRenderSecrets] = useState(false)
  const [renderEnvKey, setRenderEnvKey] = useState('')
  const [renderEnvValue, setRenderEnvValue] = useState('')
  const [renderEnvRedeploy, setRenderEnvRedeploy] = useState(true)
  const [confirmDeleteRenderKey, setConfirmDeleteRenderKey] = useState<string | null>(null)

  const [revealVercelSecrets, setRevealVercelSecrets] = useState(false)
  const [vercelEnvKey, setVercelEnvKey] = useState('')
  const [vercelEnvValue, setVercelEnvValue] = useState('')
  const [vercelEnvType, setVercelEnvType] = useState<'encrypted' | 'sensitive' | 'plain'>('encrypted')
  const [vercelTargets, setVercelTargets] = useState<string[]>(['production', 'preview'])
  const [vercelEnvRedeploy, setVercelEnvRedeploy] = useState(true)
  const [confirmDeleteVercelId, setConfirmDeleteVercelId] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    setError(null)
    try {
      const data = await fetchHostingOverview()
      setOverview(data)
    } catch (cause) {
      setError(extractError(cause, 'Unable to load Render & Vercel hosting state.'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    const bootstrap = async () => {
      try {
        const data = await fetchHostingOverview()
        if (!cancelled) setOverview(data)
      } catch (cause) {
        if (!cancelled) setError(extractError(cause, 'Unable to load hosting overview.'))
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void bootstrap()
    return () => {
      cancelled = true
    }
  }, [])

  const runAction = async (actionId: string, fn: () => Promise<{ message?: string; deploy_id?: string; deployment_id?: string; status?: string }>, successText: string) => {
    setBusyAction(actionId)
    setError(null)
    setNotice(null)
    try {
      const res = await fn()
      setNotice(res.message || successText)
      await refresh()
    } catch (cause) {
      setError(extractError(cause, 'Hosting action failed.'))
    } finally {
      setBusyAction(null)
    }
  }

  const handleSaveRenderEnv = async (event: FormEvent) => {
    event.preventDefault()
    const key = renderEnvKey.trim()
    if (!key) return
    await runAction(
      'render-env-save',
      () => upsertRenderEnvVar(key, renderEnvValue, renderEnvRedeploy),
      `Saved Render env var "${key}"${renderEnvRedeploy ? ' and triggered redeploy' : ''}.`,
    )
    setRenderEnvKey('')
    setRenderEnvValue('')
  }

  const handleSaveVercelEnv = async (event: FormEvent) => {
    event.preventDefault()
    const key = vercelEnvKey.trim()
    if (!key || vercelTargets.length === 0) return
    await runAction(
      'vercel-env-save',
      () => upsertVercelEnvVar(key, vercelEnvValue, vercelTargets, vercelEnvType, vercelEnvRedeploy),
      `Saved Vercel env var "${key}"${vercelEnvRedeploy ? ' and triggered redeploy' : ''}.`,
    )
    setVercelEnvKey('')
    setVercelEnvValue('')
  }

  const toggleVercelTarget = (target: string) => {
    setVercelTargets((prev) =>
      prev.includes(target) ? prev.filter((item) => item !== target) : [...prev, target],
    )
  }

  const populateVercelEdit = (item: VercelEnvVar) => {
    setVercelEnvKey(item.key)
    setVercelEnvValue(item.decrypted ? item.value : '')
    setVercelEnvType(item.type === 'plain' || item.type === 'sensitive' ? item.type : 'encrypted')
    setVercelTargets(item.target?.length ? item.target : ['production', 'preview'])
  }

  const renderData = overview?.render
  const vercelData = overview?.vercel
  const renderDeploys = renderData?.deploys.deploys ?? []
  const renderEnvVars = renderData?.env_vars.env_vars ?? []
  const vercelDeploys = vercelData?.deployments.deployments ?? []
  const vercelEnvVars = vercelData?.env_vars.env_vars ?? []

  return (
    <div className="page-content">
      <div className="page-title-row">
        <div>
          <span className="eyebrow">Hosting &amp; Environment Control</span>
          <h2>Render &amp; Vercel Deployments and Env Vars</h2>
          <p>Redeploy builds, roll back to prior deployment versions, restart services, and add, update, or delete environment variables from one place.</p>
        </div>
        <div className="studio-header-actions">
          <div className="segmented-toggle">
            <button type="button" className={platformTab === 'all' ? 'active' : ''} onClick={() => setPlatformTab('all')}>
              All Platforms
            </button>
            <button type="button" className={platformTab === 'render' ? 'active' : ''} onClick={() => setPlatformTab('render')}>
              Render
            </button>
            <button type="button" className={platformTab === 'vercel' ? 'active' : ''} onClick={() => setPlatformTab('vercel')}>
              Vercel
            </button>
          </div>
          <button
            className="action-button secondary"
            type="button"
            onClick={() => void runAction('refresh-all', async () => { await refresh(); return { message: 'Hosting telemetry refreshed.' } }, 'Refreshed hosting overview.')}
            disabled={loading || busyAction !== null}
          >
            <RefreshCw size={14} className={loading || busyAction === 'refresh-all' ? 'spinning' : ''} /> Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="data-error" role="alert">
          {error}
        </div>
      )}

      {notice && (
        <div className="success-banner">
          <Check size={15} />
          <span>{notice}</span>
        </div>
      )}

      {loading && !overview ? (
        <div className="state-card">
          <LoaderCircle className="spinning" size={18} /> Loading Render &amp; Vercel hosting state…
        </div>
      ) : (
        <div className={platformTab === 'all' ? 'hosting-split-grid' : 'hosting-stack'}>
          {(platformTab === 'all' || platformTab === 'render') && (
            <section className="panel hosting-section">
              <div className="panel-header">
                <div>
                  <span className="eyebrow">Render Backend Service</span>
                  <h3>
                    {renderData?.status.name || renderData?.status.service_id || 'Render Service'}
                  </h3>
                </div>
                <div className="studio-toolbar-buttons">
                  {renderData?.status.configured ? (
                    <>
                      <span className={`status-pill ${renderData.status.suspended === 'suspended' ? 'tone-warning' : 'tone-healthy'}`}>
                        {renderData.status.suspended === 'suspended' ? 'Suspended' : 'Active'}
                      </span>
                      {renderData.status.url && (
                        <a className="action-button secondary compact" href={renderData.status.url} target="_blank" rel="noreferrer">
                          Open Service <ExternalLink size={12} />
                        </a>
                      )}
                      <button
                        className="action-button secondary compact"
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => void runAction('render-restart', restartRenderService, 'Render restart requested.')}
                      >
                        {busyAction === 'render-restart' ? <LoaderCircle size={13} className="spinning" /> : <RefreshCw size={13} />} Restart
                      </button>
                      <button
                        className="action-button compact"
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => void runAction('render-redeploy', () => redeployRenderService(false), 'Render redeploy triggered.')}
                      >
                        {busyAction === 'render-redeploy' ? <LoaderCircle size={13} className="spinning" /> : <Rocket size={13} />} Redeploy
                      </button>
                      <button
                        className="action-button secondary compact"
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => void runAction('render-clear-cache', () => redeployRenderService(true), 'Render clear-cache deploy triggered.')}
                      >
                        Clear Cache &amp; Deploy
                      </button>
                    </>
                  ) : (
                    <Link className="action-button compact" to="/setup">
                      Configure Render
                    </Link>
                  )}
                </div>
              </div>

              {!renderData?.status.configured ? (
                <div className="state-card">
                  <Server size={18} /> <span>Render API key and Service ID are not configured yet. Add them in Connections &amp; Keys.</span>
                </div>
              ) : (
                <>
                  {(renderData.status.error || renderData.env_vars.error) && (
                    <div className="data-error" role="alert">
                      {renderData.status.error || renderData.env_vars.error}
                    </div>
                  )}
                  <div className="hosting-two-col">
                  <div className="hosting-subpanel">
                    <div className="subpanel-head">
                      <h4><History size={15} /> Deployment Versions ({renderDeploys.length})</h4>
                      {renderData.deploys.error && <span className="status-pill tone-critical">{renderData.deploys.error}</span>}
                    </div>
                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Deploy</th>
                            <th>Status</th>
                            <th>Commit</th>
                            <th>Created</th>
                            <th>Version Action</th>
                          </tr>
                        </thead>
                        <tbody>
                          {renderDeploys.length === 0 ? (
                            <tr>
                              <td colSpan={5}>No Render deployments returned.</td>
                            </tr>
                          ) : (
                            renderDeploys.map((dep, idx) => (
                              <tr key={dep.id}>
                                <td><code>{dep.id.slice(0, 12)}</code></td>
                                <td><span className={`status-pill ${deployStateTone(dep.status)}`}>{dep.status}</span></td>
                                <td className="commit-cell" title={dep.commit_message || ''}>{dep.commit_message || dep.commit_id?.slice(0, 8) || '—'}</td>
                                <td>{formatWhen(dep.created_at)}</td>
                                <td>
                                  {idx === 0 && dep.status === 'live' ? (
                                    <span className="state-badge">Current Live</span>
                                  ) : confirmActionKey === `render-rb-${dep.id}` ? (
                                    <span className="db-row-actions">
                                      <button
                                        className="action-button danger compact"
                                        type="button"
                                        disabled={busyAction !== null}
                                        onClick={() => {
                                          setConfirmActionKey(null)
                                          void runAction(
                                            `render-rb-${dep.id}`,
                                            () => rollbackRenderService(dep.id),
                                            `Rolled back Render to deploy ${dep.id}.`,
                                          )
                                        }}
                                      >
                                        Confirm Rollback
                                      </button>
                                      <button
                                        className="action-button secondary compact"
                                        type="button"
                                        onClick={() => setConfirmActionKey(null)}
                                      >
                                        Cancel
                                      </button>
                                    </span>
                                  ) : (
                                    <button
                                      className="action-button secondary compact"
                                      type="button"
                                      disabled={busyAction !== null}
                                      onClick={() => setConfirmActionKey(`render-rb-${dep.id}`)}
                                    >
                                      {busyAction === `render-rb-${dep.id}` ? <LoaderCircle size={12} className="spinning" /> : <RotateCcw size={12} />}
                                      Rollback
                                    </button>
                                  )}
                                </td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div className="hosting-subpanel">
                    <div className="subpanel-head">
                      <h4><KeyRound size={15} /> Render Environment Variables ({renderEnvVars.length})</h4>
                      <button
                        className="action-button secondary compact"
                        type="button"
                        onClick={() => setRevealRenderSecrets((v) => !v)}
                      >
                        {revealRenderSecrets ? <EyeOff size={12} /> : <Eye size={12} />}
                        {revealRenderSecrets ? 'Hide Values' : 'Reveal Values'}
                      </button>
                    </div>

                    <form className="env-upsert-form" onSubmit={(e) => void handleSaveRenderEnv(e)}>
                      <input
                        aria-label="Render env key"
                        type="text"
                        placeholder="ENV_KEY"
                        value={renderEnvKey}
                        onChange={(e) => setRenderEnvKey(e.target.value)}
                        required
                      />
                      <input
                        aria-label="Render env value"
                        type={revealRenderSecrets ? 'text' : 'password'}
                        placeholder="Value"
                        value={renderEnvValue}
                        onChange={(e) => setRenderEnvValue(e.target.value)}
                      />
                      <label className="checkbox-row">
                        <input
                          type="checkbox"
                          checked={renderEnvRedeploy}
                          onChange={(e) => setRenderEnvRedeploy(e.target.checked)}
                        />
                        <span>Redeploy</span>
                      </label>
                      <button className="action-button compact" type="submit" disabled={busyAction !== null}>
                        {busyAction === 'render-env-save' ? <LoaderCircle size={12} className="spinning" /> : <Plus size={12} />}
                        Save Var
                      </button>
                    </form>

                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Key</th>
                            <th>Value</th>
                            <th>Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {renderEnvVars.length === 0 ? (
                            <tr>
                              <td colSpan={3}>No Render environment variables found.</td>
                            </tr>
                          ) : (
                            renderEnvVars.map((envItem) => (
                              <tr key={envItem.key}>
                                <td><strong>{envItem.key}</strong></td>
                                <td>
                                  <code>{revealRenderSecrets ? (envItem.value || '""') : '••••••••'}</code>
                                </td>
                                <td className="db-row-actions">
                                  <button
                                    className="action-button secondary compact"
                                    type="button"
                                    onClick={() => {
                                      setRenderEnvKey(envItem.key)
                                      setRenderEnvValue(envItem.value)
                                    }}
                                  >
                                    <Pencil size={12} /> Edit
                                  </button>
                                  {confirmDeleteRenderKey === envItem.key ? (
                                    <>
                                      <button
                                        className="action-button danger compact"
                                        type="button"
                                        disabled={busyAction !== null}
                                        onClick={() => {
                                          setConfirmDeleteRenderKey(null)
                                          void runAction(
                                            `render-del-${envItem.key}`,
                                            () => deleteRenderEnvVar(envItem.key),
                                            `Deleted Render env var "${envItem.key}".`,
                                          )
                                        }}
                                      >
                                        Confirm
                                      </button>
                                      <button
                                        className="action-button secondary compact"
                                        type="button"
                                        onClick={() => setConfirmDeleteRenderKey(null)}
                                      >
                                        Cancel
                                      </button>
                                    </>
                                  ) : (
                                    <button
                                      className="action-button secondary compact"
                                      type="button"
                                      onClick={() => setConfirmDeleteRenderKey(envItem.key)}
                                    >
                                      <Trash2 size={12} />
                                    </button>
                                  )}
                                </td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
                </>
              )}
            </section>
          )}

          {(platformTab === 'all' || platformTab === 'vercel') && (
            <section className="panel hosting-section">
              <div className="panel-header">
                <div>
                  <span className="eyebrow">Vercel Frontend Project</span>
                  <h3>{vercelData?.deployments.project_id || 'Vercel Project'}</h3>
                </div>
                <div className="studio-toolbar-buttons">
                  {vercelData?.deployments.configured ? (
                    <>
                      <button
                        className="action-button compact"
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => void runAction('vercel-redeploy', () => redeployVercelProject(), 'Vercel redeploy triggered.')}
                      >
                        {busyAction === 'vercel-redeploy' ? <LoaderCircle size={13} className="spinning" /> : <Rocket size={13} />} Redeploy Latest
                      </button>
                    </>
                  ) : (
                    <Link className="action-button compact" to="/setup">
                      Configure Vercel
                    </Link>
                  )}
                </div>
              </div>

              {!vercelData?.deployments.configured ? (
                <div className="state-card">
                  <Cloud size={18} /> <span>Vercel API Token and Project ID are not configured yet. Add them in Connections &amp; Keys.</span>
                </div>
              ) : (
                <>
                  {(vercelData.deployments.error || vercelData.env_vars.error) && (
                    <div className="data-error studio-setup-banner" role="alert">
                      <span>{vercelData.deployments.error || vercelData.env_vars.error}</span>
                      <Link className="action-button secondary compact" to="/setup">
                        Update Vercel Token
                      </Link>
                    </div>
                  )}
                  <div className="hosting-two-col">
                  <div className="hosting-subpanel">
                    <div className="subpanel-head">
                      <h4><History size={15} /> Vercel Deployments ({vercelDeploys.length})</h4>
                      {vercelData.deployments.error && <span className="status-pill tone-critical">{vercelData.deployments.error}</span>}
                    </div>
                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Deployment</th>
                            <th>State</th>
                            <th>Target</th>
                            <th>Commit</th>
                            <th>Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {vercelDeploys.length === 0 ? (
                            <tr>
                              <td colSpan={5}>No Vercel deployments found.</td>
                            </tr>
                          ) : (
                            vercelDeploys.map((dep, idx) => {
                              const depId = dep.uid || dep.id || ''
                              return (
                                <tr key={depId || idx}>
                                  <td>
                                    {dep.url ? (
                                      <a href={dep.url.startsWith('http') ? dep.url : `https://${dep.url}`} target="_blank" rel="noreferrer">
                                        {depId.slice(0, 12)} <ExternalLink size={11} />
                                      </a>
                                    ) : (
                                      <code>{depId.slice(0, 12)}</code>
                                    )}
                                  </td>
                                  <td><span className={`status-pill ${deployStateTone(dep.state)}`}>{dep.state}</span></td>
                                  <td><span className="state-badge">{dep.target || 'preview'}</span></td>
                                  <td className="commit-cell" title={dep.commit_message || ''}>{dep.commit_message || dep.commit_sha?.slice(0, 8) || '—'}</td>
                                  <td className="db-row-actions">
                                    <button
                                      className="action-button secondary compact"
                                      type="button"
                                      disabled={busyAction !== null || !depId}
                                      onClick={() =>
                                        void runAction(
                                          `vc-redeploy-${depId}`,
                                          () => redeployVercelProject(depId),
                                          `Redeployed Vercel build ${depId}.`,
                                        )
                                      }
                                    >
                                      <Rocket size={12} /> Redeploy
                                    </button>
                                    {confirmActionKey === `vc-rb-${depId}` ? (
                                      <>
                                        <button
                                          className="action-button danger compact"
                                          type="button"
                                          disabled={busyAction !== null || !depId}
                                          onClick={() => {
                                            setConfirmActionKey(null)
                                            void runAction(
                                              `vc-rb-${depId}`,
                                              () => rollbackVercelDeployment(depId),
                                              `Promoted / rolled back Vercel production to ${depId}.`,
                                            )
                                          }}
                                        >
                                          Confirm
                                        </button>
                                        <button
                                          className="action-button secondary compact"
                                          type="button"
                                          onClick={() => setConfirmActionKey(null)}
                                        >
                                          Cancel
                                        </button>
                                      </>
                                    ) : (
                                      <button
                                        className="action-button secondary compact"
                                        type="button"
                                        disabled={busyAction !== null || !depId || dep.state !== 'READY'}
                                        onClick={() => setConfirmActionKey(`vc-rb-${depId}`)}
                                      >
                                        <RotateCcw size={12} /> Promote
                                      </button>
                                    )}
                                  </td>
                                </tr>
                              )
                            })
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div className="hosting-subpanel">
                    <div className="subpanel-head">
                      <h4><KeyRound size={15} /> Vercel Environment Variables ({vercelEnvVars.length})</h4>
                      <button
                        className="action-button secondary compact"
                        type="button"
                        onClick={() => setRevealVercelSecrets((v) => !v)}
                      >
                        {revealVercelSecrets ? <EyeOff size={12} /> : <Eye size={12} />}
                        {revealVercelSecrets ? 'Hide Values' : 'Reveal Values'}
                      </button>
                    </div>

                    <form className="vercel-env-form" onSubmit={(e) => void handleSaveVercelEnv(e)}>
                      <div className="env-upsert-form">
                        <input
                          aria-label="Vercel env key"
                          type="text"
                          placeholder="NEXT_PUBLIC_... or SECRET_KEY"
                          value={vercelEnvKey}
                          onChange={(e) => setVercelEnvKey(e.target.value)}
                          required
                        />
                        <input
                          aria-label="Vercel env value"
                          type={revealVercelSecrets ? 'text' : 'password'}
                          placeholder="Value"
                          value={vercelEnvValue}
                          onChange={(e) => setVercelEnvValue(e.target.value)}
                          required
                        />
                        <select
                          aria-label="Vercel env type"
                          value={vercelEnvType}
                          onChange={(e) => setVercelEnvType(e.target.value as 'encrypted' | 'sensitive' | 'plain')}
                        >
                          <option value="encrypted">encrypted</option>
                          <option value="sensitive">sensitive</option>
                          <option value="plain">plain</option>
                        </select>
                        <button className="action-button compact" type="submit" disabled={busyAction !== null || vercelTargets.length === 0}>
                          {busyAction === 'vercel-env-save' ? <LoaderCircle size={12} className="spinning" /> : <Plus size={12} />}
                          Save Var
                        </button>
                      </div>
                      <div className="vercel-env-targets">
                        <div className="target-checks">
                          {VERCEL_TARGET_OPTIONS.map((tgt) => (
                            <label key={tgt} className="checkbox-row">
                              <input
                                type="checkbox"
                                checked={vercelTargets.includes(tgt)}
                                onChange={() => toggleVercelTarget(tgt)}
                              />
                              <span>{tgt}</span>
                            </label>
                          ))}
                        </div>
                        <label className="checkbox-row">
                          <input
                            type="checkbox"
                            checked={vercelEnvRedeploy}
                            onChange={(e) => setVercelEnvRedeploy(e.target.checked)}
                          />
                          <span>Redeploy production after save</span>
                        </label>
                      </div>
                    </form>

                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Key</th>
                            <th>Targets</th>
                            <th>Value</th>
                            <th>Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {vercelEnvVars.length === 0 ? (
                            <tr>
                              <td colSpan={4}>No Vercel environment variables found.</td>
                            </tr>
                          ) : (
                            vercelEnvVars.map((envItem) => (
                              <tr key={envItem.id}>
                                <td>
                                  <strong>{envItem.key}</strong>
                                  <small className="muted-tag"> {envItem.type}</small>
                                </td>
                                <td>{(envItem.target ?? []).join(', ') || '—'}</td>
                                <td>
                                  {!envItem.decrypted && envItem.type === 'sensitive' ? (
                                    <span className="muted-tag">write-only secret</span>
                                  ) : (
                                    <code>{revealVercelSecrets ? (envItem.value || '""') : '••••••••'}</code>
                                  )}
                                </td>
                                <td className="db-row-actions">
                                  <button
                                    className="action-button secondary compact"
                                    type="button"
                                    onClick={() => populateVercelEdit(envItem)}
                                  >
                                    <Pencil size={12} /> Edit
                                  </button>
                                  {confirmDeleteVercelId === envItem.id ? (
                                    <>
                                      <button
                                        className="action-button danger compact"
                                        type="button"
                                        disabled={busyAction !== null}
                                        onClick={() => {
                                          setConfirmDeleteVercelId(null)
                                          void runAction(
                                            `vc-del-${envItem.id}`,
                                            () => deleteVercelEnvVar(envItem.id),
                                            `Deleted Vercel env var "${envItem.key}".`,
                                          )
                                        }}
                                      >
                                        Confirm
                                      </button>
                                      <button
                                        className="action-button secondary compact"
                                        type="button"
                                        onClick={() => setConfirmDeleteVercelId(null)}
                                      >
                                        Cancel
                                      </button>
                                    </>
                                  ) : (
                                    <button
                                      className="action-button secondary compact"
                                      type="button"
                                      onClick={() => setConfirmDeleteVercelId(envItem.id)}
                                    >
                                      <Trash2 size={12} />
                                    </button>
                                  )}
                                </td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
                </>
              )}
            </section>
          )}
        </div>
      )}
    </div>
  )
}
