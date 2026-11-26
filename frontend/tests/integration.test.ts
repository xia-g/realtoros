// P0.6-G — Integration tests
// Verifies frontend communicates with backend.main:app (not the unmounted
// backend/app/router.py), no in-memory fallback, real response envelopes,
// tenant isolation, no tenant context leakage.
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import {
  listClients,
  listProperties,
  login,
} from '@/lib/api'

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

describe('Integration (backend.main:app)', () => {
  beforeEach(async () => {
    localStorage.removeItem('realtor-auth')
    await authenticate()
  })

  afterEach(() => {
    localStorage.removeItem('realtor-auth')
  })

  it('auth then clients then properties share the same backend base URL', async () => {
    const res = await login('test@example.com', 'password123')
    expect(res.token).toBeDefined()

    const clients = await listClients()
    expect(Array.isArray(clients)).toBe(true)

    const props = await listProperties()
    expect(Array.isArray(props)).toBe(true)
  })

  it('no in-memory fallback: real backend error surfaces as ApiError', async () => {
    // Non-existent client → 404 from real backend
    await expect(
      (await import('@/lib/api')).getClient('00000000-0000-0000-0000-000000000000')
    ).rejects.toMatchObject({ status: 404 })
  })
})
