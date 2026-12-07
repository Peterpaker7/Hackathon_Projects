export interface TargetConfig {
  id: string
  service_name: string
  url: string
  target_type: 'api' | 'web'
}

export interface StatusResponse {
  status?: 'starting' | 'running'
  service_name?: string
  target_url?: string
  target_type?: 'api' | 'web'
  http_status?: number
  collected_at?: string
  monitoring_error?: string
  cpu_percent: number | null
  memory_mb: number | null
  p95_latency_ms: number | null
  monitoring_latency_ms: number | null
  is_healthy: boolean
  targets?: StatusResponse[]
}

export type ConnectionState = 'connecting' | 'connected' | 'disconnected'

export interface MetricRecord extends StatusResponse {
  id: string | number
  service_name: string
  recorded_at: string
}

export interface Incident {
  id: string
  incident_type: string
  severity: string
  description: string
  status: string
  service_name: string
  created_at: string
  resolved_at?: string | null
}

export interface InvestigationReport {
  summary?: string
  root_cause?: string
  confidence?: number | null
  severity?: string
  evidence?: Array<{ source: string; observation: string; relevance?: string }>
  hypotheses?: string[]
  recommended_action?: {
    action?: string
    reason?: string
    risk?: string
    requires_approval?: boolean
    env_patch?: { key?: string; value?: string; target?: string[]; redeploy?: boolean }
    fix_patch?: { title?: string; description?: string; file_changes?: Array<{ path: string }> }
    mcp_params?: { server?: string; tool?: string }
  }
  tools_used?: string[]
  model_used?: string
  healing_suggestions?: {
    short_term: HealingSuggestionItem[]
    long_term: HealingSuggestionItem[]
  }
  limitations?: string[]
  decision?: { allowed: boolean; requires_approval: boolean; status?: string; reason?: string }
  recovery_execution?: RecoveryExecution | null
  recovery_verification?: RecoveryVerification | null
  [key: string]: unknown
}

export interface Investigation {
  id: string
  incident_id: string
  model_used?: string
  summary?: string
  root_cause?: string
  confidence?: number | null
  report: InvestigationReport
  created_at: string
}

export interface InvestigationRunResult {
  status: string
  incident_id: string
  investigation: InvestigationReport
  decision: {
    allowed: boolean
    requires_approval: boolean
    status?: string
    reason?: string
  }
  saved: boolean
  recovery?: RecoveryExecution | { executed?: boolean; status?: string; action?: string } | null
  verification?: RecoveryVerification | null
}

export interface ServiceStatus {
  id?: string
  service_name: string
  url?: string
  target_type?: 'api' | 'web'
  status: 'healthy' | 'unhealthy'
  checked_at?: string
  health: {
    http_status?: number
    is_healthy?: boolean
    response?: string
    error?: string
  }
  metrics: StatusResponse
}

export interface LogEntry {
  endpoint?: string
  error?: string | null
  kind?: string
  latency_ms?: number
  method?: string
  request_id?: string
  status?: number
  ts?: string
  event_type?: string
  detail?: unknown
}

export interface HealingSuggestionItem {
  title: string
  action: string
  description: string
  impact?: string
  risk?: 'low' | 'medium' | 'high' | string
}

export interface ErrorPatternItem {
  pattern: string
  count: number
  severity: string
  endpoints?: string[]
  likely_cause?: string
}

export interface AffectedEndpointStat {
  method: string
  endpoint: string
  total_count: number
  error_count: number
  slow_count: number
  avg_latency_ms: number | null
  max_latency_ms: number | null
  sample_error?: string | null
}

export interface ErrorLogsSummaryResult {
  ok: boolean
  service_name: string
  total_logs: number
  error_count: number
  slow_count: number
  status_breakdown: {
    '2xx': number
    '3xx': number
    '4xx': number
    '5xx': number
    other?: number
  }
  headline?: string
  summary?: string
  error_patterns: ErrorPatternItem[]
  affected_endpoints: AffectedEndpointStat[]
  recent_errors: LogEntry[]
  healing_suggestions: {
    short_term: HealingSuggestionItem[]
    long_term: HealingSuggestionItem[]
  }
  model_used?: string | null
  error?: string | null
}

export interface RecentLogs {
  count?: number
  events?: LogEntry[]
  items?: LogEntry[]
  requests?: LogEntry[]
  error?: string
}

export interface AuditEvent {
  id: string
  event_type: string
  occurred_at?: string
  description?: string
  service_name?: string
  severity?: string
  incident_id?: string
  model_used?: string
}

export interface RecoveryExecution {
  success: boolean
  action?: string
  approved?: boolean
  approved_by?: string
  auto_executed?: boolean
  executed_at?: string
  error?: string
  pr_url?: string
  pr_number?: number
  branch?: string
  result?: Record<string, unknown>
}

