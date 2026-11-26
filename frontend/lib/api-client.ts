const API_URL = process.env.NEXT_PUBLIC_API_URL || 'https://ai.spcnn.ru'

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
    this.name = 'ApiError'
  }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const token = typeof window !== 'undefined'
    ? JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token
    : null

  // Multipart uploads must let the browser set the boundary itself.
  const isFormData =
    typeof FormData !== 'undefined' && options?.body instanceof FormData

  const headers: HeadersInit = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...options?.headers,
  }

  const res = await fetch(`${API_URL}${path}`, { ...options, headers })
  if (!res.ok) {
    const body = await res.text()
    throw new ApiError(res.status, body || res.statusText)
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
  clientDocuments: (id: string) => `/api/v1/clients/${id}/documents`,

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
  dealCompliance: (id: string) => `/api/v1/deals/${id}/compliance`,
  dealRisks: (id: string) => `/api/v1/deals/${id}/risks`,
  dealTimeline: (id: string) => `/api/v1/deals/${id}/timeline`,
  dealHealth: (id: string) => `/api/v1/deals/${id}/health`,

  // Documents
  documents: '/api/v1/documents',
  document: (id: string) => `/api/v1/documents/${id}`,
  documentValidate: (id: string) => `/api/v1/documents/${id}/validate`,
  documentStatus: (id: string) => `/api/v1/documents/${id}/status`,
  documentTransition: (id: string) => `/api/v1/documents/${id}/transition`,
  markReady: (id: string) => `/api/v1/documents/${id}/mark-ready`,
  promoteToDeal: (id: string) => `/api/v1/documents/${id}/promote-to-deal`,
  bindToDeal: (docId: string, dealId: string) => `/api/v1/documents/${docId}/bind-to-deal/${dealId}`,
  startPipeline: (id: string) => `/api/v1/processing/pipelines/start/${id}`,

  // Compliance
  compliance: '/api/v1/compliance',
  complianceDeal: (id: string) => `/api/v1/compliance/deals/${id}`,

  // Operations
  operationsSla: '/api/v1/sla',
  operationsActions: '/api/v1/actions',
  operationsEscalations: '/api/v1/escalations',

  // AI
  aiAsk: '/api/v1/ai/ask',
  aiSessions: '/api/v1/ai/sessions',

  // Knowledge
  knowledgeSearch: '/api/v1/knowledge/search',
  knowledgeGraph: '/api/v1/knowledge/graph',

  // Platform
  platformSettings: '/api/v1/platform/settings',
  platformDomains: '/api/v1/platform/domains',
  platformHealth: '/api/v1/platform/health',

  // ── Accounting ──
  accountingEvents: '/api/v1/accounting/events',
  accountingEvent: (id: string) => `/api/v1/accounting/events/${id}`,
  accountingDecision: (id: string) => `/api/v1/accounting/events/${id}/decision`,
  accountingReplay: '/api/v1/accounting/replay',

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
  uploadBank: '/api/v1/upload/bank',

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
  return fetch(`${API_URL}${path}`, { ...init, headers: authHeaders(options) })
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
