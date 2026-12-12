'use client'
import { createContext, useContext, useEffect } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { useAuthStore } from '@/store/auth'
import type { AuthState } from '@/store/auth'
import { session } from '@/lib/api'
import { SESSION_EXPIRED_EVENT, loadDraft, restoreDraft, safeReturnTo } from '@/lib/form-draft'

const AuthContext = createContext<ReturnType<typeof useAuthStore> | null>(null)

const LOGIN_PATH = '/login'

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const store = useAuthStore()
  const router = useRouter()
  const pathname = usePathname()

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

  // An access token can still expire mid-session (security.session_ttl_hours,
  // default 8h now; the earlier P0-C3 window was 60 minutes): the API layer
  // already snapshotted the screen, here the session is dropped and the user is
  // sent to /login with the screen to come back to.
  useEffect(() => {
    const onExpired = (event: Event) => {
      const detail = (event as CustomEvent<{ returnTo?: string }>).detail
      const returnTo = safeReturnTo(detail?.returnTo || pathname)
      useAuthStore.getState().logout()
      router.replace(`/login?expired=1&returnTo=${encodeURIComponent(returnTo)}`)
    }
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired)
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired)
  }, [pathname, router])

  // After signing in again the screen's snapshot is re-applied. Pages fill with
  // data asynchronously, so retry briefly until the fields exist.
  useEffect(() => {
    if (!pathname || pathname === LOGIN_PATH) return
    if (loadDraft(pathname).length === 0) return
    let attempts = 0
    let timer: ReturnType<typeof setTimeout> | undefined
    const tryRestore = () => {
      if (restoreDraft(pathname) > 0) return
      attempts += 1
      if (attempts < 20) timer = setTimeout(tryRestore, 100)
    }
    timer = setTimeout(tryRestore, 0)
    return () => {
      if (timer) clearTimeout(timer)
    }
  }, [pathname])

  return (
    <AuthContext.Provider value={store}>{children}</AuthContext.Provider>
  )
}

export const useAuth = (): ReturnType<typeof useAuthStore> => {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
