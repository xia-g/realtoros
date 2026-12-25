import { handleSessionExpired } from './form-draft'

// Relative by default so the Next.js rewrite (/api/v1/* -> backend) is used in
// every environment; NEXT_PUBLIC_API_URL points at the backend directly.
const API_URL = process.env.NEXT_PUBLIC_API_URL || ''

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
    this.name = 'ApiError'
  }
}

export function isTokenExpired(token: string, skewSeconds = 30): boolean {
  // The backend answers 403 (not 401) for a missing or invalid bearer, so a stale
  // token in localStorage would surface as "Authentication required" on every
  // screen instead of sending the operator back to the login form. Check the JWT
  // expiry locally before the request leaves the browser.
  try {
    const payload = token.split('.')[1]
    if (!payload) return true
    const json = JSON.parse(
      decodeURIComponent(
        atob(payload.replace(/-/g, '+').replace(/_/g, '/'))
          .split('')
          .map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2))
          .join(''),
      ),
    ) as { exp?: number }
    if (!json.exp) return false
    return json.exp * 1000 <= Date.now() + skewSeconds * 1000
  } catch {
    return false
  }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {  const token = getAuthToken()
  const organizationId = getOrganizationId()

  if (token && isTokenExpired(token)) {
    if (typeof window !== 'undefined') handleSessionExpired(window.location.pathname)
    throw new ApiError(401, 'AUTH_EXPIRED')
  }

  // Multipart uploads must let the browser set the boundary itself.
  const isFormData =
    typeof FormData !== 'undefined' && options?.body instanceof FormData

  const headers: HeadersInit = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(organizationId ? { 'X-Organization-ID': organizationId } : {}),
    ...options?.headers,
  }

  const res = await fetch(`${API_URL}${path}`, { ...options, headers })
  if (!res.ok) {
    // 401 on a request that carried a token means the session expired (P0-C3):
    // snapshot the screen before anything navigates away, then surface it.
    if (token && typeof window !== 'undefined' && res.status === 401) {
      handleSessionExpired(window.location.pathname)
    }
    // The API signals a missing/expired bearer with 403 and this exact wording.
    if (token && typeof window !== 'undefined' && res.status === 403 && /Authentication required|Bearer token/i.test(await res.clone().text())) {
      handleSessionExpired(window.location.pathname)
    }
    const body = await res.text()
    let message = body || res.statusText
    try {
      const parsed = JSON.parse(body)
      message = parsed?.error?.message || parsed?.detail || message
    } catch {
      // non-JSON error body — keep the raw text
    }
    throw new ApiError(res.status, message)
  }
  const text = await res.text()
  return (text ? JSON.parse(text) : null) as T
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PUT', body: body ? JSON.stringify(body) : undefined }),
  patch: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PATCH', body: body ? JSON.stringify(body) : undefined }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
  postForm: <T>(path: string, form: FormData) =>
    request<T>(path, { method: 'POST', body: form }),
}

