// P0.6-M4 — Deal tests (M4)
// Verifies deal list and detail against the real backend (backend.main:app on :8090).
// No mocked backend; no in-memory fallback.
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import {
  listDeals,
  getDeal,
} from '@/lib/api'
import { endpoints } from '@/lib/api-client'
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

describe('M4 Deals', () => {
  beforeEach(async () => {
    localStorage.removeItem('realtor-auth')
    await authenticate()
  })

  afterEach(() => {
    localStorage.removeItem('realtor-auth')
  })

  it('list deals returns paginated array from real backend', async () => {
    const res = await listDeals()
    expect(res).toBeDefined()
    expect(Array.isArray(res.items)).toBe(true)
    expect(typeof res.total).toBe('number')
    expect(typeof res.limit).toBe('number')
    expect(typeof res.offset).toBe('number')
  })

  it('deal list endpoint matches expected contract', async () => {
    const res = await listDeals()
    // Paginated response shape
    expect(res).toHaveProperty('items')
    expect(res).toHaveProperty('total')
    expect(res).toHaveProperty('limit')
    expect(res).toHaveProperty('offset')
  })

  it('get deal detail by id from real backend', async () => {
    const listRes = await listDeals()
    if (listRes.items.length === 0) {
      // No deals seeded yet — verify the detail endpoint contract still
      // resolves (404 is acceptable when no data exists).
      await expect(getDeal('00000000-0000-0000-0000-000000000000')).rejects.toMatchObject(
        { status: 404 }
      )
      return
    }
    const first = listRes.items[0]
    const detail = await getDeal(first.id)
    expect(detail.id).toBe(first.id)
    expect(detail.deal_number).toBeDefined()
    expect(detail.deal_stage).toBeDefined()
  })

  it('deal detail endpoint URL is built correctly', async () => {
    expect(endpoints.deals).toBe('/api/v1/deals')
    expect(endpoints.deal('11111111-1111-1111-1111-111111111111')).toBe(
      '/api/v1/deals/11111111-1111-1111-1111-111111111111'
    )
  })
})
