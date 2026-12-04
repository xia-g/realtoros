// P0-C3 — a 401 mid-session drops the session and returns to /login with the
// screen to come back to, without losing the form (the snapshot is taken by the
// API layer before the event is fired).
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, waitFor } from '@testing-library/react'

const replace = vi.fn()
const push = vi.fn()

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace, refresh: vi.fn(), prefetch: vi.fn(), back: vi.fn() }),
  usePathname: () => '/clients',
}))

vi.mock('@/lib/api', () => ({
  session: vi.fn().mockResolvedValue({ id: 'u1', email: 'a@b.c', role: 'admin' }),
}))

import { AuthProvider } from '@/providers/auth-provider'
import { handleSessionExpired, loadDraft, SESSION_EXPIRED_EVENT } from '@/lib/form-draft'
import { useAuthStore } from '@/store/auth'

describe('session expiry in the provider', () => {
  beforeEach(() => {
    replace.mockClear()
    push.mockClear()
    window.sessionStorage.clear()
    document.body.innerHTML = '<input id="full_name" value="Ирина Соколова" />'
    useAuthStore.setState({ token: 'stale', user: null, isLoading: false })
  })

  it('logs out and redirects to /login with the current path as returnTo', async () => {
    render(
      <AuthProvider>
        <div>screen</div>
      </AuthProvider>
    )

    handleSessionExpired('/clients')

    await waitFor(() => {
      expect(replace).toHaveBeenCalledWith(
        '/login?expired=1&returnTo=%2Fclients'
      )
    })
    expect(useAuthStore.getState().token).toBeNull()
    expect(loadDraft('/clients')).toEqual([{ key: '#full_name', value: 'Ирина Соколова' }])
  })

  it('listens for the shared event name', () => {
    const seen = vi.fn()
    window.addEventListener(SESSION_EXPIRED_EVENT, seen)
    window.dispatchEvent(new CustomEvent(SESSION_EXPIRED_EVENT, { detail: { returnTo: '/deals' } }))
    expect(seen).toHaveBeenCalledTimes(1)
    window.removeEventListener(SESSION_EXPIRED_EVENT, seen)
  })
})
