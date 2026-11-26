// P0.6-G — Auth state (Zustand)
// Extends existing store minimally: adds expires_at, tenant org context, session flag.
// Persisted under 'realtor-auth' to match existing localStorage convention (getAuthToken reads this).

import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export interface User {
  id: string
  email: string
  full_name: string
  phone?: string | null
  role: string
  avatar?: string | null
}

export interface AuthState {
  user: User | null
  token: string | null
  expires_at: string | null
  organization_id: string | null
  isAuthenticated: boolean
  isLoading: boolean
  login: (token: string, user: User, expires_at: string) => void
  setOrganization: (organization_id: string | null) => void
  logout: () => void
  setUser: (user: User) => void
  setLoading: (loading: boolean) => void
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      token: null,
      expires_at: null,
      organization_id: null,
      isAuthenticated: false,
      isLoading: true,
      login: (token, user, expires_at) =>
        set({ token, user, expires_at, isAuthenticated: true, isLoading: false }),
      setOrganization: (organization_id) => set({ organization_id }),
      logout: () =>
        set({
          token: null,
          user: null,
          expires_at: null,
          organization_id: null,
          isAuthenticated: false,
          isLoading: false,
        }),
      setUser: (user) => set({ user }),
      setLoading: (loading) => set({ isLoading: loading }),
    }),
    { name: 'realtor-auth' }
  )
)