export interface RecoveryVerification {
  verified: boolean
  kind?: string
  pr_url?: string
  attempt?: number
  reason?: string
  health?: Record<string, unknown>
}

export interface RecoveryItem {
  id: string
  incident_id: string
  created_at?: string
  summary?: string
  recommended_action: {
    action?: string
    reason?: string
    risk?: string
    requires_approval?: boolean
  }
  decision: {
    allowed: boolean
    action?: string
    requires_approval: boolean
    status?: string
    reason?: string
  }
  execution_status: 'not_executed' | 'awaiting_approval' | 'executed' | 'failed'
  auto_executed?: boolean
  recovery_execution?: RecoveryExecution | null
  verification?: RecoveryVerification | null
}

export type ActionMode = 'auto' | 'approval' | 'disabled'

export interface HealingPolicy {
  auto_heal_enabled: boolean
  cooldown_seconds: number
  action_modes: Record<string, ActionMode>
}

export interface IntegrationsPublic {
  render: {
    configured: boolean
    api_key_configured: boolean
    api_key_hint?: string | null
    service_id: string
  }
  vercel: {
    configured: boolean
    token_configured: boolean
    token_hint?: string | null
    project_id: string
    team_id: string
  }
  github: {
    configured: boolean
    token_configured: boolean
    token_hint?: string | null
    repo: string
    base_branch: string
  }
  supabase: {
    configured: boolean
    access_token_configured: boolean
    access_token_hint?: string | null
    target_configured?: boolean
    target_url?: string
    target_key_hint?: string | null
  }
  recovery_token_configured: boolean
}

export interface IntegrationsUpdatePayload {
  render_api_key?: string
  render_service_id?: string
  vercel_token?: string
  vercel_project_id?: string
  vercel_team_id?: string
  github_token?: string
  github_repo?: string
  github_base_branch?: string
  supabase_access_token?: string
  recovery_token?: string
}

export interface McpServerConfig {
  id: string
  name: string
  transport: 'http' | 'stdio'
  url: string
  command: string
  args: string[]
  enabled: boolean
  auto_approve_tools: boolean
  auth_token_configured: boolean
  auth_token_hint?: string | null
}

export interface McpServerUpsertPayload {
  id?: string
  name: string
  transport: 'http' | 'stdio'
  url?: string
  command?: string
  args?: string[]
  auth_token?: string
  enabled?: boolean
  auto_approve_tools?: boolean
}

export interface McpDiscoveryResult {
  success: boolean
  server?: string
  error?: string
  tools?: Array<{ name: string; description?: string }>
}

export interface SentinelThresholds {
  cpu_warning: number
  cpu_critical: number
  latency_warning_ms: number
  latency_critical_ms: number
}

export interface TargetUpsertPayload {
  url: string
  service_name?: string
  target_type?: 'api' | 'web'
  id?: string
}

export interface EnvAuditFinding {
  platform: string
  key: string
  severity: string
  issue: string
  suggestion?: string
  suggested_value?: string
}

export interface EnvVarPreview {
  key: string
  value_preview: string
  sensitive: boolean
  type?: string
  target?: string[]
}

export interface EnvAuditResult {
  render: {
    configured: boolean
    error?: string | null
    count: number
    env_vars: EnvVarPreview[]
  }
  vercel: {
    configured: boolean
    error?: string | null
    count: number
    env_vars: EnvVarPreview[]
  }
  checked_repo_examples: string[]
  findings: EnvAuditFinding[]
  summary: {
    total_issues: number
    critical: number
    high: number
    medium: number
    low: number
  }
}

export interface AuthInfo {
  auth_required: boolean
  using_default_credentials: boolean
  default_username?: string | null
}

export interface AuthSession {
  token: string
  username: string
  expires_at: string
}

export interface UnifiedConnectionsPayload {
  render_url?: string
  render_service_name?: string
  vercel_url?: string
  vercel_service_name?: string
  render_api_key?: string
  render_service_id?: string
  vercel_token?: string
  vercel_project_id?: string
  vercel_team_id?: string
  github_token?: string
  github_repo?: string
  github_base_branch?: string
  supabase_access_token?: string
  recovery_token?: string
}

export interface SentinelSettings {
  setup_completed?: boolean
  service_name: string
  monitoring_interval_seconds: number
  target_configured: boolean
  targets: TargetConfig[]
  llm_configured: boolean
  storage_backend: 'supabase' | 'sqlite'
  storage_note?: string | null
  config_storage_backend?: 'supabase' | 'sqlite'
  config_storage_note?: string | null
  primary_model: string
  fallback_model: string
  thresholds: SentinelThresholds
  healing_policy: HealingPolicy
  integrations: IntegrationsPublic
  mcp_servers: McpServerConfig[]
}