// ── API endpoints ──
export const endpoints = {
  // Auth
  login: '/api/v1/auth/login',
  logout: '/api/v1/auth/logout',
  session: '/api/v1/auth/session',

  // Clients
  clients: '/api/v1/clients',
  client: (id: string) => `/api/v1/clients/${id}`,
  clientDeals: (id: string) => `/api/v1/clients/${id}/deals`,

  // Leads
  leads: '/api/v1/leads',
  lead: (id: string) => `/api/v1/leads/${id}`,
  leadConvert: (id: string) => `/api/v1/leads/${id}/convert`,
  leadQualify: (id: string) => `/api/v1/leads/${id}/qualify`,

  // Properties
  properties: '/api/v1/properties',
  property: (id: string) => `/api/v1/properties/${id}`,

  // Deals
  deals: '/api/v1/deals',
  deal: (id: string) => `/api/v1/deals/${id}`,
  dealTimeline: (id: string) => `/api/v1/deals/${id}/timeline`,
  dealRequirements: (id: string) => `/api/v1/deals/${id}/requirements`,
  dealOverview: (id: string) => `/api/v1/deals/${id}/overview`,

  // Dashboard
  dashboardOverview: '/api/v1/dashboard/overview',

  // Documents
  documents: '/api/v1/documents',
  document: (id: string) => `/api/v1/documents/${id}`,
  documentStatus: (id: string) => `/api/v1/documents/${id}/status`,
  documentTransition: (id: string) => `/api/v1/documents/${id}/transition`,
  documentSource: (id: string) => `/api/v1/documents/${id}/source`,
  documentCreateDeal: (id: string) => `/api/v1/documents/${id}/create-deal`,
  markReady: (id: string) => `/api/v1/documents/${id}/mark-ready`,
  promoteToDeal: (id: string) => `/api/v1/documents/${id}/promote-to-deal`,
  bindToDeal: (docId: string, dealId: string) => `/api/v1/documents/${docId}/bind-to-deal/${dealId}`,
  startPipeline: (id: string) => `/api/v1/processing/pipelines/start/${id}`,

  // Operations — SLA windows and control actions live under control/ and sla/
  operationsActions: '/api/v1/control/actions',
  operationsState: '/api/v1/control/state',
  operationsMetrics: '/api/v1/control/metrics',
  slaCreate: (dealId: string) => `/api/v1/sla/${dealId}/create`,

  // AI — the copilot answers from the knowledge graph
  aiAsk: '/api/v1/knowledge/explain',
  assistantAsk: '/api/v1/assistant/ask',

  // Knowledge
  knowledgeSearch: '/api/v1/knowledge/search',
  knowledgeRevisionGraph: (revisionId: string) =>
    `/api/v1/knowledge/revisions/${revisionId}/graph`,

  // Platform
  platformSettings: '/api/v1/platform/settings',
  platformRegistry: '/api/v1/platform/settings/registry',
  platformLlm: '/api/v1/platform/llm',
  // Платформенные API-ключи (X-API-Key auth для агентов и интеграций).
  apiKeys: '/api/v1/api-keys',
  apiKey: (id: string) => `/api/v1/api-keys/${id}`,
  platformDomains: '/api/v1/platform/domains',
  platformHealth: '/api/v1/platform/health',

  // ── Accounting ──
  accountingEvents: '/api/v1/accounting/events',
  accountingEvent: (id: string) => `/api/v1/accounting/events/${id}`,
  accountingDecision: (id: string) => `/api/v1/accounting/events/${id}/decision`,
  accountingReplay: '/api/v1/accounting/replay',
  operationReviewTasks: '/api/v1/accounting/operations/review',
  operationReviewAnswer: (taskId: string) =>
    `/api/v1/accounting/operations/review/${taskId}/answer`,
  operationUncreatedDeals: '/api/v1/accounting/operations/uncreated-deals',

  // ── Ledger ──
  ledgerEntries: '/api/v1/ledger/entries',
  ledgerEntry: (id: string) => `/api/v1/ledger/entries/${id}`,
  ledgerAccounts: '/api/v1/ledger/accounts',
  ledgerPost: '/api/v1/ledger/post',
  ledgerReverse: '/api/v1/ledger/reverse',
  ledgerPeriodClose: (id: string) => `/api/v1/ledger/period/${id}/close`,
  ledgerPeriodOpen: (id: string) => `/api/v1/ledger/period/${id}/open`,

  // ── Tax ──
  taxRegisters: '/api/v1/tax/registers',
  taxRegister: (id: string) => `/api/v1/tax/registers/${id}`,
  taxAssignments: '/api/v1/tax/assignments',
  taxPolicies: '/api/v1/tax/policies',
  taxRecalculate: '/api/v1/tax/recalculate',
  taxPeriodClose: '/api/v1/tax/period/close',
  taxExplanations: '/api/v1/tax/explanations',
  taxSeed: '/api/v1/tax/seed',
  taxMetrics: '/api/v1/tax/metrics',
  taxPeriods: '/api/v1/tax/periods',

  // ── Reports ──
  reports: '/api/v1/reports',
  report: (id: string) => `/api/v1/reports/${id}`,
  reportGenerate: '/api/v1/reports/generate',
  reportValidate: (id: string) => `/api/v1/reports/${id}/validate`,
  reportAudit: (id: string) => `/api/v1/reports/${id}/audit`,
  reportApprove: (id: string) => `/api/v1/reports/${id}/approve`,
  reportSubmit: (id: string) => `/api/v1/reports/${id}/submit`,
  reportAuditLog: (id: string) => `/api/v1/reports/${id}/audit-log`,
  reportHash: (id: string) => `/api/v1/reports/${id}/hash`,
  reportReadySubmit: (id: string) => `/api/v1/reports/${id}/ready-to-submit`,
  reportTemplates: '/api/v1/reports/templates',
  reportTemplatesSeed: '/api/v1/reports/templates/seed',

  // ── Reconciliation ──
  reconciliationRun: '/api/v1/reconciliation/run',
  reconciliationRuns: '/api/v1/reconciliation/runs',
  reconciliationRunDetail: (id: string) => `/api/v1/reconciliation/runs/${id}`,
  reconciliationMatches: (id: string) => `/api/v1/reconciliation/runs/${id}/matches`,
  reconciliationGaps: (id: string) => `/api/v1/reconciliation/runs/${id}/gaps`,
  reconciliationItems: (id: string) => `/api/v1/reconciliation/runs/${id}/items`,
  reconciliationExplanations: (id: string) => `/api/v1/reconciliation/runs/${id}/explanations`,
  reconciliationClose: (id: string) => `/api/v1/reconciliation/runs/${id}/close`,

  // ── Control Plane ──
  controlState: '/api/v1/control/state',
  controlActions: '/api/v1/control/actions',
  controlAction: (id: string) => `/api/v1/control/actions/${id}`,
  controlExecute: '/api/v1/control/actions/execute',
  controlApprove: (id: string) => `/api/v1/control/actions/${id}/approve`,
  controlMetricsRecord: '/api/v1/control/metrics',
  controlMetrics: '/api/v1/control/metrics',

  // ── Companies ──
  companies: '/api/v1/companies',
  company: (id: string) => `/api/v1/companies/${id}`,

  // ── Uploads ──
  uploadDocument: '/api/v1/upload/document',

  // ── Obligations ──
  obligations: '/api/v1/obligations',
  obligation: (id: string) => `/api/v1/obligations/${id}`,
  obligationOverdue: '/api/v1/obligations/overdue',
  obligationTypes: '/api/v1/obligations/types',
}

