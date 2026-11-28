'use client'
import { createContext, useContext, useEffect } from 'react'
import { useAuthStore } from '@/store/auth'
import type { AuthState } from '@/store/auth'
import { session } from '@/lib/api'

const AuthContext = createContext<ReturnType<typeof useAuthStore> | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const store = useAuthStore()

  // Restore session from persisted store on mount; validate against backend.
  // Runs once: reading the store through getState() keeps the effect from
  // re-running on every state change (the store object is a new reference each time).
  // Children render immediately — gating them on hydration served empty HTML
  // from the server and left every page blank until JS arrived.
  useEffect(() => {
    let mounted = true
    const restore = async () => {
      const state = useAuthStore.getState()
      try {
        state.setLoading(true)
        // Read the persisted token directly from localStorage rather than
        // store.token, because zustand persist rehydrates asynchronously and
        // store.token is null on the first mount before rehydration completes.
        // Using store.token here would falsely treat "not yet hydrated" as
        // "logged out" and clear a valid session via store.logout().
        const raw =
          typeof window !== 'undefined'
            ? localStorage.getItem('realtor-auth')
            : null
        const storedToken = raw ? JSON.parse(raw)?.state?.token : null
        if (storedToken) {
          await session()
          // session() resolves → token still valid
        } else {
          state.logout()
        }
      } catch {
        // 401 or network error → clear session
        useAuthStore.getState().logout()
      } finally {
        if (mounted) {
          useAuthStore.getState().setLoading(false)
        }
      }
    }
    restore()
    return () => {
      mounted = false
    }
  }, [])

  return (
    <AuthContext.Provider value={store}>{children}</AuthContext.Provider>
  )
}

export const useAuth = (): ReturnType<typeof useAuthStore> => {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
