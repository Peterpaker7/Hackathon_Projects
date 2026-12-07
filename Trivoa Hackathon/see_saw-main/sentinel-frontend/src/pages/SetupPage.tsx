import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Globe, LoaderCircle } from 'lucide-react'
import { ConnectionsSetupForm } from '../components/ConnectionsSetupForm'
import { completeSetup } from '../services/api'
import type { SentinelSettings } from '../types/metrics'

interface SetupPageProps {
  settings: SentinelSettings
  onSettingsUpdated: (updated: SentinelSettings) => void
}

export function SetupPage({ settings, onSettingsUpdated }: SetupPageProps) {
  const navigate = useNavigate()
  const [skipping, setSkipping] = useState(false)

  const handleSaved = (updated: SentinelSettings) => {
    onSettingsUpdated(updated)
    navigate('/')
  }

  const handleSkip = async () => {
    setSkipping(true)
    try {
      const updated = await completeSetup()
      onSettingsUpdated(updated)
    } catch {
      // Proceed even if completeSetup fails transiently
    } finally {
      setSkipping(false)
      navigate('/')
    }
  }

  return (
    <div className="page-content">
      <div className="page-title-row">
        <div>
          <span className="eyebrow">Project onboarding</span>
          <h2>Connect your stack (URLs &amp; API keys)</h2>
          <p>Configure Render, Vercel, GitHub, and Supabase URLs and API credentials in one place for monitoring and self-healing.</p>
        </div>
        <button className="action-button secondary" type="button" onClick={() => void handleSkip()} disabled={skipping}>
          {skipping ? <LoaderCircle size={14} className="spinning" /> : <ArrowRight size={14} />}
          Enter dashboard
        </button>
      </div>

      <section className="panel config-panel setup-panel">
        <div className="panel-header setup-panel-header">
          <div>
            <span className="eyebrow">Single-step setup</span>
            <h3>Website URLs &amp; Platform API Keys</h3>
          </div>
          <Globe size={18} />
        </div>
        <ConnectionsSetupForm
          key={`${settings.targets.map((t) => t.url).join('|')}-${settings.integrations.render.service_id}-${settings.integrations.vercel.project_id}-${settings.integrations.github.repo}`}
          settings={settings}
          submitLabel="Save & enter dashboard"
          onSaved={handleSaved}
        />
      </section>
    </div>
  )
}
