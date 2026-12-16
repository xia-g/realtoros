// P0.6-G — Typed API DTOs
// Mirrors verified backend OpenAPI schemas served by backend.main:app.
// Source contracts: /api/v1/auth/login, /api/v1/clients, /api/v1/properties
// No fabricated fields; every field comes from the verified backend schema.

export interface LoginRequest {
  email: string
  password: string
}

export interface AuthResponse {
  token: string
  user: AuthUser
  expires_at: string
}

export interface AuthUser {
  id: string
  email: string
  full_name: string
  phone: string | null
  role: string
  avatar: string | null
}

export interface ClientResponse {
  id: string
  full_name: string
  phone: string | null
  email: string | null
  status: string | null
  source: string | null
  notes: string | null
  created_by: string | null
  created_at: string | null
  updated_at: string | null
}

export interface ClientCreateRequest {
  first_name: string
  last_name: string
  phone: string
  email?: string | null
}

export interface ClientUpdateRequest {
  phone?: string | null
  email?: string | null
  status?: string | null
  notes?: string | null
}

export interface PropertyResponse {
  id: string
  property_type: string
  status: string
  cadastral_number: string | null
  address_raw: string | null
  total_area: number | null
  area_living: number | null
  floor: number | null
  floors_total: number | null
  //: Характеристики из документов (jsonb app.properties.attributes).
  attributes?: Record<string, unknown> | null
  created_by: string | null
  created_at: string | null
  updated_at: string | null
}

export interface PropertyCreateRequest {
  property_type: string
  status: string
  cadastral_number?: string | null
  address_raw?: string | null
  total_area?: number | null
  area_living?: number | null
  floor?: number | null
  floors_total?: number | null
}

export interface PropertyUpdateRequest {
  status?: string | null
  address_raw?: string | null
  total_area?: number | null
}

export interface PageEnvelope<T> {
  items: T[]
  total: number
}

export interface ErrorResponseEnvelope {
  code: string
  invalid_params: Array<{ loc: Array<string | number>; msg: string; type: string }>
}

export interface ApiErrorInfo {
  status: number
  code?: string
  message: string
  invalid_params?: ErrorResponseEnvelope['invalid_params']
}
