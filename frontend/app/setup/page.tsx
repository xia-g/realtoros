'use client'

// First-run wizard. The panel sends the operator here while the installation has
// no users yet (fresh database): it collects the agency's legal details and the
// first administrator, then signs that administrator in and drops them on the
// dashboard. The backend refuses a second run (409), so the page is a one-shot.

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { setupInitialize, setupStatus, session, type SetupRequest, type SetupStatus } from '@/lib/api'
import { useAuthStore } from '@/store/auth'
import { label as codeLabel } from '@/lib/i18n'
import { LEGAL_FORM, TAX_REGIME } from '@/lib/i18n/codes'

const LEGAL_FORMS = ['IP', 'LLC', 'AGENCY', 'SELF_EMPLOYED'] as const

// Подписи режимов и форм — из общего словаря (lib/i18n/codes.ts).
const TAX_LABELS: Record<string, string> = TAX_REGIME

const emptyForm: SetupRequest = {
  organization: {
    legal_form: 'AGENCY',
    name: '',
    legal_name: '',
    inn: '',
    kpp: '',
    ogrn: '',
    tax_regime: 'USN_INCOME',
    address: { country: 'RU', postal_code: '', city: '', line: '' },
    phone: '',
    email: '',
    director_name: '',
    director_position: 'Генеральный директор',
  },
  bank: { bank_name: '', bik: '', account: '', corr_account: '' },
  admin: { email: '', password: '', first_name: '', last_name: '', phone: '' },
}