export interface CodeBranch {
  name: string
  sha: string
  protected?: boolean
}

export interface CodeBranchesResult {
  ok: boolean
  configured?: boolean
  repo?: string
  default_branch?: string
  branches: CodeBranch[]
  error?: string | null
}

export interface CodeTreeFile {
  path: string
  size?: number | null
  sha?: string
  type?: string
}

export interface CodeTreeResult {
  ok: boolean
  configured?: boolean
  repo?: string
  ref?: string
  truncated?: boolean
  files: CodeTreeFile[]
  error?: string | null
}

export interface CodeFileResult {
  ok: boolean
  configured?: boolean
  path: string
  ref?: string
  sha?: string
  content: string
  size?: number
  html_url?: string
  error?: string | null
}

export interface CodeCommitResult {
  ok: boolean
  path?: string
  branch?: string
  base_branch?: string
  commit_sha?: string
  content_sha?: string
  html_url?: string
  pr_number?: number
  pr_url?: string
  error?: string | null
}

export interface CodeIssue {
  id?: string
  line?: number
  line_start?: number
  end_line?: number
  line_end?: number
  severity: 'critical' | 'high' | 'medium' | 'low' | 'info' | string
  category?: string
  title: string
  explanation: string
  vulnerable_code?: string
  vulnerable_snippet?: string
  stronger_alternative: string
  replacement_line?: string
  fixed_code?: string
  source?: 'static' | 'ai' | string
}

export interface CodeAnalysisResult {
  ok: boolean
  path: string
  summary: string
  score?: number | null
  model?: string | null
  issues: CodeIssue[]
  patched_content?: string | null
  error?: string | null
}

export interface CodeAssistResult {
  ok: boolean
  path: string
  summary: string
  explanation?: string
  changes_summary?: string[]
  updated_content: string
  model?: string | null
  error?: string | null
}

export type DbSource = 'primary' | 'target'

export interface DbColumn {
  name: string
  type: string
  format?: string
  nullable?: boolean
  primary_key?: boolean
  default?: unknown
}

export interface DbTableSchema {
  name: string
  primary_key: string | null
  row_count?: number | null
  columns: DbColumn[]
}

export interface SupabaseProjectRef {
  id: string
  name: string
  region?: string
}

export interface DbTablesResult {
  ok: boolean
  source: DbSource
  backend?: string
  configured?: boolean
  target_url?: string
  project_ref?: string
  project_name?: string
  projects?: SupabaseProjectRef[]
  tables: DbTableSchema[]
  error?: string | null
}

export interface DbRowsResult {
  ok: boolean
  source: DbSource
  table: string
  primary_key: string | null
  columns: DbColumn[]
  rows: Record<string, unknown>[]
  total?: number | null
  limit: number
  offset: number
  error?: string | null
}

export interface DbMutationResult {
  ok: boolean
  source?: DbSource
  table?: string
  row?: Record<string, unknown>
  deleted?: boolean
  error?: string | null
}

export interface RenderDeployItem {
  id: string
  status: string
  commit_id?: string | null
  commit_message?: string | null
  trigger?: string | null
  created_at?: string | null
  updated_at?: string | null
  finished_at?: string | null
}

export interface RenderEnvVar {
  key: string
  value: string
}

export interface VercelDeployItem {
  uid: string
  id?: string
  name?: string
  url?: string
  state: string
  target?: string | null
  created_at?: string | number | null
  commit_message?: string | null
  commit_sha?: string | null
}

export interface VercelEnvVar {
  id: string
  key: string
  value: string
  type: 'encrypted' | 'sensitive' | 'plain' | 'secret' | string
  target: string[]
  decrypted?: boolean
  updated_at?: string | number | null
}

export interface HostingOverviewResult {
  render: {
    status: {
      ok: boolean
      configured: boolean
      service_id?: string
      name?: string
      suspended?: string | boolean
      service_type?: string
      url?: string
      repo?: string
      branch?: string
      error?: string | null
    }
    deploys: {
      ok: boolean
      configured?: boolean
      deploys?: RenderDeployItem[]
      error?: string | null
    }
    env_vars: {
      ok: boolean
      configured?: boolean
      env_vars?: RenderEnvVar[]
      error?: string | null
    }
  }
  vercel: {
    deployments: {
      ok: boolean
      configured: boolean
      project_id?: string
      deployments?: VercelDeployItem[]
      error?: string | null
    }
    env_vars: {
      ok: boolean
      configured?: boolean
      env_vars?: VercelEnvVar[]
      error?: string | null
    }
  }
}

export interface HostingActionResult {
  ok: boolean
  message?: string
  deploy_id?: string
  deployment_id?: string
  url?: string
  status?: string
  redeploy?: Record<string, unknown> | null
  error?: string | null
}
