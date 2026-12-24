'use client'
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, endpoints } from '@lib/api-client'
import { settingLabel } from '@lib/settings-labels'
import { Sidebar } from '@/components/layout/sidebar'

type Spec = {
  key: string
  type: string
  default: unknown
  description: string
  minimum?: number | null
  maximum?: number | null
  secret?: boolean
  choices?: string[]
}

type Values = Record<string, unknown>

type LlmStatus = {
  state: string
  mode: string
  owned: boolean
  pid: number | null
  host: string
  port: number
  endpoint: string
  command: string[]
  started_at: string | null
  ready_in_s: number | null
  error: string | null
  log_file: string
}

const LLM_STATE_LABELS: Record<string, string> = {
  running: 'работает',
  starting: 'запускается',
  external: 'внешний сервер (не управляется бэкендом)',
  stopped: 'остановлен',
  disabled: 'запуск отключён',
  failed: 'ошибка',
}

const TASKS = [
  { id: 'post_ocr', title: 'Анализ документов после OCR', hint: 'Стадия после OCR: тип документа, сущности, маршрутизация' },
  { id: 'business', title: 'Бизнес-задачи', hint: 'Чат, классификация, извлечение, RAG, суммаризация' },
  { id: 'llm', title: 'Запуск локального LLM (llama-server)', hint: 'Бэкенд сам запускает и останавливает сервер с этими параметрами; движок, модель и все флаги задаются здесь' },
] as const

export default function AdminAIPage() {
  const qc = useQueryClient()
  const [draft, setDraft] = useState<Values>({})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const { data: values, error: valuesError } = useQuery<{ settings: Values }>({
    queryKey: ['platform-settings'],
    queryFn: () => api.get(endpoints.platformSettings),
  })
  const { data: registry, error: registryError } = useQuery<{ items: Spec[] }>({
    queryKey: ['platform-registry'],
    queryFn: () => api.get(endpoints.platformRegistry),
  })
  const {
    data: llmStatus,
    refetch: refetchLlm,
    error: llmQueryError,
  } = useQuery<LlmStatus>({
    queryKey: ['platform-llm-status'],
    queryFn: () => api.get(`${endpoints.platformLlm}/status`),
    refetchInterval: 3000,
    retry: false,
  })
  const [llmBusy, setLlmBusy] = useState('')

  const llmAction = async (action: 'start' | 'stop' | 'restart') => {
    setLlmBusy(action)
    setError('')
    try {
      await api.post(`${endpoints.platformLlm}/${action}`)
      await refetchLlm()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось выполнить действие')
    } finally {
      setLlmBusy('')
    }
  }

  const specs: Spec[] = Array.isArray(registry?.items) ? registry.items : []
  const aiSpecs = specs.filter((s) => s.key.startsWith('ai.'))
  const queryErrors = [
    valuesError ? `Настройки не загружены: ${valuesError instanceof Error ? valuesError.message : String(valuesError)}` : '',
    registryError ? `Реестр настроек не загружен: ${registryError instanceof Error ? registryError.message : String(registryError)}` : '',
    llmQueryError ? `Состояние LLM не получено: ${llmQueryError instanceof Error ? llmQueryError.message : String(llmQueryError)}` : '',
  ].filter(Boolean)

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
        {(error || queryErrors.length > 0 || llmStatus?.error) && (
          <div className="mb-4 p-3 rounded-lg border border-red-300 bg-red-50 text-sm text-red-700 space-y-1">
            {error && <p className="whitespace-pre-wrap">Ошибка действия: {error}</p>}
            {queryErrors.map((message) => (
              <p key={message} className="whitespace-pre-wrap">{message}</p>
            ))}
            {llmStatus?.error && !error && (
              <p className="whitespace-pre-wrap">Ошибка LLM-сервера: {llmStatus.error}</p>
            )}
          </div>
        )}

        <section className="mb-8 p-4 bg-white rounded-xl border">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="font-semibold">Состояние LLM-сервера</h2>
              <p className="text-sm text-muted-foreground">
                {llmStatus
                  ? `${LLM_STATE_LABELS[llmStatus.state] || llmStatus.state} · ${llmStatus.endpoint}${
                      llmStatus.pid ? ` · pid ${llmStatus.pid}` : ''
                    }${llmStatus.ready_in_s != null ? ` · готов за ${llmStatus.ready_in_s} с` : ''}`
                  : 'Состояние недоступно'}
              </p>
            </div>
            <div className="flex gap-2">
              <button
                onClick={() => llmAction('start')}
                disabled={Boolean(llmBusy)}
                className="px-3 py-1.5 rounded-lg border text-sm disabled:opacity-50"
              >
                {llmBusy === 'start' ? 'Запуск…' : 'Запустить'}
              </button>
              <button
                onClick={() => llmAction('restart')}
                disabled={Boolean(llmBusy)}
                className="px-3 py-1.5 rounded-lg border text-sm disabled:opacity-50"
              >
                {llmBusy === 'restart' ? 'Перезапуск…' : 'Перезапустить'}
              </button>
              <button
                onClick={() => llmAction('stop')}
                disabled={Boolean(llmBusy) || !llmStatus?.owned}
                className="px-3 py-1.5 rounded-lg border text-sm text-red-700 disabled:opacity-50"
              >
                {llmBusy === 'stop' ? 'Остановка…' : 'Остановить'}
              </button>
            </div>
          </div>
          {llmStatus?.command && llmStatus.command.length > 0 && (
            <pre className="mt-3 p-2 rounded bg-gray-50 border text-xs overflow-x-auto whitespace-pre-wrap break-all">
              {llmStatus.command.join(' ')}
            </pre>
          )}
          {llmStatus?.error && <p className="mt-2 text-sm text-red-600 whitespace-pre-wrap">{llmStatus.error}</p>}
          {llmStatus?.log_file && (
            <p className="mt-2 text-xs text-muted-foreground">Журнал сервера: {llmStatus.log_file}</p>
          )}
        </section>

        {!registryError && aiSpecs.length === 0 && (
          <p className="text-sm text-muted-foreground mb-4">
            {registry ? 'В реестре нет настроек ai.*' : 'Загрузка настроек…'}
          </p>
        )}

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
                  const text = settingLabel(spec.key, spec.description)
                  const choices = Array.isArray(spec.choices) ? spec.choices : []
                  return (
                    <label key={spec.key} className="block text-sm">
                      <span className="font-medium">{text.title}</span>
                      <span className="block font-mono text-xs text-muted-foreground">{label}</span>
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
                      ) : spec.type === 'string' && (label === 'provider' || choices.length > 0) ? (
                        <select
                          className="mt-1 w-full border rounded-lg p-2"
                          value={String(raw)}
                          onChange={(e) => setDraft((d) => ({ ...d, [spec.key]: e.target.value }))}
                        >
                          {(choices.length > 0
                            ? choices
                            : ['qwen', 'deepseek', 'openai']
                          ).map((choice) =>
                            label === 'provider' ? (
                              <option key={choice} value={choice}>
                                {choice === 'qwen'
                                  ? 'qwen (локальный / OpenAI-совместимый)'
                                  : choice === 'deepseek'
                                    ? 'deepseek (онлайн)'
                                    : 'openai (онлайн)'}
                              </option>
                            ) : (
                              <option key={choice} value={choice}>
                                {choice}
                              </option>
                            )
                          )}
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
                      <span className="block text-xs text-muted-foreground mt-1">{text.hint}</span>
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