export default function SetupPage() {
  const router = useRouter()
  const loginStore = useAuthStore((s) => s.login)
  const [status, setStatus] = useState<SetupStatus | null>(null)
  const [form, setForm] = useState<SetupRequest>(emptyForm)
  const [errors, setErrors] = useState<string[]>([])
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    setupStatus()
      .then((s) => {
        setStatus(s)
        if (s.initialized) router.replace('/login')
      })
      .catch(() => setErrors(['Не удалось получить состояние установки']))
  }, [router])

  const org = form.organization
  const isLegalEntity = org.legal_form === 'LLC' || org.legal_form === 'AGENCY'

  const setOrg = <K extends keyof typeof org>(key: K, value: (typeof org)[K]) =>
    setForm((f) => ({ ...f, organization: { ...f.organization, [key]: value } }))
  const setAddress = (key: keyof typeof org.address, value: string) =>
    setForm((f) => ({
      ...f,
      organization: { ...f.organization, address: { ...f.organization.address, [key]: value } },
    }))
  const setAdmin = <K extends keyof typeof form.admin>(key: K, value: (typeof form.admin)[K]) =>
    setForm((f) => ({ ...f, admin: { ...f.admin, [key]: value } }))
  const setBank = <K extends keyof typeof form.bank>(key: K, value: (typeof form.bank)[K]) =>
    setForm((f) => ({ ...f, bank: { ...f.bank, [key]: value } }))

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setErrors([])
    try {
      const res = await setupInitialize(form)
      loginStore(res.token, res.user, res.expires_at)
      try {
        const current = await session()
        useAuthStore.getState().setOrganization(current.organization_id)
      } catch {
        // The wizard already returned the tenant; a failing session call is not fatal.
      }
      router.push('/')
    } catch (err: unknown) {
      const detail = (err as { detail?: { errors?: string[] } }).detail
      if (detail?.errors?.length) setErrors(detail.errors)
      else setErrors([err instanceof Error ? err.message : 'Не удалось завершить настройку'])
    } finally {
      setBusy(false)
    }
  }

  const field = 'mt-1 w-full rounded border border-gray-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none'
  const label = 'block text-sm font-medium text-gray-700'

  return (
    <div className="min-h-screen bg-gray-50 py-10">
      <form onSubmit={submit} className="mx-auto max-w-3xl space-y-6 rounded-lg bg-white p-8 shadow">
        <header>
          <h1 className="text-2xl font-semibold text-gray-900">Первичная настройка RealtorOS</h1>
          <p className="mt-2 text-sm text-gray-600">
            База пустая: укажите данные агентства и создайте администратора. Эти данные попадут в сделки,
            документы и отчётность, поэтому вводите их так, как они указаны в ЕГРИП/ЕГРЮЛ.
          </p>
          {status && (
            <p className="mt-2 text-xs text-gray-500">
              Пользователей: {status.users} · организаций: {status.organizations}
            </p>
          )}
        </header>

        <section className="space-y-4">
          <h2 className="text-lg font-medium text-gray-900">Организация</h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className={label}>
              Правовая форма
              <select
                className={field}
                value={org.legal_form}
                onChange={(e) => setOrg('legal_form', e.target.value as SetupRequest['organization']['legal_form'])}
              >
                {LEGAL_FORMS.map((key) => (
                  <option key={key} value={key}>
                    {status?.legal_forms?.[key] ?? codeLabel(LEGAL_FORM, key)}
                  </option>
                ))}
              </select>
            </label>
            <label className={label}>
              Название (как показывать в панели)
              <input className={field} value={org.name} onChange={(e) => setOrg('name', e.target.value)} required />
            </label>
            <label className={`${label} sm:col-span-2`}>
              Полное название по ЕГРИП/ЕГРЮЛ
              <input className={field} value={org.legal_name} onChange={(e) => setOrg('legal_name', e.target.value)} />
            </label>
            <label className={label}>
              ИНН
              <input
                className={field}
                value={org.inn}
                onChange={(e) => setOrg('inn', e.target.value.replace(/\D/g, ''))}
                maxLength={12}
                required
              />
            </label>
            <label className={label}>
              КПП {isLegalEntity ? '(обязателен)' : '(у ИП нет)'}
              <input
                className={field}
                value={org.kpp}
                onChange={(e) => setOrg('kpp', e.target.value.replace(/\D/g, ''))}
                maxLength={9}
                disabled={!isLegalEntity}
              />
            </label>
            <label className={label}>
              {org.legal_form === 'IP' ? 'ОГРНИП' : 'ОГРН'}
              <input
                className={field}
                value={org.ogrn}
                onChange={(e) => setOrg('ogrn', e.target.value.replace(/\D/g, ''))}
                maxLength={15}
              />
            </label>
            <label className={label}>
              Налоговый режим
              <select className={field} value={org.tax_regime} onChange={(e) => setOrg('tax_regime', e.target.value)}>
                {(status?.tax_regimes ?? Object.keys(TAX_LABELS)).map((key) => (
                  <option key={key} value={key}>
                    {TAX_LABELS[key] ?? key}
                  </option>
                ))}
              </select>
            </label>
            <label className={label}>
              Город
              <input className={field} value={org.address.city} onChange={(e) => setAddress('city', e.target.value)} required />
            </label>
            <label className={label}>
              Индекс
              <input
                className={field}
                value={org.address.postal_code}
                onChange={(e) => setAddress('postal_code', e.target.value.replace(/\D/g, ''))}
                maxLength={6}
              />
            </label>
            <label className={`${label} sm:col-span-2`}>
              Адрес (улица, дом, офис)
              <input className={field} value={org.address.line} onChange={(e) => setAddress('line', e.target.value)} />
            </label>
            <label className={label}>
              Телефон
              <input className={field} value={org.phone} onChange={(e) => setOrg('phone', e.target.value)} />
            </label>
            <label className={label}>
              Email организации
              <input className={field} type="email" value={org.email} onChange={(e) => setOrg('email', e.target.value)} />
            </label>
            <label className={label}>
              Руководитель (ФИО)
              <input className={field} value={org.director_name} onChange={(e) => setOrg('director_name', e.target.value)} />
            </label>
            <label className={label}>
              Должность руководителя
              <input
                className={field}
                value={org.director_position}
                onChange={(e) => setOrg('director_position', e.target.value)}
              />
            </label>
          </div>
        </section>

        <section className="space-y-4">
          <h2 className="text-lg font-medium text-gray-900">Банковские реквизиты (можно заполнить позже)</h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className={`${label} sm:col-span-2`}>
              Банк
              <input className={field} value={form.bank.bank_name} onChange={(e) => setBank('bank_name', e.target.value)} />
            </label>
            <label className={label}>
              БИК
              <input
                className={field}
                value={form.bank.bik}
                onChange={(e) => setBank('bik', e.target.value.replace(/\D/g, ''))}
                maxLength={9}
              />
            </label>
            <label className={label}>
              Расчётный счёт
              <input
                className={field}
                value={form.bank.account}
                onChange={(e) => setBank('account', e.target.value.replace(/\D/g, ''))}
                maxLength={20}
              />
            </label>
          </div>
        </section>

        <section className="space-y-4">
          <h2 className="text-lg font-medium text-gray-900">Администратор</h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className={label}>
              Имя
              <input className={field} value={form.admin.first_name} onChange={(e) => setAdmin('first_name', e.target.value)} required />
            </label>
            <label className={label}>
              Фамилия
              <input className={field} value={form.admin.last_name} onChange={(e) => setAdmin('last_name', e.target.value)} />
            </label>
            <label className={label}>
              Email для входа
              <input
                className={field}
                type="email"
                value={form.admin.email}
                onChange={(e) => setAdmin('email', e.target.value)}
                required
              />
            </label>
            <label className={label}>
              Пароль (минимум 8 символов)
              <input
                className={field}
                type="password"
                value={form.admin.password}
                onChange={(e) => setAdmin('password', e.target.value)}
                minLength={8}
                required
              />
            </label>
            <label className={label}>
              Телефон
              <input className={field} value={form.admin.phone} onChange={(e) => setAdmin('phone', e.target.value)} />
            </label>
          </div>
        </section>

        {errors.length > 0 && (
          <ul className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            {errors.map((message) => (
              <li key={message}>• {message}</li>
            ))}
          </ul>
        )}

        <button
          type="submit"
          disabled={busy}
          className="w-full rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {busy ? 'Создаём организацию…' : 'Завершить настройку и войти'}
        </button>
      </form>
    </div>
  )
}
