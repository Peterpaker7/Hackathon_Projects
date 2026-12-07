import axios, { type InternalAxiosRequestConfig } from 'axios'
import type {
  AuditEvent,
  AuthInfo,
  AuthSession,
  EnvAuditResult,
  ErrorLogsSummaryResult,
  HealingPolicy,
  Incident,
  IntegrationsUpdatePayload,
  Investigation,
  InvestigationRunResult,
  McpDiscoveryResult,
  McpServerUpsertPayload,
  MetricRecord,
  RecentLogs,
  RecoveryItem,
  SentinelSettings,
  SentinelThresholds,
  ServiceStatus,
  StatusResponse,
  TargetUpsertPayload,
  UnifiedConnectionsPayload,
} from '../types/metrics'

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

const TOKEN_STORAGE_KEY = 'sentinel_auth_token'
const USER_STORAGE_KEY = 'sentinel_auth_user'

let unauthorizedHandler: (() => void) | null = null

export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorizedHandler = handler
}

export function getAuthToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY)
  } catch {
    return null
  }
}

export function getAuthUsername(): string | null {
  try {
    return window.localStorage.getItem(USER_STORAGE_KEY)
  } catch {
    return null
  }
}

export function setAuthSession(token: string, username: string) {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token)
    window.localStorage.setItem(USER_STORAGE_KEY, username)
  } catch {
    // ignore storage failures in restricted contexts
  }
}

export function clearAuthSession() {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY)
    window.localStorage.removeItem(USER_STORAGE_KEY)
  } catch {
    // ignore storage failures
  }
}

export const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 25000,
})

interface RetryableConfig extends InternalAxiosRequestConfig {
  _retried?: boolean
}

function isTransientGatewayOrNetworkError(error: unknown): boolean {
  if (!axios.isAxiosError(error)) return false
  if (!error.response) return true
  return error.response.status === 502 || error.response.status === 503 || error.response.status === 504
}

api.interceptors.request.use((config) => {
  const token = getAuthToken()
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    if (axios.isAxiosError(error) && error.response?.status === 401) {
      const reqUrl = String(error.config?.url ?? '')
      if (!reqUrl.includes('/auth/login') && !reqUrl.includes('/auth/info')) {
        clearAuthSession()
        unauthorizedHandler?.()
      }
      return Promise.reject(error)
    }

    const reqConfig = error?.config as RetryableConfig | undefined
    const method = String(reqConfig?.method ?? 'get').toUpperCase()
    if (reqConfig && method === 'GET' && !reqConfig._retried && isTransientGatewayOrNetworkError(error)) {
      reqConfig._retried = true
      await new Promise((resolve) => window.setTimeout(resolve, 1200))
      return api.request(reqConfig)
    }

    return Promise.reject(error)
  },
)

export const getAuthInfo = () => api.get<AuthInfo>('/auth/info', { timeout: 30000 }).then(({ data }) => data)
export const loginOperator = async (username: string, password: string): Promise<AuthSession> => {
  try {
    const { data } = await api.post<AuthSession>('/auth/login', { username, password }, { timeout: 30000 })
    return data
  } catch (cause) {
    if (isTransientGatewayOrNetworkError(cause)) {
      await new Promise((resolve) => window.setTimeout(resolve, 1000))
      const { data } = await api.post<AuthSession>('/auth/login', { username, password }, { timeout: 30000 })
      return data
    }
    throw cause
  }
}
export const getCurrentUser = () =>
  api.get<{ authenticated: boolean; username: string }>('/auth/me', { timeout: 30000 }).then(({ data }) => data)

export const getStatus = () => api.get<StatusResponse>('/status').then(({ data }) => data)
export const getServices = () => api.get<ServiceStatus[]>('/services').then(({ data }) => data)
export const getMetrics = (limit = 100, serviceName?: string) =>
  api.get<MetricRecord[]>('/metrics', {
    params: serviceName ? { limit, service_name: serviceName } : { limit },
  }).then(({ data }) => data)
export const getLogs = (limit = 50, serviceName?: string) =>
  api.get<RecentLogs>('/logs', {
    params: serviceName ? { limit, service_name: serviceName } : { limit },
  }).then(({ data }) => data)
export const summarizeErrorLogs = (limit = 100, serviceName?: string) =>
  api
    .post<ErrorLogsSummaryResult>(
      '/logs/summarize',
      { limit, service_name: serviceName || undefined },
      { timeout: 90000 },
    )
    .then(({ data }) => data)
