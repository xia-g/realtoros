// P0.6-G — Typed domain API layer
// All calls go to backend.main:app via the Next.js rewrite /api/v1/:path* -> http://127.0.0.1:8090/api/v1/:path*
// No in-memory fallback; every write is a real HTTP call to the deployed backend.
// No references to the unmounted backend/app/router.py.

import { api, endpoints } from '@/lib/api-client'
import {
  type AuthResponse,
  type ClientResponse,
  type ClientCreateRequest,
  type ClientUpdateRequest,
  type PropertyResponse,
  type PropertyCreateRequest,
  type PropertyUpdateRequest,
} from '@/types/api'
import { loginSchema } from '@/schemas/auth'
import { clientCreateSchema } from '@/schemas/clients'
import { propertyCreateSchema } from '@/schemas/properties'
import type { DealStage, DocumentLifecycle } from '@/lib/i18n/codes'

// ── Auth ──────────────────────────────────────────────────────────────

export async function login(email: string, password: string): Promise<AuthResponse> {
  loginSchema.parse({ email, password })
  const res = await api.post<AuthResponse>(endpoints.login, { email, password })
  return res
}

export async function session(): Promise<{
  user: AuthResponse['user']
  organization_id: string | null
}> {
  const res = await api.get<{ user: AuthResponse['user']; organization_id: string }>(endpoints.session)
  return { user: res.user, organization_id: res.organization_id ?? null }
}

export async function logout(): Promise<void> {
  try {
    await api.post(endpoints.logout, undefined)
  } catch {
    // Logout is best-effort; always clear local state regardless of backend result.
  }
}

// ── Clients ───────────────────────────────────────────────────────────

export async function listClients(): Promise<ClientResponse[]> {
  const res = await api.get<ClientResponse[]>(endpoints.clients)
  return Array.isArray(res) ? res : (res as any)?.items ?? []
}

export async function getClient(id: string): Promise<ClientResponse> {
  return api.get<ClientResponse>(endpoints.client(id))
}

export async function createClient(body: ClientCreateRequest): Promise<ClientResponse> {
  clientCreateSchema.parse(body)
  return api.post<ClientResponse>(endpoints.clients, body)
}

export async function updateClient(id: string, body: ClientUpdateRequest): Promise<ClientResponse> {
  return api.patch<ClientResponse>(endpoints.client(id), body)
}

export async function deleteClient(id: string): Promise<void> {
  await api.delete(endpoints.client(id))
}

// ── Properties ────────────────────────────────────────────────────────

export async function listProperties(): Promise<PropertyResponse[]> {
  const res = await api.get<PropertyResponse[]>(endpoints.properties)
  return Array.isArray(res) ? res : (res as any)?.items ?? []
}

export async function getProperty(id: string): Promise<PropertyResponse> {
  return api.get<PropertyResponse>(endpoints.property(id))
}

export async function createProperty(body: PropertyCreateRequest): Promise<PropertyResponse> {
  propertyCreateSchema.parse(body)
  return api.post<PropertyResponse>(endpoints.properties, body)
}

export async function updateProperty(
  id: string,
  body: PropertyUpdateRequest
): Promise<PropertyResponse> {
  return api.patch<PropertyResponse>(endpoints.property(id), body)
}

export async function deleteProperty(id: string): Promise<void> {
  await api.delete(endpoints.property(id))
}

// ── Organization / tenant context ─────────────────────────────────────
// ── Organization / tenant context ─────────────────────────────────────
export interface TenantContext {
  organizationId?: string
}

export function authHeaders(tenant?: TenantContext) {
  const headers: Record<string, string> = {}
  if (tenant?.organizationId) {
    headers['X-Organization-ID'] = tenant.organizationId
  }
  return headers
}

// ── Deals ─────────────────────────────────────────────────────────────
export interface DealResponse {
  id: string
  deal_number: string
  deal_stage: DealStage
  status: string
  lifecycle_stage?: string | null
  property_id: string | null
  title: string
  transaction_price: number | null
  deposit_amount: number | null
  created_at: string | null
  updated_at: string | null
  created_by: string | null
  tenant_id: string | null
}

export interface PaginatedDealResponse {
  items: DealResponse[]
  total: number
  limit: number
  offset: number
}

export async function listDeals(): Promise<PaginatedDealResponse> {
  const res = await api.get<PaginatedDealResponse>(endpoints.deals)
  return {
    items: Array.isArray(res.items) ? res.items : [],
    total: res.total ?? 0,
    limit: res.limit ?? 0,
    offset: res.offset ?? 0,
  }
}

