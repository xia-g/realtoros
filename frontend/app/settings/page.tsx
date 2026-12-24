'use client'
// Настройки установки: одна страница, вкладки по смыслу.
//
// Значения приходят из реестра настроек (`GET /platform/settings` + `/registry`),
// поэтому новый параметр, добавленный в `backend/core/settings/registry.py`,
// появляется здесь сам — вкладку выбирает префикс ключа. Отдельной вкладкой живут
// API-ключи агентов: там секрет показывается один раз, в базе лежит только хэш.

import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, endpoints } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'
import { settingLabel } from '@lib/settings-labels'
import { toast } from 'sonner'
import { RU, date, dateTime, label } from '@/lib/i18n'
import { AGENT_SCOPE, TAX_REGIME } from '@/lib/i18n/codes'

type Spec = {
  key: string
  type: string
  default: unknown
  description: string
  category?: string
  minimum?: number | null
  maximum?: number | null
  secret?: boolean
  choices?: string[]
}

type Values = Record<string, unknown>

type AgentKey = {
  key_id: string
  name: string
  key_prefix: string
  user_id: string
  scopes: string[]
  created_at: string | null
  expires_at: string | null
  last_used_at: string | null
  revoked_at: string | null
}

const TABS = [
  { id: 'company', title: 'Компания' },
  { id: 'agents', title: 'Агенты и API-ключи' },
  { id: 'recognition', title: 'Распознавание' },
  { id: 'documents', title: 'Документы и хранение' },
  { id: 'other', title: 'Прочее' },
] as const

type TabId = (typeof TABS)[number]['id']

// Какая вкладка какие ключи показывает. Первое совпадение выигрывает.
const TAB_PREFIXES: Record<TabId, string[]> = {
  company: [],
  agents: [],
  recognition: ['ai.'],
  documents: ['document.', 'storage.', 'retention.', 'dms.'],
  other: [],
}

// Подписи режимов — из общего словаря: локальная копия не знала
// канонических кодов БД (USN_INCOME_EXPENSE, OSNO, NPD_SELF_EMPLOYED).
const REGIME_LABELS: Record<string, string> = TAX_REGIME

const scopeList = (scopes?: string[] | null): string =>
  (scopes ?? []).map((s) => label(AGENT_SCOPE, s)).join(', ') || '—'

const formatValue = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? 'включено' : 'выключено'
  return String(value)
}

function FieldRow({
  spec,
  value,
  onChange,
}: {
  spec: Spec
  value: unknown
  onChange: (next: unknown) => void
}) {
  const inputClass =
    'w-full rounded-lg border border-gray-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none'
  const label = settingLabel(spec.key, spec.description)
  return (
    <div className="py-3 border-b last:border-b-0">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="text-sm font-medium text-gray-900">{label.title}</div>
          <div className="text-xs text-gray-500 mt-0.5">{label.hint}</div>
          <div className="text-[10px] font-mono text-gray-400 mt-0.5">{spec.key}</div>
        </div>
        <div className="w-64 shrink-0">
          {spec.type === 'bool' ? (
            <label className="flex items-center gap-2 text-sm cursor-pointer">
              <input
                type="checkbox"
                className="h-4 w-4"
                checked={Boolean(value)}
                onChange={(e) => onChange(e.target.checked)}
              />
              <span className="text-gray-600">{value ? 'включено' : 'выключено'}</span>
            </label>
          ) : spec.type === 'number' || spec.type === 'int' || spec.type === 'float' ? (
            <input
              type="number"
              className={inputClass}
              value={value === null || value === undefined ? '' : String(value)}
              min={spec.minimum ?? undefined}
              max={spec.maximum ?? undefined}
              step="any"
              onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
            />
          ) : Array.isArray(spec.choices) && spec.choices.length > 0 ? (
            <select
              className={inputClass}
              value={value === null || value === undefined ? '' : String(value)}
              onChange={(e) => onChange(e.target.value)}
            >
              {spec.choices.map((choice) => (
                <option key={choice} value={choice}>
                  {choice}
                </option>
              ))}
            </select>
          ) : (
            <input
              type={spec.secret ? 'password' : 'text'}
              className={inputClass}
              value={value === null || value === undefined ? '' : String(value)}
              placeholder={String(spec.default ?? '')}
              onChange={(e) => onChange(e.target.value)}
            />
          )}
        </div>
      </div>
    </div>
  )
}