export const getIncidents = (limit = 100) => api.get<Incident[]>('/incidents', { params: { limit } }).then(({ data }) => data)
export const getInvestigations = (incidentId: string) => api.get<Investigation[]>(`/incidents/${encodeURIComponent(incidentId)}/investigations`).then(({ data }) => data)
export const investigateIncident = (incidentId: string) => api.post<InvestigationRunResult>(`/incidents/${encodeURIComponent(incidentId)}/investigate`, undefined, { timeout: 120000 }).then(({ data }) => data)
export const getAudit = (limit = 100) => api.get<AuditEvent[]>('/audit', { params: { limit } }).then(({ data }) => data)
export const getRecovery = (limit = 100) => api.get<RecoveryItem[]>('/recovery', { params: { limit } }).then(({ data }) => data)
export const approveRecovery = (investigationId: string) => api.post<RecoveryItem>(`/recovery/${encodeURIComponent(investigationId)}/approve`, { approved: true }, { timeout: 120000 }).then(({ data }) => data)
export const getSettings = () => api.get<SentinelSettings>('/settings').then(({ data }) => data)
export const saveUnifiedConnections = (payload: UnifiedConnectionsPayload) =>
  api.put<SentinelSettings>('/settings/connections', payload, { timeout: 25000 }).then(({ data }) => data)
export const completeSetup = () =>
  api.post<SentinelSettings>('/settings/complete-setup').then(({ data }) => data)
export const updateThresholds = (thresholds: SentinelThresholds) =>
  api.put<SentinelSettings>('/settings/thresholds', thresholds).then(({ data }) => data)
export const upsertTarget = (payload: TargetUpsertPayload) =>
  api.post<SentinelSettings>('/settings/targets', payload, { timeout: 20000 }).then(({ data }) => data)
export const deleteTarget = (targetId: string) =>
  api.delete<SentinelSettings>(`/settings/targets/${encodeURIComponent(targetId)}`).then(({ data }) => data)
export const updateHealingPolicy = (payload: Partial<HealingPolicy>) =>
  api.put<SentinelSettings>('/settings/healing-policy', payload).then(({ data }) => data)
export const updateIntegrations = (payload: IntegrationsUpdatePayload) =>
  api.put<SentinelSettings>('/settings/integrations', payload).then(({ data }) => data)
export const upsertMcpServer = (payload: McpServerUpsertPayload) =>
  api.post<SentinelSettings>('/settings/mcp-servers', payload).then(({ data }) => data)
export const deleteMcpServer = (serverId: string) =>
  api.delete<SentinelSettings>(`/settings/mcp-servers/${encodeURIComponent(serverId)}`).then(({ data }) => data)
export const discoverMcpTools = (serverId: string) =>
  api.post<McpDiscoveryResult>(`/settings/mcp-servers/${encodeURIComponent(serverId)}/discover`, undefined, { timeout: 20000 }).then(({ data }) => data)
export const runEnvAudit = () =>
  api.get<EnvAuditResult>('/integrations/env-audit', { timeout: 25000 }).then(({ data }) => data)

import type {
  CodeAnalysisResult,
  CodeAssistResult,
  CodeBranchesResult,
  CodeCommitResult,
  CodeFileResult,
  CodeTreeResult,
  DbMutationResult,
  DbRowsResult,
  DbSource,
  DbTablesResult,
  HostingActionResult,
  HostingOverviewResult,
} from '../types/metrics'

// Code Studio APIs
export const fetchCodeBranches = () =>
  api.get<CodeBranchesResult>('/code/branches', { timeout: 20000 }).then(({ data }) => data)
export const fetchCodeTree = (ref?: string) =>
  api.get<CodeTreeResult>('/code/tree', { params: ref ? { ref } : undefined, timeout: 25000 }).then(({ data }) => data)
export const fetchCodeFile = (path: string, ref?: string) =>
  api.get<CodeFileResult>('/code/file', { params: ref ? { path, ref } : { path }, timeout: 20000 }).then(({ data }) => data)
export const commitCodeFile = (payload: {
  path: string
  content: string
  message?: string
  branch?: string
  base_branch?: string
  sha?: string
  mode?: 'commit' | 'pr'
  pr_title?: string
  pr_description?: string
}) => api.post<CodeCommitResult>('/code/commit', payload, { timeout: 30000 }).then(({ data }) => data)
export const analyzeCodeFile = (path: string, content: string) =>
  api.post<CodeAnalysisResult>('/code/analyze', { path, content }, { timeout: 90000 }).then(({ data }) => data)
export const assistCodeEdit = (path: string, content: string, instruction: string) =>
  api.post<CodeAssistResult>('/code/assist', { path, content, instruction }, { timeout: 120000 }).then(({ data }) => data)

