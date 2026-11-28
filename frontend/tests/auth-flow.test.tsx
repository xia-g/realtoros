// P0.6-G — Login flow and protected-route guard
// Runs the real pages against a mocked transport layer; no network, no mocks of
// the app's own logic. Covers what the browser suite checks by hand:
//   * submit logs in through the API and the app itself redirects to /clients
//   * the form never falls back to a native submit (no password in the URL)
//   * /clients without a session redirects to /login and loads no client data
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const push = vi.fn()
const replace = vi.fn()

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace, refresh: vi.fn(), prefetch: vi.fn(), back: vi.fn() }),
  usePathname: () => '/login',
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock('@/lib/api', () => ({
  login: vi.fn(),
  session: vi.fn(),
  listClients: vi.fn(),
  createClient: vi.fn(),
  deleteClient: vi.fn(),
  logout: vi.fn(),
}))

vi.mock('@/components/layout/sidebar', () => ({ Sidebar: () => null }))
vi.mock('@/components/ui/toast', () => ({
  toast: { error: vi.fn(), success: vi.fn() },
}))

import LoginPage from '@/app/login/page'
import ClientsPage from '@/app/clients/page'
import { login, session, listClients } from '@/lib/api'
import { useAuthStore } from '@/store/auth'

const DEV_USER = {
  id: '33333333-3333-4333-8333-333333333333',
  email: 'admin@realtoros.local',
  full_name: 'Анна Морозова',
  phone: null,
  role: 'admin',
  avatar: null,
}

const SEEDED_CLIENTS = [
  {
    id: 'c1',
    full_name: 'Ирина Соколова',
    phone: '+7 916 220-14-07',
    email: 'i.sokolova@example.com',
    status: 'ACTIVE',
    source: null,
    notes: null,
    created_by: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
]

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

function resetAuth() {
  localStorage.removeItem('realtor-auth')
  useAuthStore.setState({
    user: null,
    token: null,
    expires_at: null,
    organization_id: null,
    isAuthenticated: false,
    isLoading: false,
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  resetAuth()
  vi.mocked(login).mockResolvedValue({
    token: 'tok',
    user: DEV_USER,
    expires_at: '2026-12-31T00:00:00Z',
  })
  vi.mocked(session).mockResolvedValue({ user: DEV_USER, organization_id: 'org-1' })
  vi.mocked(listClients).mockResolvedValue(SEEDED_CLIENTS as never)
})

afterEach(() => {
  resetAuth()
})

describe('login flow', () => {
  it('logs in through the API and redirects to /clients itself', async () => {
    render(<LoginPage />)

    fireEvent.change(screen.getByPlaceholderText('email@example.com'), {
      target: { value: 'admin@realtoros.local' },
    })
    fireEvent.change(screen.getByLabelText('Пароль'), {
      target: { value: 'Realtoros2026!' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Войти' }))

    await waitFor(() => expect(push).toHaveBeenCalledWith('/clients'))
    expect(login).toHaveBeenCalledWith('admin@realtoros.local', 'Realtoros2026!')
    expect(session).toHaveBeenCalled()
    expect(useAuthStore.getState().isAuthenticated).toBe(true)
    expect(useAuthStore.getState().organization_id).toBe('org-1')
    expect(localStorage.getItem('realtor-auth')).toContain('tok')
  })

  it('keeps the password out of the URL by preventing the native submit', async () => {
    render(<LoginPage />)

    fireEvent.change(screen.getByPlaceholderText('email@example.com'), {
      target: { value: 'admin@realtoros.local' },
    })
    fireEvent.change(screen.getByLabelText('Пароль'), {
      target: { value: 'Realtoros2026!' },
    })

    const form = screen.getByRole('button', { name: 'Войти' }).closest('form')!
    const event = new Event('submit', { bubbles: true, cancelable: true })
    form.dispatchEvent(event)

    expect(event.defaultPrevented).toBe(true)
    await waitFor(() => expect(push).toHaveBeenCalledWith('/clients'))
  })

  it('shows an inline error and stays on the page when credentials are rejected', async () => {
    vi.mocked(login).mockRejectedValue(
      Object.assign(new Error('Unauthorized'), { status: 401 })
    )

    render(<LoginPage />)

    fireEvent.change(screen.getByPlaceholderText('email@example.com'), {
      target: { value: 'admin@realtoros.local' },
    })
    fireEvent.change(screen.getByLabelText('Пароль'), {
      target: { value: 'wrong-password' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Войти' }))

    expect(await screen.findByText('Неверный email или пароль')).toBeTruthy()
    expect(push).not.toHaveBeenCalled()
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
  })
})

describe('protected route /clients', () => {
  it('redirects to the login screen and fetches nothing without a session', async () => {
    renderWithQuery(<ClientsPage />)

    await waitFor(() => expect(push).toHaveBeenCalledWith('/login'))
    expect(listClients).not.toHaveBeenCalled()
  })

  it('renders the server-provided clients when a session exists', async () => {
    useAuthStore.setState({ isAuthenticated: true, token: 'tok', user: DEV_USER })

    renderWithQuery(<ClientsPage />)

    expect(await screen.findByText('Ирина Соколова')).toBeTruthy()
    expect(listClients).toHaveBeenCalled()
    expect(push).not.toHaveBeenCalledWith('/login')
  })
})
