import axios from 'axios'
import { useState, type FormEvent } from 'react'
import { Check, LoaderCircle, Save, Trash2 } from 'lucide-react'
import { deleteTarget, saveUnifiedConnections } from '../services/api'
import type { SentinelSettings, TargetConfig, UnifiedConnectionsPayload } from '../types/metrics'

interface ConnectionsSetupFormProps {
  settings: SentinelSettings
  submitLabel?: string
  onSaved: (updated: SentinelSettings) => void
}

function extractError(cause: unknown, fallback: string) {
  if (axios.isAxiosError(cause)) {
    const detail = (cause.response?.data as { detail?: unknown } | undefined)?.detail
    if (typeof detail === 'string' && detail.trim()) return detail
  }
  return cause instanceof Error ? cause.message : fallback
}

function SecretLabel({
  htmlFor,
  title,
  hint,
}: {
  htmlFor: string
  title: string
  hint?: string | null
}) {
  return (
    <div className="field-label-row">
      <label htmlFor={htmlFor}>{title}</label>
      {hint && <code className="secret-hint-chip">{hint}</code>}
    </div>
  )
}

export function ConnectionsSetupForm({
  settings,
  submitLabel = 'Save URLs & API keys',
  onSaved,
}: ConnectionsSetupFormProps) {
  const existingApi = settings.targets.find((t) => t.target_type === 'api')
  const existingWeb = settings.targets.find((t) => t.target_type === 'web')
  const extraTargets = settings.targets.filter(
    (t) => t.id !== existingApi?.id && t.id !== existingWeb?.id,
  )

  const [renderUrl, setRenderUrl] = useState(existingApi?.url ?? '')
  const [renderName, setRenderName] = useState(existingApi?.service_name ?? '')
  const [renderApiKey, setRenderApiKey] = useState('')
  const [renderServiceId, setRenderServiceId] = useState(settings.integrations.render.service_id)

  const [vercelUrl, setVercelUrl] = useState(existingWeb?.url ?? '')
  const [vercelName, setVercelName] = useState(existingWeb?.service_name ?? '')
  const [vercelToken, setVercelToken] = useState('')
  const [vercelProjectId, setVercelProjectId] = useState(settings.integrations.vercel.project_id)
  const [vercelTeamId, setVercelTeamId] = useState(settings.integrations.vercel.team_id)

  const [githubRepo, setGithubRepo] = useState(settings.integrations.github.repo)
  const [githubBranch, setGithubBranch] = useState(settings.integrations.github.base_branch || 'main')
  const [githubToken, setGithubToken] = useState('')

  const [supabaseAccessToken, setSupabaseAccessToken] = useState('')
  const [recoveryToken, setRecoveryToken] = useState('')

  const [saving, setSaving] = useState(false)
  const [removingId, setRemovingId] = useState<string | null>(null)
  const [confirmRemoveId, setConfirmRemoveId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(null)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setError(null)
    setSuccess(null)

    const trimmedRenderKey = renderApiKey.trim()
    const trimmedVercelToken = vercelToken.trim()
    if (trimmedRenderKey.startsWith('srv-')) {
      setError('Render API Key looks like a Render Service ID (srv-...). Paste srv-... into Render Service ID and use rnd_... for the API key.')
      return
    }
    if (trimmedVercelToken.startsWith('srv-') || trimmedVercelToken.startsWith('prj_')) {
      setError('Vercel API Token looks like a Service/Project ID rather than an account access token from vercel.com/account/tokens.')
      return
    }

    const payload: UnifiedConnectionsPayload = {
      render_url: renderUrl.trim() || undefined,
      render_service_name: renderName.trim() || undefined,
      vercel_url: vercelUrl.trim() || undefined,
      vercel_service_name: vercelName.trim() || undefined,
      render_service_id: renderServiceId.trim(),
      vercel_project_id: vercelProjectId.trim(),
      vercel_team_id: vercelTeamId.trim(),
      github_repo: githubRepo.trim(),
      github_base_branch: githubBranch.trim() || 'main',
    }
    if (trimmedRenderKey) payload.render_api_key = trimmedRenderKey
    if (trimmedVercelToken) payload.vercel_token = trimmedVercelToken
    if (githubToken.trim()) payload.github_token = githubToken.trim()
    if (supabaseAccessToken.trim()) payload.supabase_access_token = supabaseAccessToken.trim()
    if (recoveryToken.trim()) payload.recovery_token = recoveryToken.trim()

    setSaving(true)
    try {
      const updated = await saveUnifiedConnections(payload)
      setRenderApiKey('')
      setVercelToken('')
      setGithubToken('')
      setSupabaseAccessToken('')
      setRecoveryToken('')
      setSuccess('All website URLs and API keys have been saved and activated.')
      onSaved(updated)
    } catch (cause) {
      setError(extractError(cause, 'Unable to save connections.'))
    } finally {
      setSaving(false)
    }
  }

  const handleRemoveTarget = async (target: TargetConfig) => {
    setError(null)
    setSuccess(null)
    setConfirmRemoveId(null)
    setRemovingId(target.id)
    try {
      const updated = await deleteTarget(target.id)
      if (target.id === existingApi?.id) {
        setRenderUrl('')
        setRenderName('')
      }
      if (target.id === existingWeb?.id) {
        setVercelUrl('')
        setVercelName('')
      }
      onSaved(updated)
      setSuccess(`Removed target "${target.service_name}".`)
    } catch (cause) {
      setError(extractError(cause, 'Unable to remove target.'))
    } finally {
      setRemovingId(null)
    }
  }

  return (
    <form className="settings-form connections-form" autoComplete="off" onSubmit={(event) => void handleSubmit(event)}>
      <div className="integration-grid integration-grid-2x2">
        <div className="integration-card">
          <div className="integration-card-head">
            <div>
              <strong>Render (Backend URL &amp; API)</strong>
              <span className="card-subcaption">Service health, metrics &amp; restart/deploy control</span>
            </div>
            <span className={`state-badge ${existingApi && settings.integrations.render.configured ? 'healthy' : 'not-executed'}`}>
              {existingApi && settings.integrations.render.configured ? 'Connected' : existingApi ? 'URL only' : 'Not configured'}
            </span>
          </div>
          <div className="field-row-2">
            <div className="field-group">
              <label htmlFor="unified-render-url">Backend Website URL</label>
              <input
                id="unified-render-url"
                name="render_url"
                type="text"
                inputMode="url"
                autoComplete="off"
                placeholder="https://dont-trust-api.onrender.com"
                value={renderUrl}
                onChange={(e) => setRenderUrl(e.target.value)}
              />
            </div>
            <div className="field-group">
              <label htmlFor="unified-render-name">Display Name (optional)</label>
              <input
                id="unified-render-name"
                name="render_name"
                type="text"
                autoComplete="off"
                placeholder="Auto from URL host"
                value={renderName}
                onChange={(e) => setRenderName(e.target.value)}
              />
            </div>
          </div>
          <div className="field-row-2">
            <div className="field-group">
              <SecretLabel
                htmlFor="unified-render-key"
                title="Render API Key"
                hint={settings.integrations.render.api_key_hint}
              />
              <input
                id="unified-render-key"
                name="render_api_key"
                type="password"
                autoComplete="new-password"
                placeholder="rnd_... (keep existing if blank)"
                value={renderApiKey}
                onChange={(e) => setRenderApiKey(e.target.value)}
              />
            </div>
            <div className="field-group">
              <label htmlFor="unified-render-sid">Render Service ID</label>
              <input
                id="unified-render-sid"
                name="render_service_id"
                type="text"
                autoComplete="off"
                placeholder="srv-xxxxxxxxxxxx"
                value={renderServiceId}
                onChange={(e) => setRenderServiceId(e.target.value)}
              />
            </div>
          </div>
        </div>

        <div className="integration-card">
          <div className="integration-card-head">
            <div>
              <strong>Vercel (Frontend URL &amp; API)</strong>
              <span className="card-subcaption">Frontend availability, deployments &amp; env vars</span>
            </div>
            <span className={`state-badge ${existingWeb && settings.integrations.vercel.configured ? 'healthy' : 'not-executed'}`}>
              {existingWeb && settings.integrations.vercel.configured ? 'Connected' : existingWeb ? 'URL only' : 'Not configured'}
            </span>
          </div>
          <div className="field-row-2">
            <div className="field-group">
              <label htmlFor="unified-vercel-url">Frontend Website URL</label>
              <input
                id="unified-vercel-url"
                name="vercel_url"
                type="text"
                inputMode="url"
                autoComplete="off"
                placeholder="https://your-app.vercel.app"
                value={vercelUrl}
                onChange={(e) => setVercelUrl(e.target.value)}
              />
            </div>
            <div className="field-group">
              <label htmlFor="unified-vercel-name">Display Name (optional)</label>
              <input
                id="unified-vercel-name"
                name="vercel_name"
                type="text"
                autoComplete="off"
                placeholder="Auto from URL host"
                value={vercelName}
                onChange={(e) => setVercelName(e.target.value)}
              />
            </div>
          </div>
          <div className="field-group">
            <SecretLabel
              htmlFor="unified-vercel-token"
              title="Vercel API Token"
              hint={settings.integrations.vercel.token_hint}
            />
            <input
              id="unified-vercel-token"
              name="vercel_token"
              type="password"
              autoComplete="new-password"
              placeholder="vcp_... (leave blank to keep existing)"
              value={vercelToken}
              onChange={(e) => setVercelToken(e.target.value)}
            />
          </div>
          <div className="field-row-2">
            <div className="field-group">
              <label htmlFor="unified-vercel-pid">Vercel Project ID</label>
              <input
                id="unified-vercel-pid"
                name="vercel_project_id"
                type="text"
                autoComplete="off"
                placeholder="prj_xxxxxxxxxxxx"
                value={vercelProjectId}
                onChange={(e) => setVercelProjectId(e.target.value)}
              />
            </div>
            <div className="field-group">
              <label htmlFor="unified-vercel-tid">Vercel Team ID (optional)</label>
              <input
                id="unified-vercel-tid"
                name="vercel_team_id"
                type="text"
                autoComplete="off"
                placeholder="team_xxxxxxxxxxxx"
                value={vercelTeamId}
                onChange={(e) => setVercelTeamId(e.target.value)}
              />
            </div>
          </div>
        </div>

        <div className="integration-card">
          <div className="integration-card-head">
            <div>
              <strong>GitHub Repository (AI Fixes)</strong>
              <span className="card-subcaption">Code Studio browsing, commits &amp; autonomous fix PRs</span>
            </div>
            <span className={`state-badge ${settings.integrations.github.configured ? 'healthy' : 'not-executed'}`}>
              {settings.integrations.github.configured ? 'Connected' : 'Not configured'}
            </span>
          </div>
          <div className="field-row-2">
            <div className="field-group">
              <label htmlFor="unified-gh-repo">Repository (owner/repo)</label>
              <input
                id="unified-gh-repo"
                name="github_repo"
                type="text"
                autoComplete="off"
                placeholder="owner/repo or GitHub URL"
                value={githubRepo}
                onChange={(e) => setGithubRepo(e.target.value)}
              />
            </div>
            <div className="field-group">
              <label htmlFor="unified-gh-branch">Base Branch</label>
              <input
                id="unified-gh-branch"
                name="github_base_branch"
                type="text"
                autoComplete="off"
                placeholder="main"
                value={githubBranch}
                onChange={(e) => setGithubBranch(e.target.value)}
              />
            </div>
          </div>
          <div className="field-group">
            <SecretLabel
              htmlFor="unified-gh-token"
              title="Personal Access Token"
              hint={settings.integrations.github.token_hint}
            />
            <input
              id="unified-gh-token"
              name="github_token"
              type="password"
              autoComplete="new-password"
              placeholder="ghp_... / github_pat_... (keep existing if blank)"
              value={githubToken}
              onChange={(e) => setGithubToken(e.target.value)}
            />
          </div>
        </div>

        <div className="integration-card">
          <div className="integration-card-head">
            <div>
              <strong>Supabase &amp; Target Recovery</strong>
              <span className="card-subcaption">Management API schema discovery &amp; target heal endpoint</span>
            </div>
            <span className={`state-badge ${settings.integrations.supabase.configured ? 'healthy' : 'not-executed'}`}>
              {settings.integrations.supabase.configured ? 'DB Connected' : 'SQLite fallback'}
            </span>
          </div>
          <div className="field-group">
            <SecretLabel
              htmlFor="unified-sb-token"
              title="Supabase Access Token (optional)"
              hint={settings.integrations.supabase.access_token_hint}
            />
            <input
              id="unified-sb-token"
              name="supabase_access_token"
              type="password"
              autoComplete="new-password"
              placeholder="sbp_... for Management API health"
              value={supabaseAccessToken}
              onChange={(e) => setSupabaseAccessToken(e.target.value)}
            />
          </div>
          <div className="field-group">
            <SecretLabel
              htmlFor="unified-rec-token"
              title="Target Recovery Bearer Token (optional)"
              hint={settings.integrations.recovery_token_configured ? 'configured' : null}
            />
            <input
              id="unified-rec-token"
              name="recovery_token"
              type="password"
              autoComplete="new-password"
              placeholder="Sent in Authorization header to /recovery/execute"
              value={recoveryToken}
              onChange={(e) => setRecoveryToken(e.target.value)}
            />
          </div>
        </div>
      </div>

      {settings.targets.length > 0 && (
        <div className="tracked-targets-bar">
          <span>Active monitored targets:</span>
          <div className="tracked-targets-pills">
            {settings.targets.map((t) => (
              <span className="target-pill" key={t.id}>
                <strong>{t.service_name}</strong> ({t.target_type.toUpperCase()})
                {confirmRemoveId === t.id ? (
                  <>
                    <button
                      type="button"
                      className="pill-confirm-btn"
                      onClick={() => void handleRemoveTarget(t)}
                      disabled={removingId === t.id}
                    >
                      Remove
                    </button>
                    <button
                      type="button"
                      className="pill-cancel-btn"
                      onClick={() => setConfirmRemoveId(null)}
                    >
                      Cancel
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    title={`Remove ${t.service_name}`}
                    onClick={() => setConfirmRemoveId(t.id)}
                    disabled={removingId === t.id}
                  >
                    {removingId === t.id ? <LoaderCircle size={12} className="spinning" /> : <Trash2 size={12} />}
                  </button>
                )}
              </span>
            ))}
            {extraTargets.length > 0 && <small>{extraTargets.length} additional target(s)</small>}
          </div>
        </div>
      )}

      {error && <div className="data-error settings-feedback" role="alert">{error}</div>}
      {success && <div className="success-banner settings-feedback" role="status"><Check size={15} /><span>{success}</span></div>}

      <div className="form-actions">
        <button className="action-button" type="submit" disabled={saving}>
          {saving ? <LoaderCircle size={14} className="spinning" /> : <Save size={14} />}
          {saving ? 'Saving & probing…' : submitLabel}
        </button>
      </div>
    </form>
  )
}