export async function getDeal(id: string): Promise<DealResponse> {
  return api.get<DealResponse>(endpoints.deal(id))
}

// ── Documents (P0.6-M5) ───────────────────────────────────────────────
// Canonical contract served by backend.api.routes.documents on top of
// app.documents / app.document_versions. No legacy document_intake fields.

export interface DocumentFileResponse {
  file_name: string
  file_size_bytes: number
  mime_type: string
  sha256_hash: string
  storage_path: string
  uploaded_at: string | null
}

export interface DocumentResponse {
  document_id: string
  tenant_id: string
  deal_id: string | null
  property_id: string | null
  client_id: string | null
  document_type: string
  title: string
  lifecycle_state: DocumentLifecycle
  is_confidential: boolean
  version: number
  created_at: string | null
  updated_at: string | null
  recognition_job_id?: string | null
  file: DocumentFileResponse
}

export interface DocumentListResponse {
  items: DocumentResponse[]
  total: number
  limit: number
  offset: number
}

export interface PromoteToDealResponse {
  status: 'promoted' | 'already_promoted'
  document_id: string
  deal_id: string
  previous_deal_id: string | null
  lifecycle_state: string
}

export interface DocumentStatusResponse {
  document_id: string
  lifecycle_state: DocumentLifecycle
  allowed_transitions: DocumentLifecycle[]
  is_terminal: boolean
}

export interface UploadDocumentInput {
  file: File
  documentType?: string
  title?: string
  dealId?: string | null
  propertyId?: string | null
  clientId?: string | null
}

export async function listDocuments(params?: {
  dealId?: string
  lifecycleState?: string
  limit?: number
  offset?: number
}): Promise<DocumentListResponse> {
  const search = new URLSearchParams()
  if (params?.dealId) search.set('deal_id', params.dealId)
  if (params?.lifecycleState) search.set('lifecycle_state', params.lifecycleState)
  if (params?.limit != null) search.set('limit', String(params.limit))
  if (params?.offset != null) search.set('offset', String(params.offset))
  const query = search.toString()
  const res = await api.get<DocumentListResponse>(
    query ? `${endpoints.documents}?${query}` : endpoints.documents
  )
  return {
    items: Array.isArray(res?.items) ? res.items : [],
    total: res?.total ?? 0,
    limit: res?.limit ?? 0,
    offset: res?.offset ?? 0,
  }
}

export async function getDocument(id: string): Promise<DocumentResponse> {
  return api.get<DocumentResponse>(endpoints.document(id))
}

export async function getDocumentStatus(id: string): Promise<DocumentStatusResponse> {
  return api.get<DocumentStatusResponse>(endpoints.documentStatus(id))
}

export async function uploadDocument(input: UploadDocumentInput): Promise<DocumentResponse> {
  const form = new FormData()
  form.append('file', input.file)
  form.append('document_type', input.documentType || 'other')
  if (input.title) form.append('title', input.title)
  if (input.dealId) form.append('deal_id', input.dealId)
  if (input.propertyId) form.append('property_id', input.propertyId)
  if (input.clientId) form.append('client_id', input.clientId)
  return api.postForm<DocumentResponse>(`${endpoints.documents}/upload`, form)
}

export async function promoteDocumentToDeal(
  documentId: string,
  dealId: string
): Promise<PromoteToDealResponse> {
  return api.post<PromoteToDealResponse>(endpoints.promoteToDeal(documentId), {
    deal_id: dealId,
  })
}

// ── First-run setup ───────────────────────────────────────────────────
// The panel shows this wizard while the installation has no users: a freshly
// bootstrapped database contains only the platform tenant.

export interface SetupStatus {
  initialized: boolean
  users: number
  organizations: number
  requires: string[]
  legal_forms: Record<string, string>
  tax_regimes: string[]
}

export interface SetupOrganization {
  legal_form: 'IP' | 'LLC' | 'AGENCY' | 'SELF_EMPLOYED'
  name: string
  legal_name: string
  inn: string
  kpp: string
  ogrn: string
  tax_regime: string
  address: { country: string; postal_code: string; city: string; line: string }
  phone: string
  email: string
  director_name: string
  director_position: string
}

export interface SetupRequest {
  organization: SetupOrganization
  bank: { bank_name: string; bik: string; account: string; corr_account: string }
  admin: { email: string; password: string; first_name: string; last_name: string; phone: string }
}

export async function setupStatus(): Promise<SetupStatus> {
  return api.get<SetupStatus>('/api/v1/setup/status')
}

export async function setupInitialize(body: SetupRequest): Promise<AuthResponse> {
  return api.post<AuthResponse>('/api/v1/setup/initialize', body)
}
