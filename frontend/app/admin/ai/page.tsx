'use client'
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, endpoints } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'

type Spec = {
  key: string
  type: string
  default: unknown
  description: string
  minimum?: number | null
  maximum?: number | null
  secret?: boolean
}

type Values = Record<string, unknown>

const TASKS = [
  { id: 'post_ocr', title: 'Анализ документов после OCR', hint: 'Стадия после OCR: тип документа, сущности, маршрутизация' },
  { id: 'business', title: 'Бизнес-задачи', hint: 'Чат, классификация, извлечение, RAG, суммаризация' },
] as const

export default function AdminAIPage() {
  const qc = useQueryClient()
  const [draft, setDraft] = useState<Values>({})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const { data: values } = useQuery<{ settings: Values }>({
    queryKey: ['platform-settings'],
    queryFn: () => api.get(endpoints.platformSettings),
  })
  const { data: registry } = useQuery<{ items: Spec[] }>({
    queryKey: ['platform-registry'],
    queryFn: () => api.get(`${endpoints.platformSettings}/registry`),
  })

  const specs: Spec[] = Array.isArray(registry?.items) ? registry.items : []
  const aiSpecs = specs.filter((s) => s.key.startsWith('ai.'))

  const valueOf = (key: string, fallback: unknown) =>
    key in draft ? draft[key] : (values?.settings as Values | undefined)?.[key] ?? fallback

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      // PUT /platform/settings expects {scope, settings}; sending the flat
      // key→value draft is rejected with 422.
      await api.put(endpoints.platformSettings, { scope: 'global', settings: draft })
      setDraft({})
      await qc.invalidateQueries({ queryKey: ['platform-settings'] })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось сохранить')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="flex items-center justify-between mb-6">
          <h1 className="text-2xl font-bold">AI-настройки</h1>
          {Object.keys(draft).length > 0 && (
            <button
              onClick={save}
              disabled={saving}
              className="px-4 py-2 rounded-lg bg-blue-600 text-white disabled:opacity-50"
            >
              {saving ? 'Сохранение…' : `Сохранить (${Object.keys(draft).length})`}
            </button>
          )}
        </div>
        {error && <p className="text-red-600 text-sm mb-4">{error}</p>}

        {TASKS.map((task) => {
          const prefix = `ai.${task.id}.`
          const taskSpecs = aiSpecs.filter((s) => s.key.startsWith(prefix))
          if (taskSpecs.length === 0) return null
          return (
            <section key={task.id} className="mb-8 p-4 bg-white rounded-xl border">
              <h2 className="font-semibold">{task.title}</h2>
              <p className="text-sm text-muted-foreground mb-4">{task.hint}</p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {taskSpecs.map((spec) => {
                  const raw = valueOf(spec.key, spec.default)
                  const label = spec.key.replace(prefix, '')
                  return (
                    <label key={spec.key} className="block text-sm">
                      <span className="font-mono text-xs text-muted-foreground">{label}</span>
                      {spec.type === 'bool' ? (
                        <select
                          className="mt-1 w-full border rounded-lg p-2"
                          value={String(raw)}
                          onChange={(e) =>
                            setDraft((d) => ({ ...d, [spec.key]: e.target.value === 'true' }))
                          }
                        >
                          <option value="true">включено</option>
                          <option value="false">выключено</option>
                        </select>
                      ) : spec.type === 'string' && label === 'provider' ? (
                        <select
                          className="mt-1 w-full border rounded-lg p-2"
                          value={String(raw)}
                          onChange={(e) => setDraft((d) => ({ ...d, [spec.key]: e.target.value }))}
                        >
                          <option value="qwen">qwen (локальный / OpenAI-совместимый)</option>
                          <option value="deepseek">deepseek (онлайн)</option>
                          <option value="openai">openai (онлайн)</option>
                        </select>
                      ) : spec.type === 'int' || spec.type === 'json' ? (
                        <input
                          type="number"
                          step="any"
                          className="mt-1 w-full border rounded-lg p-2"
                          value={String(raw)}
                          onChange={(e) => setDraft((d) => ({ ...d, [spec.key]: Number(e.target.value) }))}
                        />
                      ) : (
                        <input
                          type={spec.secret ? 'password' : 'text'}
                          className="mt-1 w-full border rounded-lg p-2"
                          value={String(raw)}
                          placeholder={spec.secret ? 'не задан' : ''}
                          onChange={(e) => setDraft((d) => ({ ...d, [spec.key]: e.target.value }))}
                        />
                      )}
                      <span className="block text-xs text-muted-foreground mt-1">{spec.description}</span>
                    </label>
                  )
                })}
              </div>
            </section>
          )
        })}
      </main>
    </div>
  )
}
