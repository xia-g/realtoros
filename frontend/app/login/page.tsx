'use client'
import { useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { login, session, setupStatus } from '@/lib/api'
import { useAuthStore } from '@/store/auth'
import { loginSchema } from '@/schemas/auth'
import { safeReturnTo } from '@/lib/form-draft'
import { RU } from '@/lib/i18n'

export default function LoginPage() {
  const router = useRouter()
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  // Submit stays disabled until React has hydrated: a click on a server-rendered
  // form before hydration falls back to a native GET and puts the password in the URL.
  const [isHydrated, setIsHydrated] = useState(false)
  // Session expiry (P0-C3) lands here with the screen to return to; read it from
  // the URL on mount so the page needs no Suspense boundary.
  const [expired, setExpired] = useState(false)
  const returnToRef = useRef<string | null>(null)
  const loginStore = useAuthStore((s) => s.login)

  useEffect(() => {
    setIsHydrated(true)
    const params = new URLSearchParams(window.location.search)
    setExpired(params.get('expired') === '1')
    returnToRef.current = params.get('returnTo')
  }, [])

  // A database without users cannot authenticate anyone: send the operator to the
  // first-run wizard instead of showing a login form that can only fail.
  useEffect(() => {
    let cancelled = false
    setupStatus()
      .then((status) => {
        if (!cancelled && !status.initialized) router.replace('/setup')
      })
      .catch(() => {
        // Status is best-effort: a backend hiccup must not hide the login form.
      })
    return () => {
      cancelled = true
    }
  }, [router])

  const form = useForm<z.infer<typeof loginSchema>>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: '', password: '' },
  })

  const handleSubmit = async (values: z.infer<typeof loginSchema>) => {
    setError('')
    setIsLoading(true)
    try {
      const res = await login(values.email, values.password)
      loginStore(res.token, res.user, res.expires_at)
      // The tenant header every scoped endpoint needs comes from the session, not the login body.
      try {
        const current = await session()
        useAuthStore.getState().setOrganization(current.organization_id)
      } catch {
        // Login succeeded; a missing org context will surface as a 403 on scoped screens.
      }
      router.push(safeReturnTo(returnToRef.current))
    } catch (err: unknown) {
      if (err instanceof Error && 'status' in err) {
        const status = (err as { status: number }).status
        if (status === 401) {
          setError('Неверный email или пароль')
        } else if (status === 422) {
          setError('Проверьте введённые данные')
        } else {
          setError(`Ошибка входа (${status})`)
        }
      } else {
        setError(err instanceof Error ? err.message : 'Ошибка входа')
      }
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50">
      <form
        onSubmit={form.handleSubmit(handleSubmit)}
        className="w-full max-w-sm space-y-4 p-8 bg-white rounded-xl shadow-sm"
      >
        <h1 className="text-2xl font-bold text-center">RealtorOS</h1>
        <p className="text-sm text-muted-foreground text-center">
          Вход в систему
        </p>
        {expired && (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-300 rounded-lg p-2 text-center">
            Сессия истекла. Введите пароль снова — введённые данные формы сохранены.
          </p>
        )}
        {error && (
          <p className="text-sm text-red-600 text-center">{error}</p>
        )}
        <div className="space-y-3">
          <div>
            <label htmlFor="login-email" className="block text-sm font-medium mb-1">Email</label>
            <input
              {...form.register('email')}
              id="login-email"
              type="email"
              placeholder={RU.clients.email}
              className="w-full px-3 py-2 border rounded-lg"
              disabled={isLoading}
            />
            {form.formState.errors.email && (
              <p className="text-xs text-red-600">
                {form.formState.errors.email.message}
              </p>
            )}
          </div>
          <div>
            <label htmlFor="login-password" className="block text-sm font-medium mb-1">Пароль</label>
            <input
              {...form.register('password')}
              id="login-password"
              type="password"
              placeholder="••••••••"
              className="w-full px-3 py-2 border rounded-lg"
              disabled={isLoading}
            />
            {form.formState.errors.password && (
              <p className="text-xs text-red-600">
                {form.formState.errors.password.message}
              </p>
            )}
          </div>
          <button
            type="submit"
            disabled={isLoading || !isHydrated}
            className="w-full py-2 bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
          >
            {isLoading ? 'Вход…' : 'Войти'}
          </button>
        </div>
      </form>
    </div>
  )
}
