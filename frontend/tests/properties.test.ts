// P0.6-G — Properties tests (M2)
// Verifies property list/create/edit/persistence against the real backend.
// No mocked backend; no in-memory fallback.
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import {
  listProperties,
  createProperty,
  updateProperty,
  deleteProperty,
} from '@/lib/api'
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

describe('M2 Properties', () => {
  beforeEach(async () => {
    localStorage.removeItem('realtor-auth')
    await authenticate()
  })

  afterEach(() => {
    localStorage.removeItem('realtor-auth')
  })

  it('list properties returns array from real backend', async () => {
    const props = await listProperties()
    expect(Array.isArray(props)).toBe(true)
  })

  it('create property persists and returns created record', async () => {
    const stamp = Date.now()
    const created = await createProperty({
      property_type: 'APARTMENT',
      status: 'ACTIVE',
      cadastral_number: `77:01:0001001:${stamp}`,
      address_raw: `г. Москва, ул. Тестовая, д. ${stamp}`,
      total_area: 54.5,
      area_living: 40.0,
      floor: 3,
      floors_total: 9,
    })
    expect(created.id).toBeDefined()
    expect(created.property_type).toBe('APARTMENT')
    expect(created.created_by).toBeDefined()

    const fetched = await listProperties()
    expect(fetched.some((p) => p.id === created.id)).toBe(true)
  })

  it('edit property updates persisted record', async () => {
    const stamp = Date.now()
    const created = await createProperty({
      property_type: 'APARTMENT',
      status: 'ACTIVE',
      cadastral_number: `77:01:0001002:${stamp}`,
      address_raw: `г. Москва, ул. Редакционная, д. ${stamp}`,
      total_area: 60.0,
    })
    const updated = await updateProperty(created.id, {
      status: 'SOLD',
      total_area: 65.0,
    })
    expect(updated.status).toBe('SOLD')
    expect(updated.total_area).toBe(65.0)

    const { getProperty } = await import('@/lib/api')
    const fetched = await getProperty(created.id)
    expect(fetched.status).toBe('SOLD')
  })

  it('delete property removes record', async () => {
    const stamp = Date.now()
    const created = await createProperty({
      property_type: 'APARTMENT',
      status: 'ACTIVE',
      cadastral_number: `77:01:0001003:${stamp}`,
      address_raw: `г. Москва, ул. Удаляемая, д. ${stamp}`,
      total_area: 30.0,
    })
    await deleteProperty(created.id)
    const all = await listProperties()
    expect(all.some((p) => p.id === created.id)).toBe(false)
  })
})