// ── Auth helpers (P0 tenant contract) ─────────────────────────────────────
// Every authenticated call goes through here: Bearer is mandatory, nothing is
// silently retried without credentials, and multipart requests never set
// Content-Type by hand (the browser must add the boundary).
export function getAuthToken(): string | null {
  if (typeof window === 'undefined') return null
  try {
    return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token ?? null
  } catch {
    return null
  }
}

/**
 * Active organization, sent as X-Organization-ID on every tenant-scoped call.
 * The backend resolves it through the caller's membership and rejects requests
 * that reach a tenant endpoint without it.
 */
export function getOrganizationId(): string | null {
  if (typeof window === 'undefined') return null
  try {
    return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.organization_id ?? null
  } catch {
    return null
  }
}

export type AuthOptions = { organizationId?: string }

function authHeaders(options: AuthOptions = {}): Record<string, string> {
  const token = getAuthToken()
  if (!token) throw new ApiError(401, 'AUTH_REQUIRED')
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` }
  if (options.organizationId) headers['X-Organization-ID'] = options.organizationId
  return headers
}

/** Authenticated fetch; returns the raw Response (caller decides how to read). */
export async function authFetch(
  path: string,
  init: RequestInit = {},
  options: AuthOptions = {},
): Promise<Response> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { ...((init.headers as Record<string, string> | undefined) ?? {}), ...authHeaders(options) },
  })
  if (res.status === 401 && typeof window !== 'undefined') {
    handleSessionExpired(window.location.pathname)
  }
  return res
}

/** Authenticated multipart upload — always throws ApiError on non-2xx. */
export async function uploadMultipart<T = unknown>(
  path: string,
  formData: FormData,
  options: AuthOptions = {},
): Promise<T> {
  const res = await authFetch(path, { method: 'POST', body: formData }, options)
  if (!res.ok) throw new ApiError(res.status, (await res.text()) || res.statusText)
  return res.json()
}