// Database Studio APIs
export const fetchDatabaseTables = (source: DbSource = 'primary', projectRef = '') =>
  api
    .get<DbTablesResult>('/database/tables', {
      params: projectRef ? { source, project_ref: projectRef } : { source },
      timeout: 25000,
    })
    .then(({ data }) => data)
export const fetchDatabaseRows = (
  table: string,
  limit = 50,
  offset = 0,
  source: DbSource = 'primary',
  projectRef = '',
) =>
  api
    .get<DbRowsResult>(`/database/tables/${encodeURIComponent(table)}/rows`, {
      params: projectRef ? { limit, offset, source, project_ref: projectRef } : { limit, offset, source },
      timeout: 20000,
    })
    .then(({ data }) => data)
export const insertDatabaseRow = (
  table: string,
  row: Record<string, unknown>,
  source: DbSource = 'primary',
  projectRef = '',
) =>
  api
    .post<DbMutationResult>(
      `/database/tables/${encodeURIComponent(table)}/rows`,
      { row, source, project_ref: projectRef },
      { timeout: 20000 },
    )
    .then(({ data }) => data)
export const updateDatabaseRow = (
  table: string,
  pk_column: string,
  pk_value: unknown,
  changes: Record<string, unknown>,
  source: DbSource = 'primary',
  projectRef = '',
) =>
  api
    .put<DbMutationResult>(
      `/database/tables/${encodeURIComponent(table)}/rows`,
      { pk_column, pk_value, changes, source, project_ref: projectRef },
      { timeout: 20000 },
    )
    .then(({ data }) => data)
export const deleteDatabaseRow = (
  table: string,
  pk_column: string,
  pk_value: string | number,
  source: DbSource = 'primary',
  projectRef = '',
) =>
  api
    .delete<DbMutationResult>(`/database/tables/${encodeURIComponent(table)}/rows`, {
      params: projectRef
        ? { pk_column, pk_value: String(pk_value), source, project_ref: projectRef }
        : { pk_column, pk_value: String(pk_value), source },
      timeout: 20000,
    })
    .then(({ data }) => data)
export const saveTargetSupabaseConfig = (payload: { url?: string; service_key?: string }) =>
  api.put<{ ok: boolean; supabase: Record<string, unknown> }>('/database/target-config', payload, { timeout: 15000 }).then(({ data }) => data)

// Hosting & Env APIs
export const fetchHostingOverview = () =>
  api.get<HostingOverviewResult>('/hosting/overview', { timeout: 30000 }).then(({ data }) => data)
export const restartRenderService = () =>
  api.post<HostingActionResult>('/hosting/render/restart', undefined, { timeout: 30000 }).then(({ data }) => data)
export const redeployRenderService = (clear_cache = false) =>
  api.post<HostingActionResult>('/hosting/render/redeploy', { clear_cache }, { timeout: 30000 }).then(({ data }) => data)
export const rollbackRenderService = (deploy_id?: string) =>
  api.post<HostingActionResult>('/hosting/render/rollback', { deploy_id: deploy_id || undefined }, { timeout: 30000 }).then(({ data }) => data)
export const upsertRenderEnvVar = (key: string, value: string, redeploy = true) =>
  api.put<HostingActionResult>('/hosting/render/env', { key, value, redeploy }, { timeout: 30000 }).then(({ data }) => data)
export const deleteRenderEnvVar = (key: string) =>
  api.delete<HostingActionResult>(`/hosting/render/env/${encodeURIComponent(key)}`, { timeout: 30000 }).then(({ data }) => data)
export const redeployVercelProject = (deployment_id?: string) =>
  api.post<HostingActionResult>('/hosting/vercel/redeploy', { deployment_id: deployment_id || undefined }, { timeout: 30000 }).then(({ data }) => data)
export const rollbackVercelDeployment = (deploy_id?: string) =>
  api.post<HostingActionResult>('/hosting/vercel/rollback', { deploy_id: deploy_id || undefined }, { timeout: 30000 }).then(({ data }) => data)
export const upsertVercelEnvVar = (
  key: string,
  value: string,
  target: string[] = ['production', 'preview'],
  env_type = 'encrypted',
  redeploy = true,
) =>
  api
    .put<HostingActionResult>('/hosting/vercel/env', { key, value, target, env_type, redeploy }, { timeout: 30000 })
    .then(({ data }) => data)
export const deleteVercelEnvVar = (env_id: string) =>
  api.delete<HostingActionResult>(`/hosting/vercel/env/${encodeURIComponent(env_id)}`, { timeout: 30000 }).then(({ data }) => data)
