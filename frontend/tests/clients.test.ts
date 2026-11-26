// P0.6-G — Clients tests (M1)
// Verifies client list/create/edit/persistence against the real backend.
// No mocked backend; no in-memory fallback.
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import {
  listClients,
  createClient,
  updateClient,
  deleteClient,
} from '@/lib/api'
import type { ClientResponse } from '@/types/api'
import { login } from '@/lib/api'

function persistAuth(token: string) {
  localStorage.setItem(
    'realtor-auth',
    JSON.stringify({ state: { token, user: { id: 'test-dev' } } })
  )
}

async function authenticate() {
  const res = await login('test@example.com', 'password123')
  persistAuth(res.token)
}

describe('M1 Clients', () => {
  beforeEach(async () => {
    localStorage.removeItem('realtor-auth')
    await authenticate()
  })

  afterEach(() => {
    localStorage.removeItem('realtor-auth')
  })

  it('list clients returns array from real backend', async () => {
    const clients = await listClients()
    expect(Array.isArray(clients)).toBe(true)
  })

  it('create client persists and returns created record', async () => {
    const created = await createClient({
      first_name: 'Тест',
      last_name: 'Клиент',
      phone: '+790****4567',
      email: 'test@example.com',
    })
    expect(created.id).toBeDefined()
    expect(created.full_name).toContain('Тест')
    expect(created.created_by).toBeDefined()

    // verify persistence via subsequent read
    const fetched = await listClients()
    expect(fetched.some((c) => c.id === created.id)).toBe(true)
  })

  it('edit client updates persisted record', async () => {
    const created = await createClient({
      first_name: 'Ред',
      last_name: 'Клиент',
      phone: '+790****4568',
    })
    const updated = await updateClient(created.id, {
      phone: '+790****4569',
      status: 'ACTIVE',
    })
    expect(updated.phone).toBe('+790****4569')
    expect(updated.status).toBe('ACTIVE')

    const fetched = await getClient(created.id)
    expect(fetched.phone).toBe('+790****4569')
  })

  it('delete client removes record', async () => {
    const created = await createClient({
      first_name: 'Удал',
      last_name: 'Клиент',
      phone: '+790****4570',
    })
    await deleteClient(created.id)
    const all = await listClients()
    expect(all.some((c) => c.id === created.id)).toBe(false)
  })
})

async function getClient(id: string): Promise<ClientResponse> {
  const { getClient } = await import('@/lib/api')
  return getClient(id)
}