export default function SettingsPage() {
  const qc = useQueryClient()
  const [tab, setTab] = useState<TabId>('company')
  const [draft, setDraft] = useState<Values>({})
  const [newKeyLabel, setNewKeyLabel] = useState('')
  const [newKeyScopes, setNewKeyScopes] = useState<string[]>([])
  const [issuedToken, setIssuedToken] = useState<string>('')

  const { data: values, error: valuesError } = useQuery<{ settings: Values }>({
    queryKey: ['platform-settings'],
    queryFn: () => api.get(endpoints.platformSettings),
  })
  const { data: registry, error: registryError } = useQuery<{ items: Spec[] }>({
    queryKey: ['platform-registry'],
    queryFn: () => api.get(endpoints.platformRegistry),
  })
  const { data: companies } = useQuery<{ items: any[] } | any[]>({
    queryKey: ['companies'],
    queryFn: () => api.get(endpoints.companies),
  })
  const { data: keys, isLoading: keysLoading } = useQuery<{ items: AgentKey[] }>({
    queryKey: ['agent-keys'],
    queryFn: () => api.get(endpoints.apiKeys),
  })

  const specs: Spec[] = Array.isArray(registry?.items) ? registry.items : []
  const settings: Values = values?.settings ?? {}
  const company = Array.isArray(companies) ? companies[0] : (companies as any)?.items?.[0]

  const specsFor = (id: TabId): Spec[] => {
    const prefixes = TAB_PREFIXES[id]
    if (prefixes.length === 0) {
      const taken: string[] = Array.from(new Set(Object.values(TAB_PREFIXES).flat()))
      return specs.filter((s) => !taken.some((p) => s.key.startsWith(p)) && !s.key.startsWith('ai.'))
    }
    return specs.filter(
      (s) =>
        prefixes.some((p) => s.key.startsWith(p)) &&
        // Профили моделей и запуск LLM живут только на странице «ИИ и задачи».
        !['ai.post_ocr.', 'ai.business.', 'ai.llm.'].some((p) => s.key.startsWith(p))
    )
  }

  const current = (key: string) => (key in draft ? draft[key] : settings[key])
  const dirtyCount = useMemo(
    () => Object.keys(draft).filter((k) => JSON.stringify(draft[k]) !== JSON.stringify(settings[k])).length,
    [draft, settings],
  )

  const save = useMutation({
    mutationFn: async () => {
      const payload: Values = {}
      for (const [k, v] of Object.entries(draft)) {
        if (JSON.stringify(v) !== JSON.stringify(settings[k])) payload[k] = v
      }
      return api.put(endpoints.platformSettings, { scope: 'global', settings: payload })
    },
    onSuccess: () => {
      toast.success('Настройки сохранены')
      setDraft({})
      qc.invalidateQueries({ queryKey: ['platform-settings'] })
    },
    onError: (e: any) => toast.error(e?.detail || e?.message || 'Не удалось сохранить'),
  })

  const createKey = useMutation({
    mutationFn: () =>
      api.post(endpoints.apiKeys, { name: newKeyLabel.trim(), scopes: newKeyScopes }),
    onSuccess: (data: any) => {
      setIssuedToken(data?.key || '')
      setNewKeyLabel('')
      setNewKeyScopes([])
      qc.invalidateQueries({ queryKey: ['agent-keys'] })
      toast.success('Ключ создан — скопируйте его сейчас')
    },
    onError: (e: any) => toast.error(e?.detail || e?.message || 'Не удалось создать ключ'),
  })

  const revokeKey = useMutation({
    mutationFn: (id: string) => api.delete(endpoints.apiKey(id)),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent-keys'] })
      toast.success('Ключ отозван')
    },
    onError: (e: any) => toast.error(e?.detail || e?.message || 'Не удалось отозвать ключ'),
  })

  const toggleScope = (scope: string) =>
    setNewKeyScopes((prev) => (prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope]))

  return (
    <div className="flex min-h-screen bg-gray-50">
      <Sidebar />
      <main className="flex-1 p-6">
        <div className="max-w-5xl mx-auto space-y-5">
          <div>
            <h1 className="text-2xl font-semibold">Настройки</h1>
            <p className="text-sm text-gray-500 mt-1">
              Параметры установки и доступы. Отработанные OCR/LLM-профили — на странице{' '}
              <a className="text-blue-600 underline" href="/admin/ai">
                ИИ и задачи
              </a>
              .
            </p>
          </div>

          {(valuesError || registryError) && (
            <div className="p-3 rounded-lg border border-red-300 bg-red-50 text-sm text-red-700 space-y-1">
              {valuesError && (
                <p className="break-words">
                  Настройки не загружены: {valuesError instanceof Error ? valuesError.message : String(valuesError)}
                </p>
              )}
              {registryError && (
                <p className="break-words">
                  Реестр настроек не загружен: {registryError instanceof Error ? registryError.message : String(registryError)}
                </p>
              )}
            </div>
          )}

          <div className="flex flex-wrap gap-1 border-b">
            {TABS.map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={[
                  'px-4 py-2 text-sm rounded-t-lg -mb-px border-b-2',
                  tab === t.id
                    ? 'border-blue-600 text-blue-700 font-medium bg-white'
                    : 'border-transparent text-gray-600 hover:text-gray-900',
                ].join(' ')}
              >
                {t.title}
              </button>
            ))}
          </div>

          {tab === 'company' && (
            <div className="bg-white rounded-xl border p-5 space-y-4">
              <h2 className="text-base font-semibold">Наша организация</h2>
              {!company && <p className="text-sm text-gray-500">Компания не заполнена — пройдите первичную настройку.</p>}
              {company && (
                <div className="grid grid-cols-2 lg:grid-cols-3 gap-3 text-sm">
                  {[
                    ['Название', company.name || company.full_name],
                    ['ИНН', company.inn],
                    ['КПП', company.kpp],
                    ['ОГРН / ОГРНИП', company.ogrn || company.ogrnip],
                    ['Режим налогообложения', REGIME_LABELS[company.tax_regime] || company.tax_regime],
                    ['Адрес', typeof company.address === 'string' ? company.address : company.address?.raw || company.legal_address],
                  ].map(([label, value]) => (
                    <div key={String(label)} className="rounded-lg border p-3">
                      <div className="text-[10px] uppercase tracking-wide text-gray-500">{label}</div>
                      <div className="mt-0.5 break-words">{formatValue(value)}</div>
                    </div>
                  ))}
                </div>
              )}
              <a className="inline-block text-sm text-blue-600 underline" href="/companies">
                Изменить реквизиты компании →
              </a>
            </div>
          )}

          {tab === 'agents' && (
            <div className="space-y-4">
              <div className="bg-white rounded-xl border p-5 space-y-3">
                <h2 className="text-base font-semibold">API-ключи агентов</h2>
                <p className="text-sm text-gray-500">
                  Для MCP-клиентов, скриптов и интеграций — чтобы они ходили в API не под паролем человека.
                  Ключ показывается один раз; в базе хранится только его хэш.
                </p>
                <div className="flex flex-wrap items-end gap-3">
                  <div className="flex-1 min-w-[220px]">
                    <label className="block text-xs text-gray-500 mb-1">Назначение ключа</label>
                    <input
                      className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
                      placeholder="Например: MCP-агент разработки"
                      value={newKeyLabel}
                      onChange={(e) => setNewKeyLabel(e.target.value)}
                    />
                  </div>
                  <button
                    className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                    disabled={!newKeyLabel.trim() || createKey.isPending}
                    onClick={() => createKey.mutate()}
                  >
                    {createKey.isPending ? 'Создаю…' : 'Создать ключ'}
                  </button>
                </div>
                <div className="flex flex-wrap gap-2">
                  {['deals:read', 'deals:write', 'documents:read', 'documents:write', 'projects:read', 'admin'].map((scope) => (
                    <button
                      key={label(AGENT_SCOPE, scope)}
                      onClick={() => toggleScope(scope)}
                      className={[
                        'text-xs rounded-full px-3 py-1 border',
                        newKeyScopes.includes(scope)
                          ? 'bg-blue-50 border-blue-300 text-blue-700'
                          : 'bg-white border-gray-300 text-gray-600',
                      ].join(' ')}
                    >
                      {label(AGENT_SCOPE, scope)}
                    </button>
                  ))}
                </div>
                {issuedToken && (
                  <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 space-y-1">
                    <div className="text-xs text-emerald-800">
                      Ключ создан. Скопируйте сейчас — повторно он не показывается.
                    </div>
                    <code className="block break-all text-xs bg-white border rounded p-2">{issuedToken}</code>
                    <button
                      className="text-xs text-emerald-800 underline"
                      onClick={() => {
                        navigator.clipboard?.writeText(issuedToken)
                        toast.success('Скопировано')
                      }}
                    >
                      Скопировать
                    </button>
                  </div>
                )}
              </div>

              <div className="bg-white rounded-xl border overflow-hidden">
                <table className="w-full text-sm">
                  <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
                    <tr>
                      <th className="px-4 py-2">Назначение</th>
                      <th className="px-4 py-2">Ключ</th>
                      <th className="px-4 py-2">Права</th>
                      <th className="px-4 py-2">Создан</th>
                      <th className="px-4 py-2">Истекает</th>
                      <th className="px-4 py-2">Использован</th>
                      <th className="px-4 py-2"></th>
                    </tr>
                  </thead>
                  <tbody>
                    {keysLoading && (
                      <tr>
                        <td className="px-4 py-3 text-gray-500" colSpan={7}>
                          Загружаю…
                        </td>
                      </tr>
                    )}
                    {!keysLoading && (keys?.items || []).length === 0 && (
                      <tr>
                        <td className="px-4 py-3 text-gray-500" colSpan={7}>
                          Ключей ещё нет.
                        </td>
                      </tr>
                    )}
                    {(keys?.items || []).map((k) => (
                      <tr key={k.key_id} className="border-t">
                        <td className="px-4 py-2">{k.name}</td>
                        <td className="px-4 py-2 font-mono text-xs">{k.key_prefix}…</td>
                        <td className="px-4 py-2 text-xs text-gray-600">{scopeList(k.scopes)}</td>
                        <td className="px-4 py-2 text-xs text-gray-600">{k.created_at ? date(k.created_at) : '—'}</td>
                        <td className="px-4 py-2 text-xs text-gray-600">{k.expires_at ? date(k.expires_at) : 'бессрочно'}</td>
                        <td className="px-4 py-2 text-xs text-gray-600">{k.last_used_at ? dateTime(k.last_used_at) : '—'}</td>
                        <td className="px-4 py-2 text-right">
                          {!k.revoked_at ? (
                            <button
                              className="text-xs text-red-600 underline"
                              onClick={() => revokeKey.mutate(k.key_id)}
                            >
                              Отозвать
                            </button>
                          ) : (
                            <span className="text-xs text-gray-400">отозван</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab !== 'company' && tab !== 'agents' && (
            <div className="bg-white rounded-xl border p-5">
              {tab === 'recognition' && (
                <p className="text-xs text-gray-500 mb-3">
                  Провайдеры моделей, лимиты вызовов и запуск локального LLM задаются на странице{' '}
                  <a href="/admin/ai" className="text-blue-600 underline">
                    ИИ и задачи
                  </a>
                  .
                </p>
              )}
              {specsFor(tab).length === 0 && <p className="text-sm text-gray-500">Параметров этой группы нет.</p>}
              {specsFor(tab).map((spec) => (
                <FieldRow
                  key={spec.key}
                  spec={spec}
                  value={current(spec.key)}
                  onChange={(next) => setDraft((prev) => ({ ...prev, [spec.key]: next }))}
                />
              ))}
              {specsFor(tab).length > 0 && (
                <div className="flex items-center justify-end gap-3 pt-4">
                  <span className="text-xs text-gray-500">{dirtyCount > 0 ? `изменено: ${dirtyCount}` : 'без изменений'}</span>
                  <button
                    className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                    disabled={dirtyCount === 0 || save.isPending}
                    onClick={() => save.mutate()}
                  >
                    {save.isPending ? 'Сохраняю…' : 'Сохранить'}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </main>
    </div>
  )
}
